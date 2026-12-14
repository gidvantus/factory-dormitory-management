"""Кэш чтения на время одного запроса (issue #242).

Дашборд читает одни и те же данные по нескольку раз: отчёт — в самом
обработчике и в каждом блоке, строки таблиц — на каждый блок и общежитие,
размещение персонала — в блоке и во вложенном отчёте. Тяжёлых запросов там нет,
проблема в их числе, поэтому кэшируются сами чтения, а не ответ
`GET /api/dashboard`: второй путь расчёта формул не появляется.

Кэш лежит в `Session.info` и живёт ровно столько, сколько живёт сессия. В API
сессия одна на запрос (`app.db.get_db`), поэтому она не делится между потоками
и блокировка не нужна. В юнит-прогоне одна сессия переживает несколько
запросов, поэтому `after_commit`/`after_rollback` сбрасывают кэш: запись и
следующий за ней `commit` обязаны сделать прежнее чтение невидимым. `before_flush`
сбрасывает его ещё раньше — снимок настроек строится до и после правок в одной
транзакции, и проверка после `flush` не должна видеть связи из кэша (#310).

Объекты в кэше общие для всех читателей запроса. Менять их нельзя: изменение
увидят все, кто прочитал тот же ключ. Если нужна своя копия —
`model_copy(deep=True)`.

Ключ отчёта — общежитие, период и `exclude_places`, но не пользователь: в
`read_report` параметр назван `_user` и не используется. Пока это так, отчёт
одинаков для всех, кому он доступен. Если `_user` начнут читать, ключ придётся
дополнить пользователем — иначе кэш станет утечкой прав.

`ensure_columns` и `FillResolver` здесь не кэшируются: у них есть записи и
`flush`, и результат зависит от изменений внутри того же запроса. Раскладка
дашборда и справочник источников тоже читаются один раз за запрос и в кэш не
идут.

Кроме крупных чтений, кэшируются точечные, которые блоки запрашивают по
нескольку раз на одно и то же общежитие: столбец таблицы, список хостелов,
пользовательская вкладка и строка отчёта. Это тоже чистое чтение: `columns_for`,
`get_column`, `get_custom_tab`, `select(Hostel)` и `db.get(ReportRow)` ничего не
пишут, а `after_commit`/`after_rollback` не дают кэшу пережить запись.

Строки отчёта читаются ещё и набором: дашборд обходит общежития по одному, и
вместо `SELECT` на каждое `prefetch_report_rows` читает их одним запросом и
раскладывает по кэшу (#283). `get_rows` из `app.api.reports` берёт список
отсюда, поэтому отчёт внутри цикла в базу за строками уже не ходит.

Лёгкие корни (`roots`) и `StayData` тоже живут на запрос: блок размещения и
вложенный отчёт читают их по нескольку раз на одно и то же общежитие, а полное
чтение `employees` на каждый виджет стоит дорого. `StayData` опирается на
`read_cache.records` и лёгкие `roots`, то есть на строки и проекцию, прочитанные
в этом запросе один раз.

Дашборд обходит все общежития, поэтому перед циклом он объявляет их набор через
`set_dormitory_scope`. После этого `records`, `columns` и события проживания
читаются сразу по всему набору одним `SELECT` и раздаются по общежитиям: иначе
12 общежитий дают 12 запросов `employee_events` и 36 запросов `table_columns`
(#291). Вне дашборда каждая функция по-прежнему читает одно общежитие.

Индекс связанных строк отчёта (`linked_counts`) тоже кэшируется: он строится
одним проходом по записям таблицы на пару (столбец, столбец даты, хостел), а
связи одного отчёта с разными значениями берут из него готовые счётчики.

Размещение (`place_days`) кэшируется на набор хостелов и период, но помнит,
для каких метрик посчитано: отчёт просит замыкание формул своих строк, блок
размещения — свою метрику, и дополнение новыми метриками не пересчитывает уже
известные строки (#376). Сама раскладка (ячейки, `layouts`, фильтры, загрузка)
кэшируется отдельно на тот же ключ и текущую дату: второй набор метрик не
перечитывает `hostel_cells` и не разбирает раскладку заново.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.models.custom_tab import CustomTab
from app.models.hostel import Hostel
from app.models.personnel import PersonnelBinding
from app.models.personnel_builder import PersonnelBuilder
from app.models.report import ReportRow
from app.models.table_column import TableColumn

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from app.hostel_rows import PlaceDay, PlaceLayout
    from app.hostel_stays import ResidenceEvent, ResidentRow, StayData
    from app.models.dormitory import Dormitory
    from app.models.personnel import Employee
    from app.schemas.report import ReportResponse
    from app.schemas.table_column import ReportSourceLink
    from app.table_data import Record

# Один ключ в `Session.info`: сброс целиком, а не по частям. Имя видно в тестах,
# поэтому оно названо явно.
INFO_KEY = "read_cache"


@dataclass
class _Places:
    """Размещение, уже посчитанное для набора метрик.

    `metrics is None` — посчитана вся раскладка. Иначе хранятся только метрики
    из набора (замыкание формул от них), и запрос большего набора дополняет
    результат (#376).
    """

    metrics: "frozenset[str] | None"
    entries: "dict[tuple[int, date], PlaceDay]"


@dataclass
class _Cache:
    """Прочитанное за время запроса. Ключи — идентификаторы и даты, не объекты."""

    reports: dict[tuple[int, date, date, bool], "ReportResponse"] = field(default_factory=dict)
    records: dict[tuple[int, str], "list[Record]"] = field(default_factory=dict)
    places: dict[tuple[tuple[int, ...], date, date], _Places] = field(default_factory=dict)
    place_layouts: dict[tuple[tuple[int, ...], date, date, date], "PlaceLayout"] = field(
        default_factory=dict
    )
    table_columns: dict[tuple[int, str], list[TableColumn]] = field(default_factory=dict)
    columns: dict[tuple[int, str, int], TableColumn] = field(default_factory=dict)
    dormitory_hostels: dict[int, list[Hostel]] = field(default_factory=dict)
    tabs: dict[tuple[int, int], CustomTab] = field(default_factory=dict)
    report_rows: dict[tuple[int, int], ReportRow | None] = field(default_factory=dict)
    report_rows_by_dormitory: dict[int, list[ReportRow]] = field(default_factory=dict)
    report_rows_natural: dict[int, list[ReportRow]] = field(default_factory=dict)
    employees: "dict[str, Employee] | None" = None
    roots: "dict[str, str] | None" = None
    light_roots: "dict[str, str] | None" = None
    stay_datas: dict[tuple[int, date], "StayData"] = field(default_factory=dict)
    dormitory_scope: tuple[int, ...] | None = None
    columns_scope_loaded: set[int] = field(default_factory=set)
    link_counts: dict[
        tuple[int, str, int, int | None, int | None],
        tuple[dict[object, dict[date, int]], dict[date, int]],
    ] = field(default_factory=dict)
    arrivals: dict[tuple[int, date, date], dict[date, int]] = field(default_factory=dict)
    links: dict[tuple[int, str], Any] = field(default_factory=dict)
    residence_events: dict[int, "list[ResidenceEvent]"] = field(default_factory=dict)
    resident_rows: dict[int, "list[ResidentRow]"] = field(default_factory=dict)
    all_table_columns: dict[int, dict[str, list[TableColumn]]] = field(default_factory=dict)
    dormitory_tabs: dict[int, list[CustomTab]] = field(default_factory=dict)
    builder_configs: dict[int, "PersonnelBuilder | None"] = field(default_factory=dict)
    locked_organizations: set[int] = field(default_factory=set)
    bindings: dict[int, dict[str, PersonnelBinding]] = field(default_factory=dict)
    nonempty_columns: dict[tuple[int, str], frozenset[int]] = field(default_factory=dict)
    populated_tabs: dict[int, frozenset[int]] = field(default_factory=dict)
    dependencies: dict[tuple[int, bool, bool], list[str]] = field(default_factory=dict)


def _cache(db: Session) -> _Cache:
    cache = db.info.get(INFO_KEY)
    if cache is None:
        cache = _Cache()
        db.info[INFO_KEY] = cache
    return cast(_Cache, cache)


def clear(db: Session) -> None:
    """Забыть всё прочитанное в этой сессии.

    Вызывается слушателями `after_commit`/`after_rollback`, а руками — только
    если код пишет в базу в обход обычного `commit` (таких мест в задаче нет).
    """
    db.info.pop(INFO_KEY, None)


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _clear_after_write(session: Session) -> None:
    """Сбросить кэш после записи: следующие чтения обязаны увидеть новые данные."""
    clear(session)


@event.listens_for(Session, "before_flush")
def _clear_before_flush(session: Session, _context: object, _instances: object) -> None:
    """Сбросить кэш перед отправкой изменений в базу.

    Снимок настроек строится в той же транзакции до и после правок: связи,
    которые кэш прочитал до `flush`, больше не должны быть видны проверке типа
    столбца и следующему снимку.
    """
    clear(session)


def report(
    db: Session,
    dormitory_id: int,
    dormitory: "Dormitory",
    from_date: date,
    to_date: date,
    *,
    exclude_places: bool = False,
) -> "ReportResponse":
    """Общий отчёт за период — один раз на запрос для этого общежития.

    `user` не передаётся: он не участвует в `read_report` (см. докстринг
    модуля). `dormitory` нужен только для сигнатуры самой ручки отчёта.

    Отчёт за более широкий период покрывает любой вложенный: строки и ячейки в
    ответе привязаны к датам, поэтому блок, которому нужен снимок на
    `snapshot_date`, берёт его из отчёта `from..to_date` без второго расчёта
    формул. Совпадение считается по `from_date`/`to_date` включительно.
    """
    key = (dormitory_id, from_date, to_date, exclude_places)
    cache = _cache(db)
    if key not in cache.reports:
        covering = next(
            (
                cached
                for cache_key, cached in cache.reports.items()
                if cache_key[0] == dormitory_id
                and cache_key[3] == exclude_places
                and cache_key[1] <= from_date
                and cache_key[2] >= to_date
            ),
            None,
        )
        if covering is not None:
            cache.reports[key] = covering
        else:
            from app.api.reports import read_report

            cache.reports[key] = read_report(
                dormitory_id,
                None,
                db,
                from_date,
                to_date,
                dormitory,
                exclude_places=exclude_places,
            )
    return cache.reports[key]


def set_dormitory_scope(db: Session, dormitory_ids: "Iterable[int]") -> None:
    """Объявить набор общежитий запроса: столько, сколько обходит обработчик.

    Дашборд перечисляет все действующие общежития до чтения отчётов. После
    этого `records` и `columns` читают данные сразу по всему набору одним
    `SELECT`, а не по одному на общежитие. Одиночный запрос (экран общежития,
    отчёт) набор не объявляет и работает как раньше.
    """
    _cache(db).dormitory_scope = tuple(dict.fromkeys(dormitory_ids))


def records(db: Session, dormitory_id: int, table_key: str) -> "list[Record]":
    """Строки таблицы общежития — один раз на запрос, в порядке `id`.

    При объявленном наборе общежитий читаются строки всего набора одним
    запросом и раскладываются по кэшу.
    """
    key = (dormitory_id, table_key)
    cache = _cache(db)
    if key not in cache.records:
        from app.table_data import records_for, records_for_dormitories

        scope = cache.dormitory_scope
        if scope is not None and len(scope) > 1 and dormitory_id in scope:
            for item_id, item_rows in records_for_dormitories(db, scope, table_key).items():
                cache.records[(item_id, table_key)] = item_rows
        else:
            cache.records[key] = records_for(db, dormitory_id, table_key)
    return cache.records[key]


def place_layout(db: Session, hostels: "Iterable[Hostel]", start: date, end: date) -> "PlaceLayout":
    """Раскладка размещения и всё, что от неё зависит, — один раз на ключ.

    `read_place_days` может вызываться на тот же набор хостелов и период
    несколько раз с разными метриками: отчёт просит своё замыкание, блок
    размещения — свою метрику. Ячейки `hostel_cells`, разбор `layouts`, фильтры
    и загрузка не зависят от `metrics`, поэтому читаются здесь один раз и дальше
    делятся между вызовами (#376, замечание Б1). Замыкание метрик применяется к
    этой раскладке внутри `read_place_days`.
    """
    selected = list(hostels)
    from app.hostel_occupancy import occupancy_today

    today = occupancy_today()
    # `past_days` и загрузка зависят от текущей даты, поэтому она входит в ключ:
    # один запрос живёт с одной датой, а тест, где дата меняется без записи, не
    # получает устаревшую раскладку.
    key = (tuple(sorted(hostel.id for hostel in selected)), start, end, today)
    cache = _cache(db)
    layout = cache.place_layouts.get(key)
    if layout is None:
        from app.hostel_rows import build_place_layout

        layout = build_place_layout(db, selected, start, end, today)
        cache.place_layouts[key] = layout
    return layout


def place_days(
    db: Session,
    hostels: "Iterable[Hostel]",
    start: date,
    end: date,
    metrics: "Iterable[str] | None" = None,
) -> "dict[tuple[int, date], PlaceDay]":
    """Размещение персонала по дням за период — один раз на набор хостелов.

    Ключ — отсортированные `id` хостелов и период. Набор «все хостелы» и «один
    хостел» — разные ключи, поэтому блок с фильтром и общий блок не делят
    результат: у них разный состав строк.

    `metrics` — ключи строк раскладки, которые нужны вызывающему (#376). Отчёт
    передаёт метрики своих строк размещения, и `read_place_days` считает только
    их замыкание; блок размещения и экран хостела просят `None` — всю раскладку.
    Результат, посчитанный для подмножества, дополняется новыми метриками без
    пересчёта уже известных строк: сводка и блок не должны делить дорогое чтение
    по-разному.
    """
    selected = list(hostels)
    key = (tuple(sorted(hostel.id for hostel in selected)), start, end)
    cache = _cache(db)
    requested = None if metrics is None else frozenset(metrics)
    cached = cache.places.get(key)
    if cached is not None:
        cached_metrics = cached.metrics
        if cached_metrics is None:
            return cached.entries
        if requested is not None and requested <= cached_metrics:
            return cached.entries
        if requested is None:
            target = None
        else:
            additional = requested - cached_metrics
            if not additional:
                return cached.entries
            from app.hostel_rows import PlaceDay, read_place_days

            extra = read_place_days(db, selected, start, end, additional)
            # Не менять объекты кэша: другой читатель запроса мог сохранить
            # прежний `entries` и увидел бы дописанные позже метрики.
            merged: dict[tuple[int, date], PlaceDay] = {}
            for entry_key, entry in cached.entries.items():
                extra_entry = extra.get(entry_key)
                if extra_entry is None:
                    merged[entry_key] = PlaceDay(
                        values=dict(entry.values),
                        errors=dict(entry.errors),
                        percent_rows=entry.percent_rows,
                    )
                    continue
                merged[entry_key] = PlaceDay(
                    values={**entry.values, **extra_entry.values},
                    errors={**entry.errors, **extra_entry.errors},
                    percent_rows=entry.percent_rows | extra_entry.percent_rows,
                )
            for entry_key, extra_entry in extra.items():
                merged.setdefault(entry_key, extra_entry)
            cache.places[key] = _Places(metrics=cached_metrics | requested, entries=merged)
            return merged
    else:
        target = requested
    from app.hostel_rows import read_place_days

    entries = read_place_days(db, selected, start, end, target)
    cache.places[key] = _Places(metrics=target, entries=entries)
    return entries


def columns(db: Session, dormitory_id: int, table_key: str) -> list[TableColumn]:
    """Столбцы таблицы — один раз на пару (общежитие, таблица) за запрос.

    `columns_for` — чистое чтение. `ensure_columns` по-прежнему не кэшируется:
    он создаёт недостающие столбцы и делает `flush`, поэтому его результат не
    должен пережить запись внутри того же запроса.

    При объявленном наборе общежитий столбцы читаются одним `SELECT` на весь
    набор и раскладываются по парам (общежитие, таблица): 12 общежитий и 3
    таблицы давали 36 запросов `table_columns` (#291). Пустой список тоже
    кэшируется, чтобы отсутствие столбцов не возвращало запрос в базу.
    """
    key = (dormitory_id, table_key)
    cache = _cache(db)
    if key not in cache.table_columns:
        from app.table_data import columns_for, columns_for_dormitories

        scope = cache.dormitory_scope
        if scope is not None and len(scope) > 1 and dormitory_id in scope:
            missing = [item for item in scope if item not in cache.columns_scope_loaded]
            if missing:
                for item_key, found in columns_for_dormitories(db, missing).items():
                    cache.table_columns.setdefault(item_key, found)
                cache.columns_scope_loaded.update(missing)
        else:
            cache.table_columns[key] = columns_for(db, dormitory_id, table_key)
        cache.table_columns.setdefault(key, [])
    return cache.table_columns[key]


def columns_by_table(db: Session, dormitory_id: int) -> dict[str, list[TableColumn]]:
    """Столбцы всего общежития, разложенные по таблицам, — один `SELECT`.

    Снимок настроек обходит все таблицы и считает зависимости каждого столбца;
    без этой коллекции `columns_for` делал отдельный запрос на таблицу, а
    `fill_dependencies` — ещё один на каждый столбец. Порядок внутри таблицы тот
    же, что у `columns_for`: `position, id`. Таблица без столбцов в словарь не
    попадает, вызывающий читает `.get(key, [])`.
    """
    cache = _cache(db)
    if dormitory_id not in cache.all_table_columns:
        from app.table_data import columns_for_dormitories

        grouped: dict[str, list[TableColumn]] = {}
        for (_, table_key), columns in columns_for_dormitories(db, [dormitory_id]).items():
            grouped[table_key] = columns
        cache.all_table_columns[dormitory_id] = grouped
    return cache.all_table_columns[dormitory_id]


def tabs(db: Session, dormitory_id: int) -> list[CustomTab]:
    """Все вкладки общежития — один `SELECT` на запрос, в порядке `id`."""
    cache = _cache(db)
    if dormitory_id not in cache.dormitory_tabs:
        from app.tab_tree import all_tabs

        cache.dormitory_tabs[dormitory_id] = all_tabs(db, dormitory_id)
    return cache.dormitory_tabs[dormitory_id]


def populated_tabs(db: Session, dormitory_id: int) -> frozenset[int]:
    """`tab_id`, у которых есть хотя бы одна запись, — один `SELECT` на запрос."""
    cache = _cache(db)
    if dormitory_id not in cache.populated_tabs:
        from app.models.custom_tab import CustomTabEntry

        cache.populated_tabs[dormitory_id] = frozenset(
            db.scalars(
                select(CustomTabEntry.tab_id)
                .where(CustomTabEntry.dormitory_id == dormitory_id)
                .distinct()
            )
        )
    return cache.populated_tabs[dormitory_id]


def nonempty_columns(db: Session, dormitory_id: int, table_key: str) -> frozenset[int]:
    """Идентификаторы столбцов таблицы, у которых есть непустое значение.

    `column_type_change_reason` проверяет пустоту столбца. Раньше он читал все
    строки таблицы на каждый столбец; здесь строки читаются один раз на пару
    (общежитие, таблица), а проверка всех столбцов идёт одним проходом.
    """
    key = (dormitory_id, table_key)
    cache = _cache(db)
    if key not in cache.nonempty_columns:
        filled: set[int] = set()
        for row in records(db, dormitory_id, table_key):
            for column_id, value in row.custom_values.items():
                if value is None or value == "":
                    continue
                try:
                    filled.add(int(column_id))
                except ValueError:
                    continue
        cache.nonempty_columns[key] = frozenset(filled)
    return cache.nonempty_columns[key]


def personnel_bindings(db: Session, dormitory_id: int) -> dict[str, PersonnelBinding]:
    """Связи с карточкой сотрудника по таблицам общежития — один `SELECT`."""
    cache = _cache(db)
    if dormitory_id not in cache.bindings:
        cache.bindings[dormitory_id] = {
            binding.table_key: binding
            for binding in db.scalars(
                select(PersonnelBinding).where(PersonnelBinding.dormitory_id == dormitory_id)
            )
        }
    return cache.bindings[dormitory_id]


def personnel_builder(
    db: Session, organization_id: int, *, lock: bool = True
) -> "PersonnelBuilder | None":
    """Конфигурация конструктора персонала организации и её блокировка.

    `SELECT ... FOR UPDATE` по организации берётся один раз на транзакцию: все
    столбцы одного снимка проверяют одну и ту же конфигурацию, и повторять
    блокировку на каждый столбец незачем. `lock=False` — только чтение.
    """
    from app.models.organization import Organization

    cache = _cache(db)
    if lock and organization_id not in cache.locked_organizations:
        db.scalar(select(Organization).where(Organization.id == organization_id).with_for_update())
        cache.locked_organizations.add(organization_id)
    if organization_id not in cache.builder_configs:
        cache.builder_configs[organization_id] = db.scalar(
            select(PersonnelBuilder)
            .where(PersonnelBuilder.organization_id == organization_id)
            .execution_options(populate_existing=True)
        )
    return cache.builder_configs[organization_id]


def column_dependencies(
    db: Session,
    column_id: int,
    *,
    include_fill: bool,
    lock: bool,
    compute: "Callable[[], list[str]]",
) -> list[str]:
    """Зависимости столбца — один расчёт на столбец и набор условий в запросе.

    `used_by` и `type_change_reason` смотрят на одни и те же связи; без кэша
    проверка типа вызывала `column_dependencies` повторно. Ключ — `id` столбца,
    `include_fill` и `lock`. Кэш живёт до ближайшего `flush`/`commit`.
    """
    key = (column_id, include_fill, lock)
    cache = _cache(db)
    if key not in cache.dependencies:
        cache.dependencies[key] = compute()
    return cache.dependencies[key]


def column(db: Session, dormitory_id: int, table_key: str, column_id: int) -> TableColumn:
    """Столбец таблицы — один раз на запрос, из уже прочитанного списка.

    Список столбцов таблицы читается один раз на пару (общежитие, таблица), а
    не отдельным `SELECT` на каждый столбец: блок берёт из одного источника
    значение, дату, группу и условие. `get_column` остаётся проверкой ошибки
    для столбца, которого в списке нет.
    """
    key = (dormitory_id, table_key, column_id)
    cache = _cache(db)
    if key not in cache.columns:
        found = next(
            (item for item in columns(db, dormitory_id, table_key) if item.id == column_id),
            None,
        )
        if found is None:
            from app.table_data import get_column

            found = get_column(db, dormitory_id, table_key, column_id)
        cache.columns[key] = found
    return cache.columns[key]


def root_map(db: Session) -> tuple["dict[str, Employee]", "dict[str, str]"]:
    """Корневые карточки сотрудников — один полный `SELECT employees` на запрос.

    Справочник меняется только записью, а `after_commit`/`after_rollback`
    сбрасывают кэш целиком. Объекты общие для читателей: менять их нельзя.
    """
    cache = _cache(db)
    if cache.employees is None:
        from app.personnel import root_map as read_root_map

        cache.employees, cache.roots = read_root_map(db)
    assert cache.employees is not None and cache.roots is not None
    return cache.employees, cache.roots


def roots(db: Session) -> "dict[str, str]":
    """Корень слияния каждого сотрудника — проекция `id, merged_into_id`.

    `StayData` нужны только корни, а не объекты карточек. Полный `root_map`
    читал все строки `employees` и создавал ORM-объекты на каждую: на проде это
    5 177 объектов и 57 мс ради словаря строк (#291). Здесь тот же один `SELECT`
    по узкой проекции и те же отказы 409 на цикл и битую ссылку.

    Если в этом же запросе уже прочитан полный `root_map`, его словарь
    переиспользуется: второй запрос к `employees` не нужен.
    """
    cache = _cache(db)
    if cache.light_roots is None:
        if cache.roots is not None:
            cache.light_roots = cache.roots
        else:
            from app.personnel import root_links

            cache.light_roots = root_links(db)
    return cache.light_roots


def resident_rows(db: Session, dormitory_id: int) -> "list[ResidentRow]":
    """Текущие проживающие общежития колонками — один раз за запрос.

    `StayData` раньше читал их через `read_cache.records` и создавал ORM-объекты
    `Resident`; на боевом дашборде это 6 130 объектов в расчёте размещения
    (#394). При объявленном наборе общежитий строки всего набора читаются одним
    `SELECT` и раскладываются по кэшу, поэтому число запросов не растёт с числом
    общежитий.
    """
    cache = _cache(db)
    if dormitory_id not in cache.resident_rows:
        from app.hostel_stays import read_resident_rows

        scope = cache.dormitory_scope
        if scope is not None and len(scope) > 1 and dormitory_id in scope:
            missing = [item for item in scope if item not in cache.resident_rows]
        else:
            missing = [dormitory_id]
        if missing:
            cache.resident_rows.update(read_resident_rows(db, missing))
        cache.resident_rows.setdefault(dormitory_id, [])
    return cache.resident_rows[dormitory_id]


def stay_data(db: Session, dormitory_id: int, today: date) -> "StayData":
    """Строки проживания общежития — один раз на запрос.

    `StayData` только читает (через `read_cache.records`) и кэширует внутри себя
    разобранные даты, поэтому общий объект безопасен и экономит повторный разбор
    на каждый блок и вложенный отчёт.
    """
    key = (dormitory_id, today)
    cache = _cache(db)
    if key not in cache.stay_datas:
        from app.hostel_stays import StayData

        cache.stay_datas[key] = StayData(db, dormitory_id, today)
    return cache.stay_datas[key]


def prefetch_residence_events(db: Session, dormitory_ids: "Iterable[int]") -> None:
    """Прочитать события проживания сразу для набора общежитий — одним `SELECT`.

    Размещение отчёта строило `StayData` по одному общежитию, и первое обращение
    каждого из них читало `employee_events`. Здесь весь набор читается один раз
    и раскладывается по кэшу, поэтому `read_cache.residence_events` внутри
    `StayData` уже не ходит в базу (#376). Вне объявленного набора дашборда это
    единственное место, где батч нужен явно.
    """
    cache = _cache(db)
    ids = list(dict.fromkeys(dormitory_ids))
    scope = cache.dormitory_scope
    if scope is not None and len(scope) > 1:
        # Дашборд объявил весь набор: читаем его целиком, как и
        # `residence_events`, иначе первое общежитие каждого отчёта снова даёт
        # свой `SELECT`.
        ids = list(scope)
    missing = [item for item in ids if item not in cache.residence_events]
    if not missing:
        return
    from app.hostel_stays import read_residence_events

    cache.residence_events.update(read_residence_events(db, missing))


def residence_events(db: Session, dormitory_id: int) -> "list[ResidenceEvent]":
    """События проживания общежития — один `SELECT` на весь набор дашборда.

    При объявленном наборе общежитий читаются события всех общежитий сразу и
    раскладываются по кэшу: до этого `StayData` на каждое общежитие давал свой
    запрос `employee_events` (12 запросов на 382 мс, #291).
    """
    cache = _cache(db)
    if dormitory_id not in cache.residence_events:
        from app.hostel_stays import read_residence_events

        scope = cache.dormitory_scope
        if scope is not None and len(scope) > 1 and dormitory_id in scope:
            missing = [item for item in scope if item not in cache.residence_events]
        else:
            missing = [dormitory_id]
        cache.residence_events.update(read_residence_events(db, missing))
    return cache.residence_events[dormitory_id]


def validated_link(
    db: Session,
    dormitory_id: int,
    link: "ReportSourceLink",
    compute: "Callable[[], ReportSourceLink]",
) -> "ReportSourceLink":
    """Проверенная связь — один раз на общежитие и правило за запрос.

    Ключ — сериализованное правило: проверка зависит от столбцов, раздела и
    хостела, а те уже кэшируются на запрос. Результат только читают.
    """
    key = (dormitory_id, link.model_dump_json())
    cache = _cache(db)
    if key not in cache.links:
        cache.links[key] = compute()
    return cast("ReportSourceLink", cache.links[key])


def arrival_counts(db: Session, dormitory_id: int, start: date, end: date) -> dict[date, int]:
    """Планы заездов по дням — один `SELECT` на общежитие и период за запрос.

    Отчёт повторял один и тот же запрос на каждую строку «заездов», дашборд —
    ещё и в блоках. Ключ — общежитие и период; ответ только читают, менять его
    нельзя (`after_commit`/`after_rollback`/`before_flush` сбрасывают кэш).
    """
    key = (dormitory_id, start, end)
    cache = _cache(db)
    if key not in cache.arrivals:
        from app.arrival_plans import report_arrivals

        cache.arrivals[key] = report_arrivals(db, dormitory_id, start, end)
    return cache.arrivals[key]


def link_count_index(
    db: Session,
    dormitory_id: int,
    table_key: str,
    column: TableColumn,
    date_column: TableColumn | None,
    records: "list[Record]",
    hostel_id: int | None,
) -> tuple[dict[object, dict[date, int]], dict[date, int]]:
    """Индекс связанных строк `report_links` — один проход на набор условий.

    Ключ — пара (столбец значения, столбец даты) и фильтр хостела. Связи одного
    отчёта с разными значениями (16 строк) берут счётчики из одного прохода,
    вместо того чтобы перечитывать все записи таблицы на каждую строку.

    Возвращаются две карты: `значение -> {день: count}` и `{день: count}` для
    непустых значений (`not_empty`). Это чистое чтение; `after_commit`/
    `after_rollback` сбрасывают индекс вместе с остальным кэшем.
    """
    key = (dormitory_id, table_key, column.id, date_column.id if date_column else None, hostel_id)
    cache = _cache(db)
    if key not in cache.link_counts:
        from app.table_data import build_link_count_index

        cache.link_counts[key] = build_link_count_index(
            db, dormitory_id, column, date_column, records, hostel_id
        )
    return cache.link_counts[key]


def hostels(db: Session, dormitory_id: int) -> list[Hostel]:
    """Хостелы общежития — один раз на запрос, в порядке базы.

    При объявленном наборе общежитий хостелы всего набора читаются одним
    `SELECT`: размещение в отчёте и блоке иначе давало по запросу на каждое
    общежитие (#320). Список общий и только для чтения: фильтровать его нужно в
    новый список, а не `remove`/`sort` на месте.
    """
    cache = _cache(db)
    if dormitory_id not in cache.dormitory_hostels:
        scope = cache.dormitory_scope
        if scope is not None and len(scope) > 1 and dormitory_id in scope:
            missing = [item for item in scope if item not in cache.dormitory_hostels]
            if missing:
                for hostel in db.scalars(
                    select(Hostel).where(Hostel.dormitory_id.in_(missing)).order_by(Hostel.id)
                ):
                    cache.dormitory_hostels.setdefault(hostel.dormitory_id, []).append(hostel)
                for item in missing:
                    cache.dormitory_hostels.setdefault(item, [])
        else:
            cache.dormitory_hostels[dormitory_id] = list(
                db.scalars(select(Hostel).where(Hostel.dormitory_id == dormitory_id))
            )
    return cache.dormitory_hostels[dormitory_id]


def custom_tab(db: Session, dormitory_id: int, tab_id: int) -> CustomTab:
    """Пользовательская вкладка как ручная таблица — один раз на запрос.

    Обёртка над `get_custom_tab(..., require_table=True)`: именно так вкладку
    проверяют блоки дашборда и связи отчёта.
    """
    key = (dormitory_id, tab_id)
    cache = _cache(db)
    if key not in cache.tabs:
        from app.table_data import get_custom_tab

        cache.tabs[key] = get_custom_tab(db, dormitory_id, tab_id, require_table=True)
    return cache.tabs[key]


def report_row(db: Session, dormitory_id: int, row_id: int) -> ReportRow | None:
    """Строка общего отчёта — один раз на запрос.

    Может быть `None`: блок со ссылкой на удалённую строку должен получить тот
    же отказ, что и без кэша.
    """
    key = (dormitory_id, row_id)
    cache = _cache(db)
    if key not in cache.report_rows:
        cache.report_rows[key] = db.get(ReportRow, row_id)
    return cache.report_rows[key]


def prefetch_report_rows(db: Session, dormitory_ids: "Iterable[int]") -> None:
    """Прочитать строки отчёта сразу для набора общежитий — одним `SELECT`.

    Дашборд обходит общежития по одному и для каждого читает строки отчёта
    (`app.api.reports.get_rows`). Раньше это был отдельный запрос на общежитие:
    маленькие чтения, но их много, и любая задержка планировщика на одном из
    них попадала в `slow_sql` как медленный `report_rows`. Здесь они читаются
    одним запросом и раскладываются по кэшу, поэтому `get_rows` внутри цикла
    уже не ходит в базу.

    Общежитие без строк кэшируется пустым списком: повторное чтение не должно
    возвращаться к базе. Списки общие для читателей запроса, менять их нельзя.
    """
    cache = _cache(db)
    missing = [
        item for item in dict.fromkeys(dormitory_ids) if item not in cache.report_rows_by_dormitory
    ]
    if not missing:
        return
    grouped: dict[int, list[ReportRow]] = {item: [] for item in missing}
    rows = db.scalars(
        select(ReportRow)
        .where(ReportRow.dormitory_id.in_(missing))
        .order_by(ReportRow.dormitory_id, ReportRow.position, ReportRow.id)
    )
    for row in rows:
        grouped[row.dormitory_id].append(row)
    cache.report_rows_by_dormitory.update(grouped)


def report_rows_natural(db: Session, dormitory_id: int) -> list[ReportRow]:
    """Строки отчёта в порядке, который вернула база, — один раз на запрос.

    Проверки удаления вкладок и разделов собирают названия строк в текст отказа.
    Порядок названий — часть ответа, поэтому здесь нет `order_by`: запрос тот же,
    что и до кэша, но повторные снимки настроек не читают строки заново (#310).
    """
    cache = _cache(db)
    if dormitory_id not in cache.report_rows_natural:
        cache.report_rows_natural[dormitory_id] = list(
            db.scalars(select(ReportRow).where(ReportRow.dormitory_id == dormitory_id))
        )
    return cache.report_rows_natural[dormitory_id]


def report_rows(db: Session, dormitory_id: int) -> list[ReportRow]:
    """Строки отчёта общежития в порядке `position, id` — один раз на запрос.

    Порядок тот же, что у прежнего `get_rows` в `app.api.reports`: по нему
    строятся отчёт и перемещение строк. Список только для чтения.
    """
    cache = _cache(db)
    if dormitory_id not in cache.report_rows_by_dormitory:
        prefetch_report_rows(db, (dormitory_id,))
    return cache.report_rows_by_dormitory[dormitory_id]
