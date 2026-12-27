"""Связывание людей с исходными строками. Совпадения никогда не объединяются автоматически."""

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import date, datetime
from difflib import SequenceMatcher
from itertools import batched
from typing import Any, cast
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import Date, DateTime, func, or_, select, text, union_all
from sqlalchemy.orm import Session

from app.arrival_plans import active_arrivals
from app.employee_card_columns import explicitly_empty_fields, row_card_fields
from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import (
    Employee,
    EmployeeAlias,
    EmployeeEvent,
    EmployeeMerge,
    EmployeeNote,
    EmployeePlan,
    PersonnelBinding,
    PersonnelPreferences,
    normalized_personnel_number,
)
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry, TableColumn
from app.models.user import User
from app.personnel_page import DEFAULT_BLOCKS, ListCriteria
from app.personnel_query import (
    SelectionCache,
    block_previews,
    candidates,
    counts_by_filter,
    person_page,
)
from app.personnel_summary import workspace_summary
from app.schemas.personnel import IdentityChoice, IdentityFields
from app.sql_diagnostics import stage

Row = Resident | PersonnelInflow | PersonnelOutflow | CustomTabEntry | ArchiveEntry
SOURCE_MODELS: tuple[type[Row], ...] = (
    Resident,
    PersonnelInflow,
    PersonnelOutflow,
    CustomTabEntry,
    ArchiveEntry,
)
IDENTITY_FIELDS = ("full_name", "personnel_number", "phone")
CANCELLED_SETTLEMENT_EVENT = "settlement_cancelled"
RESIDENT_OUTFLOW_TITLE = "Проживание завершено · перенос в отток"
SOURCE_NAMES = {
    "residents": "Проживающие",
    "inflow": "Приток",
    "outflow": "Отток",
    "archive": "Архив",
}


def today() -> date:
    return datetime.now(ZoneInfo("Europe/Moscow")).date()


def identity_lock(db: Session) -> None:
    # Общий замок сериализует окончательную проверку и создание, включая разные общежития.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(723190031)"))


def organization_identity_lock(db: Session, organization_id: int | None) -> None:
    """Замок проверки и создания карточки в пределах организации (#339).

    Дедуп табельного номера нужен только внутри организации, поэтому длинный
    импорт не должен блокировать правку карточек других организаций. Ключ
    двухкомпонентный и не совпадает с общим `identity_lock`: где нужны оба
    (слияние дублей #423, правка карточки с номером в `update_employee`),
    сначала берётся глобальный `identity_lock`, затем этот — единый порядок
    захвата исключает клинч.
    """
    if organization_id is not None and db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:namespace, :organization)"),
            {"namespace": 723190031, "organization": int(organization_id)},
        )


def normalized(field: str, value: str | None) -> str:
    value = value or ""
    if field == "phone":
        digits = re.sub(r"\D", "", value)
        return "7" + digits[1:] if len(digits) == 11 and digits.startswith("8") else digits
    return " ".join(re.sub(r"[^\w\s]", " ", value.casefold().replace("ё", "е")).split())


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class EmployeeRef:
    """Лёгкая запись сотрудника для `workspace_context` (#433).

    Контексту и карточкам нужны только эти поля; полные ORM-объекты `Employee`
    читают свои столбцы и собираются только там, где они действительно нужны.
    """

    id: str
    merged_into_id: str | None
    organization_id: int | None
    identity_status: str
    full_name: str | None
    personnel_number: str | None
    phone: str | None
    sort_name: str


def roots_from_links(links: Mapping[str, str | None]) -> dict[str, str]:
    """Корень слияния каждого сотрудника; цикл и битая ссылка — `409`.

    Общее правило для ORM-реестра и лёгких проекций: раньше проверка
    повторялась в `root_map`, `root_links` и реестре контекста (#433).
    """
    roots: dict[str, str] = {}
    for employee_id in links:
        current = employee_id
        seen: set[str] = set()
        while (target := links[current]) is not None:
            if current in seen:
                raise HTTPException(409, "Обнаружена некорректная связь карточек")
            seen.add(current)
            if target not in links:
                raise HTTPException(409, "Связанная карточка не найдена")
            current = target
        roots[employee_id] = current
    return roots


def root_map(db: Session) -> tuple[dict[str, Employee], dict[str, str]]:
    employees = {item.id: item for item in db.scalars(select(Employee))}
    return employees, roots_from_links(
        {item_id: item.merged_into_id for item_id, item in employees.items()}
    )


def employee_registry(db: Session) -> tuple[dict[str, EmployeeRef], dict[str, str]]:
    """Лёгкий реестр сотрудников для контекста поверхности (#433).

    Читает одной проекцией только поля, нужные `workspace_context`,
    `group_identities` и порядку страницы, без ORM-гидратации всех карточек.
    Отказы на цикл и битую ссылку те же, что у `root_map`.
    """
    rows = db.execute(
        select(
            Employee.id,
            Employee.merged_into_id,
            Employee.organization_id,
            Employee.identity_status,
            Employee.full_name,
            Employee.personnel_number,
            Employee.phone,
            Employee.sort_name,
        )
    )
    employees: dict[str, EmployeeRef] = {}
    links: dict[str, str | None] = {}
    for (
        employee_id,
        merged_into_id,
        organization_id,
        identity_status,
        full_name,
        personnel_number,
        phone,
        sort_name,
    ) in rows:
        employees[employee_id] = EmployeeRef(
            employee_id,
            merged_into_id,
            organization_id,
            identity_status,
            full_name,
            personnel_number,
            phone,
            sort_name,
        )
        links[employee_id] = merged_into_id
    return employees, roots_from_links(links)


def root_links(db: Session) -> dict[str, str]:
    """Корень слияния каждого сотрудника — без загрузки ORM-объектов.

    Проекция `id, merged_into_id` нужна там, где объекты карточек не читаются
    (`StayData`). Отказы те же, что у `root_map`: цикл и битая ссылка — `409`.
    """
    links: dict[str, str | None] = {
        row.id: row.merged_into_id
        for row in db.execute(select(Employee.id, Employee.merged_into_id))
    }
    return roots_from_links(links)


def resolve_root(db: Session, employee_id: str) -> Employee:
    """Корень слияния карточки — по ссылкам `merged_into_id`, без чтения реестра.

    Прежний путь строил карту всех сотрудников (`root_map`), поэтому одна правка
    ячейки стоила полного `SELECT` по `employees` (#280). Здесь читаются только
    карточки самой цепочки. Отказы прежние: нет карточки — `404`, цикл — `409`,
    битая ссылка — `409`.
    """
    employee = db.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(404, "Карточка сотрудника не найдена")
    current = employee
    seen: set[str] = set()
    while current.merged_into_id:
        if current.id in seen:
            raise HTTPException(409, "Обнаружена некорректная связь карточек")
        seen.add(current.id)
        target = db.get(Employee, current.merged_into_id)
        if target is None:
            raise HTTPException(409, "Связанная карточка не найдена")
        current = target
    return current


def group_of(db: Session, root: Employee) -> list[str]:
    """Состав группы слияния: корень и все, кто в него слит транзитивно.

    Рекурсивный CTE идёт вниз по индексу `merged_into_id`; прежний путь ради
    этого списка строил карту всей таблицы (#280). `UNION` вместо `UNION ALL`
    не даёт ошибочной циклической связи зациклить запрос.
    """
    tree = select(Employee.id).where(Employee.id == root.id).cte("employee_group", recursive=True)
    tree = tree.union(select(Employee.id).where(Employee.merged_into_id == tree.c.id))
    return list(db.scalars(select(tree.c.id).order_by(tree.c.id)))


def employee_group(db: Session, employee_id: str) -> tuple[Employee, list[str]]:
    """Корень и состав его группы — один резолв на вызывающего (#280)."""
    root = resolve_root(db, employee_id)
    return root, group_of(db, root)


def get_employee(db: Session, employee_id: str) -> Employee:
    return resolve_root(db, employee_id)


def employee_by_number(db: Session, organization_id: int, number: str | None) -> Employee | None:
    """Единственная карточка организации с этим табельным номером (#348).

    Пустой номер и номер, который встречается у нескольких корней, карточку не
    определяют: это legacy-разбор, и автоматический выбор здесь недопустим.
    """
    norm = normalized_personnel_number(number)
    if not norm:
        return None
    matches = list(
        db.scalars(
            select(Employee)
            .where(
                Employee.organization_id == organization_id,
                Employee.personnel_number_norm == norm,
                Employee.merged_into_id.is_(None),
            )
            .limit(2)
        )
    )
    return matches[0] if len(matches) == 1 else None


def resident_number_is_ambiguous(
    db: Session, dormitory_id: int, number: str | None, *, exclude_id: int | None = None
) -> bool:
    """Номер встречается у другого проживающего того же общежития (#348).

    Единое правило для выплат, выселения и перевода: форма сравнения —
    `normalized_personnel_number`, поэтому регистр и пробелы (ведущие, хвостовые
    и повторные внутренние) не создают ложных дублей. При неоднозначном номере
    человек по нему не определяется.
    """
    norm = normalized_personnel_number(number)
    if not norm:
        return False
    statement = select(Resident.id, Resident.personnel_number).where(
        Resident.dormitory_id == dormitory_id
    )
    if exclude_id is not None:
        statement = statement.where(Resident.id != exclude_id)
    matches = sum(
        1 for _id, value in db.execute(statement) if normalized_personnel_number(value) == norm
    )
    # С текущим проживающим сравниваем «есть ли ещё хоть один» (порог 0 после
    # исключения), без него — «больше одного во всём общежитии» (порог 1).
    return matches > (0 if exclude_id is not None else 1)


def legacy_payments_with_number(
    db: Session,
    dormitory_id: int,
    number: str | None,
    kinds: tuple[str, ...],
    *,
    for_update: bool = False,
) -> list[PaymentEntry]:
    """Ручные выплаты без карточки с этим номером — единая точка для денег (#348).

    Сравнение номера идёт `normalized_personnel_number`, поэтому регистр и любые
    пробелы (ведущие, хвостовые, повторные внутренние) не разделяют один номер.
    Возвращаются только строки без `source_resident_id` и `employee_id`: это
    запасной ключ для совсем старых ручных выплат, привязка идёт по карточке.
    """
    norm = normalized_personnel_number(number)
    if not norm:
        return []
    statement = (
        select(PaymentEntry)
        .where(
            PaymentEntry.dormitory_id == dormitory_id,
            PaymentEntry.kind.in_(kinds),
            PaymentEntry.source_resident_id.is_(None),
            PaymentEntry.employee_id.is_(None),
        )
        .order_by(PaymentEntry.id)
    )
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return [
        payment
        for payment in db.scalars(statement)
        if normalized_personnel_number(payment.personnel_number) == norm
    ]


def group_ids(db: Session, employee_id: str) -> list[str]:
    return group_of(db, resolve_root(db, employee_id))


def group_identities(
    employees: Mapping[str, Employee | EmployeeRef], roots: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """Идентичности группы: первое непустое значение поля по участникам.

    Поля читаются напрямую тремя атрибутами без ORM `getattr`-цикла: на
    реестре в 5 617 сотрудников это заметная доля CPU контекста (#433).
    """
    result = {
        root: {
            "full_name": employees[root].full_name,
            "personnel_number": employees[root].personnel_number,
            "phone": employees[root].phone,
        }
        for root in set(roots.values())
    }
    for employee_id, item in employees.items():
        target = result[roots[employee_id]]
        if not target["full_name"] and item.full_name:
            target["full_name"] = item.full_name
        if not target["personnel_number"] and item.personnel_number:
            target["personnel_number"] = item.personnel_number
        if not target["phone"] and item.phone:
            target["phone"] = item.phone
    return result


# Справочник «какая модель — какой ключ таблицы». Ключ у модели постоянный; своё
# имя только у пользовательской вкладки, и оно зависит от строки, а не от модели.
# Это единственное место, где описан ключ модели: `source_key`, `all_sources` и
# `source_spec` берут его отсюда.
SOURCE_KEYS: dict[type[Row], str] = {
    Resident: "residents",
    PersonnelInflow: "inflow",
    PersonnelOutflow: "outflow",
    ArchiveEntry: "archive",
}
# Модели-источники вне справочника: их таблица зовётся `custom_<id>`, и имя
# зависит от строки. Инвариант проверяется при импорте модуля, а не в проде:
# шестая модель, забытая в `SOURCE_KEYS`, иначе отдала бы 500 на
# `GET /api/personnel` и на экспорте — на первом же запросе, а не на импорте.
CUSTOM_KEYED: tuple[type[Row], ...] = (CustomTabEntry,)


def check_source_keys(
    registry: dict[type[Row], str] | None = None,
    models: tuple[type[Row], ...] = SOURCE_MODELS,
    custom: tuple[type[Row], ...] = CUSTOM_KEYED,
) -> None:
    """Проверить, что справочник ключей описывает все модели-источники.

    Вне справочника может быть только модель с ключом `custom_<id>` (строки
    пользовательской вкладки). Если шестую модель добавят в `SOURCE_MODELS` и
    забудут в `SOURCE_KEYS`, `all_sources` упала бы на первом же запросе, и
    `GET /api/personnel` с экспортом отдали бы 500. Поэтому проверка вызывается
    при импорте модуля: ломается импорт, а не прод.
    """
    missing = set(models) - set(SOURCE_KEYS if registry is None else registry) - set(custom)
    if missing:
        raise RuntimeError(
            "SOURCE_KEYS не описывает модели-источники: "
            + ", ".join(sorted(model.__name__ for model in missing))
            + "; добавьте ключ в SOURCE_KEYS или модель в CUSTOM_KEYED"
        )


check_source_keys()


def source_key(row: Row) -> str:
    """Ключ таблицы-источника строки: постоянный или `custom_<id>` вкладки."""
    key = SOURCE_KEYS.get(type(row))
    if key is not None:
        return key
    # Вне справочника остаётся только строка пользовательской вкладки — это
    # обеспечивает проверка инварианта выше.
    assert isinstance(row, CustomTabEntry)
    return f"custom_{row.tab_id}"


@dataclass(frozen=True)
class SourceSpec:
    """Разбор колонок модели-источника — один раз на модель, а не на каждую строку.

    `keys` — ключи колонок в порядке объявления таблицы (ровно тот порядок, в
    котором прежний код обходил `row.__table__.columns`); `temporal` — какие из
    них приводятся к ISO-строке; `employee_at` — позиция `employee_id` в строке
    выборки: она исключается из значений ответа. `table_key` — ключ таблицы, у
    пользовательской вкладки его нет (`custom_<id>`, см. `source_key`).
    """

    keys: tuple[str, ...]
    temporal: tuple[str, ...]
    employee_at: int
    table_key: str | None
    columns: tuple[Any, ...]


_SPECS: dict[type[Row], SourceSpec] = {}


def source_spec(model: type[Row]) -> SourceSpec:
    """Спецификация колонок модели. Стоимость — один раз на модель за процесс."""
    spec = _SPECS.get(model)
    if spec is None:
        columns = tuple(model.__table__.columns)
        spec = SourceSpec(
            keys=tuple(column.key for column in columns),
            temporal=tuple(
                column.key for column in columns if isinstance(column.type, (Date, DateTime))
            ),
            employee_at=next(
                index for index, column in enumerate(columns) if column.key == "employee_id"
            ),
            table_key=SOURCE_KEYS.get(model),
            columns=columns,
        )
        _SPECS[model] = spec
    return spec


def stringify_temporal(values: dict[str, Any], spec: SourceSpec) -> None:
    """Привести `date`/`datetime` к строке на месте — по спецификации модели.

    Раньше каждую строку-источник прогонял `json.loads(json.dumps(...))` только
    затем, чтобы превратить даты в строки. Это стоило прохода сериализации и
    разбора на каждую строку (`#237`); признак «колонка — дата или время» теперь
    известен из типа колонки и считается один раз на модель. Значения остальных
    колонок не трогаются, ответ остаётся побайтово тем же.
    """
    for key in spec.temporal:
        value = values[key]
        if value is not None:
            values[key] = value.isoformat()


def annotate(
    db: Session,
    values: dict[str, Any],
    key: str,
    lookup: dict[str, Any] | None = None,
) -> None:
    """Дописать к значениям строки то, чего нет в её колонках.

    Один помощник на два пути: ответ ручки (`all_sources`) и снимок истории,
    который пишет `record_changed` через `row_values`. Наложения обязаны совпадать
    у обоих — иначе одна и та же строка придёт в разных формах, а сравнение
    `previous.snapshot == values` начнёт сравнивать их впустую (#237).

    `lookup` — уже загруженные справочники области; с ним помощник не делает ни
    одного запроса, без него недостающие значения читаются из базы.
    """
    dormitory_id = values["dormitory_id"]
    dormitory = (
        lookup["dormitories"].get(dormitory_id)
        if lookup is not None
        else db.get(Dormitory, dormitory_id)
    )
    values["dormitory_name"] = dormitory.name if dormitory else "Удалённое общежитие"
    values["client_name"] = dormitory.client_name if dormitory else ""
    # Хостел узнаётся по значению, а не по типу строки: `hostel_id` есть только у
    # `Resident`, и это закреплено тестом, а не комментарием.
    hostel_id = values.get("hostel_id")
    if hostel_id:
        hostel = (
            lookup["hostels"].get(hostel_id) if lookup is not None else db.get(Hostel, hostel_id)
        )
        values["hostel_name"] = hostel.name if hostel else None
    binding = (
        lookup["bindings"].get((dormitory_id, key))
        if lookup is not None
        else db.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == dormitory_id, PersonnelBinding.table_key == key
            )
        )
    )
    if binding:
        custom = values.get("custom_values") or {}
        for field, column_id in binding.fields.items():
            value = custom.get(str(column_id))
            if value is not None:
                values[field] = str(value)


def row_values(db: Session, row: Row, lookup: dict[str, Any] | None = None) -> dict[str, Any]:
    """Значения строки-источника для ответа и для снимка истории.

    Дата и время приводятся к строке явно, а не проходом `json.dumps`/`json.loads`
    по всей строке: проход сериализовал и заново разбирал каждое значение ради
    `date`/`datetime`-колонок, и на 20 000 строк это была измеримая доля времени
    ответа `GET /api/personnel` (#237). Остальные значения не трогаются — ответ
    остаётся побайтово тем же.
    """
    spec = source_spec(type(row))
    values: dict[str, Any] = {key: getattr(row, key) for key in spec.keys}
    del values["employee_id"]
    stringify_temporal(values, spec)
    annotate(db, values, source_key(row), lookup)
    return values


def add_aliases(db: Session, employee_id: str, values: dict[str, Any]) -> None:
    existing = {
        (a.field, a.value)
        for a in db.scalars(select(EmployeeAlias).where(EmployeeAlias.employee_id == employee_id))
    }
    for field in IDENTITY_FIELDS:
        raw = str(values.get(field) or "").strip()
        if len(raw) > {"full_name": 255, "personnel_number": 40, "phone": 30}[field]:
            continue
        value = normalized(field, raw)
        if value and (field, value) not in existing:
            db.add(EmployeeAlias(employee_id=employee_id, field=field, value=value, raw_value=raw))
            existing.add((field, value))
    db.flush()


def event(
    db: Session,
    employee_id: str,
    kind: str,
    title: str,
    actor_id: int | None,
    *,
    dormitory_id: int | None = None,
    source_table: str | None = None,
    source_id: int | None = None,
    snapshot: dict[str, Any] | None = None,
    happened_on: date | None = None,
) -> None:
    db.add(
        EmployeeEvent(
            employee_id=employee_id,
            kind=kind,
            title=title,
            actor_id=actor_id,
            dormitory_id=dormitory_id,
            source_table=source_table,
            source_id=source_id,
            snapshot=snapshot or {},
            happened_on=happened_on or today(),
        )
    )


def sync_card_identity(db: Session, employee_id: str, fields: dict[str, Any]) -> None:
    """Переносит непустые поля карточки во все её строки (#350, #366).

    Read-only ФИО/Т·н/телефон в строках не должны расходиться с карточкой после
    правки в «Персонале». Пустое значение не затирает непустое: очистка
    карточки не чистит таблицу. Телефон идёт в системное поле строки
    («Номер телефона» проживающих или named-«Телефон» притока/оттока), даже
    если этот столбец скрыт; связанные пользовательские столбцы получают только
    ФИО и табельный номер.
    """
    changes = {
        field: value
        for field, value in fields.items()
        if field in IDENTITY_FIELDS and str(value if value is not None else "").strip()
    }
    if not changes:
        return
    from app.table_data import named_phone_column, normalize_value

    bindings = {
        (item.dormitory_id, item.table_key): item for item in db.scalars(select(PersonnelBinding))
    }
    columns_cache: dict[tuple[int, str], list[TableColumn]] = {}

    def columns_for_row(dormitory_id: int, table_key: str) -> list[TableColumn]:
        key = (dormitory_id, table_key)
        if key not in columns_cache:
            columns_cache[key] = list(
                db.scalars(
                    select(TableColumn).where(
                        TableColumn.dormitory_id == dormitory_id,
                        TableColumn.table_key == table_key,
                    )
                )
            )
        return columns_cache[key]

    def apply_binding(row: Any, key: str) -> None:
        binding = bindings.get((row.dormitory_id, key))
        if binding is None:
            return
        custom: dict[str, Any] = dict(row.custom_values)
        # У пользовательских таблиц системные ФИО/Т·н/телефон живут в binding и
        # пишутся даже скрытыми. У стандартных таблиц телефон остаётся в системном
        # поле строки, а связанный пользовательский столбец не трогаем (#366).
        custom_table = key.startswith("custom_")
        for field, column_id in binding.fields.items():
            if field not in changes:
                continue
            if field == "phone" and not custom_table:
                continue
            column = db.get(TableColumn, column_id)
            if column is None or (not custom_table and column.archived):
                continue
            value = normalize_value(column, changes[field])
            if value is not None:
                custom[str(column_id)] = value
        row.custom_values = custom

    def apply_named_phone(row: Any, key: str) -> None:
        if "phone" not in changes:
            return
        column = named_phone_column(columns_for_row(row.dormitory_id, key), include_archived=True)
        if column is None:
            return
        custom: dict[str, Any] = dict(row.custom_values or {})
        custom[str(column.id)] = normalize_value(column, changes["phone"])
        row.custom_values = custom

    ids = group_ids(db, employee_id)
    standard_models: tuple[tuple[str, type[Any]], ...] = (
        ("residents", Resident),
        ("inflow", PersonnelInflow),
        ("outflow", PersonnelOutflow),
    )
    for key, model in standard_models:
        rows: list[Any] = list(db.scalars(select(model).where(model.employee_id.in_(ids))))
        for row in rows:
            for field, value in changes.items():
                if hasattr(row, field):
                    setattr(row, field, value)
            apply_binding(row, key)
            apply_named_phone(row, key)
    linked_models: tuple[type[Any], ...] = (CustomTabEntry, ArchiveEntry)
    for model in linked_models:
        linked_rows: list[Any] = list(db.scalars(select(model).where(model.employee_id.in_(ids))))
        for row in linked_rows:
            key = f"custom_{row.tab_id}" if isinstance(row, CustomTabEntry) else "archive"
            apply_binding(row, key)


def record_changed(
    db: Session,
    row: Row,
    actor_id: int | None,
    *,
    kind: str | None = None,
    title: str | None = None,
    happened_on: date | None = None,
    new_employee: bool = False,
    snapshot_extra: dict[str, Any] | None = None,
    write_identity: bool = True,
) -> None:
    """Вызывается в той же транзакции, что исходное изменение, до удаления строки.

    `write_identity=False` — событие и снимок пишутся, но карточка не
    заполняется из строки. Основные таблицы (`residents`, `inflow`, `outflow`)
    не пишут в `Employee` никогда: источник истины — карточка (#366), поэтому
    правка строки не меняет ФИО, Т·н и телефон сотрудника. Телефон не
    переносится в карточку ни из одной таблицы.
    """
    identity_lock(db)
    db.flush()
    values = row_values(db, row)
    key = source_key(row)
    mapped_fields = row_card_fields(db, row, key)
    identity_values = {**values, **mapped_fields}
    valid_identity = {
        field: identity_values.get(field)
        if len(str(identity_values.get(field) or ""))
        <= {"full_name": 255, "personnel_number": 40, "phone": 30}[field]
        else None
        for field in IDENTITY_FIELDS
    }
    tab = db.get(CustomTab, row.tab_id) if isinstance(row, CustomTabEntry) else None
    label = tab.name if tab else SOURCE_NAMES.get(key, key)
    values["source_name"] = label
    previous = next(
        (
            entry
            for entry in db.scalars(
                select(EmployeeEvent)
                .where(EmployeeEvent.source_table == key, EmployeeEvent.source_id == row.id)
                .order_by(EmployeeEvent.id.desc())
            )
            if "custom_values" in entry.snapshot
        ),
        None,
    )
    if not row.employee_id:
        # Карточку создаёт только раздел «Персонал» (#350). Строка без
        # `employee_id` — legacy до релиза 5: события у неё не пишутся.
        return
    employee, ids = employee_group(db, row.employee_id)
    if write_identity and key not in ("residents", "inflow", "outflow"):
        kept_empty: set[tuple[str, str]] = set()
        if not new_employee and any(
            value and not getattr(employee, field) for field, value in mapped_fields.items()
        ):
            dormitory = db.get(Dormitory, row.dormitory_id)
            if dormitory is not None:
                kept_empty = explicitly_empty_fields(db, [employee.id], dormitory.organization_id)
        sole_source = (
            employee.id == row.employee_id
            and len(ids) == 1
            and sum(
                db.scalar(
                    select(func.count()).select_from(model).where(model.employee_id == employee.id)
                )
                or 0
                for model in (
                    Resident,
                    PersonnelInflow,
                    PersonnelOutflow,
                    CustomTabEntry,
                    ArchiveEntry,
                )
            )
            == 1
        )
        for field in IDENTITY_FIELDS:
            if field == "phone":
                # Телефон таблицы в карточку не пишется (#366).
                continue
            if field in mapped_fields:
                value = mapped_fields[field]
                if (
                    value
                    and (employee.id, field) not in kept_empty
                    and (new_employee or not getattr(employee, field))
                ):
                    # Пустое поле основной карточки может заполняться из присоединённой.
                    column = getattr(Employee, field)
                    has_merged_value = len(ids) > 1 and db.scalar(
                        select(column).where(Employee.id.in_(ids), column != "").limit(1)
                    )
                    if not has_merged_value:
                        setattr(employee, field, value)
                continue
            if (
                employee.id == row.employee_id
                and not getattr(employee, field)
                and valid_identity.get(field)
            ) or (
                sole_source
                and previous
                and field in values
                and getattr(employee, field) == previous.snapshot.get(field)
            ):
                setattr(employee, field, valid_identity[field])
    add_aliases(db, row.employee_id, identity_values)
    if not kind and previous and previous.snapshot == values:
        return
    first = previous is None
    event_kind = kind or (
        "outflow"
        if key == "outflow" and first
        else "arrival"
        if key in ("residents", "inflow") and first
        else "source"
    )
    if first and happened_on is None:
        raw_date = values.get(
            "departure_date"
            if key == "outflow"
            else "settlement_date"
            if key == "inflow"
            else "shift_start"
        )
        if raw_date:
            with suppress(ValueError):
                happened_on = date.fromisoformat(raw_date)
    event(
        db,
        row.employee_id,
        event_kind,
        title or f"{label} · {'добавлена запись' if first else 'обновлены данные'}",
        actor_id,
        dormitory_id=row.dormitory_id,
        source_table=key,
        source_id=row.id,
        snapshot={**values, **snapshot_extra} if snapshot_extra else values,
        happened_on=happened_on,
    )
    db.flush()


def clear_source_rows(
    db: Session,
    dormitory: Dormitory,
    key: str,
    rows: Sequence[Resident | PersonnelInflow | PersonnelOutflow],
    actor_id: int,
) -> None:
    if not rows:
        return
    identity_lock(db)
    binding = db.scalar(
        select(PersonnelBinding).where(
            PersonnelBinding.dormitory_id == dormitory.id, PersonnelBinding.table_key == key
        )
    )
    lookup = {
        "dormitories": {dormitory.id: dormitory},
        "hostels": {
            item.id: item
            for item in db.scalars(select(Hostel).where(Hostel.dormitory_id == dormitory.id))
        }
        if key == "residents"
        else {},
        "bindings": {(dormitory.id, key): binding},
    }
    source_name = SOURCE_NAMES[key]
    title = f"Очищен список «{source_name}»"
    happened_on = today()
    # Для связанных строк достаточно сохранить снимок в истории существующей карточки.
    # Пакеты ограничивают размер flush, всю очистку фиксирует одна транзакция.
    for batch in batched(rows, 1000):
        for row in batch:
            if not row.employee_id:
                record_changed(
                    db, row, actor_id, kind="deleted", title=title, happened_on=happened_on
                )
                continue
            event(
                db,
                row.employee_id,
                "deleted",
                title,
                actor_id,
                dormitory_id=dormitory.id,
                source_table=key,
                source_id=row.id,
                snapshot={**row_values(db, row, lookup), "source_name": source_name},
                happened_on=happened_on,
            )
        for row in batch:
            db.delete(row)
        db.flush()


def fulfill_arrival(db: Session, resident: Resident, actor_id: int) -> None:
    if not resident.employee_id:
        return
    ids = group_ids(db, resident.employee_id)
    for plan in db.scalars(
        select(EmployeePlan).where(
            EmployeePlan.employee_id.in_(ids),
            EmployeePlan.kind == "arrival",
            EmployeePlan.dormitory_id == resident.dormitory_id,
            EmployeePlan.date <= today(),
        )
    ):
        event(
            db,
            plan.employee_id,
            "plan",
            "План заезда выполнен · оформлено проживание",
            actor_id,
            dormitory_id=resident.dormitory_id,
            snapshot={
                "date": plan.date.isoformat(),
                "end": plan.end.isoformat() if plan.end else None,
            },
        )
        db.delete(plan)


@dataclass(frozen=True)
class SourceRecord:
    """Строка-источник, уже превращённая в значения ответа.

    Раньше `all_sources` отдавал пару «ORM-объект + его значения». Объект нужен
    был только чтобы прочитать три поля (`employee_id`, `id`, `dormitory_id`) и
    тип строки, а стоил материализации 20 000 ORM-объектов и `getattr` по каждой
    колонке. Здесь эти три поля вынесены рядом со значениями: строки-источники
    читаются запросом по колонкам (issue #237).
    """

    table_key: str
    row_id: Any
    dormitory_id: int
    employee_id: str | None
    values: dict[str, Any]


def all_sources(
    db: Session,
    dormitory_ids: list[int],
    dormitories: list[Any] | None = None,
    *,
    employee_ids: Collection[str] | None = None,
) -> list[SourceRecord]:
    """Строки-источники только по перечисленным общежитиям.

    Область (`dormitory_ids`) разрешает вызывающий слой: принадлежность данных
    организации считается по корню — общежитию, — а не по каждой дочерней строке.

    `dormitories` — уже загруженный справочник общежитий области: `workspace`
    читает его сам (он отдаёт его в ответ), и второй `SELECT` по той же таблице
    был лишним выполнением в каждом запросе. Не передан — читается здесь же.

    `employee_ids` сужает выборку до карточек страницы (#251): `None` — строки
    всей области, пустое множество — ни одной.

    Читаются колонки, а не ORM-объекты: на объёме стенда (20 000 строк) одно
    создание объектов стоило дольше, чем весь остальной запрос (`#237`).
    """
    if employee_ids is not None and not employee_ids:
        return []
    if dormitories is None:
        dormitories = list(db.scalars(select(Dormitory).where(Dormitory.id.in_(dormitory_ids))))
    lookup: dict[str, Any] = {
        "dormitories": {item.id: item for item in dormitories},
        "hostels": {
            item.id: item
            for item in db.execute(
                select(Hostel.id, Hostel.name).where(Hostel.dormitory_id.in_(dormitory_ids))
            )
        },
        "bindings": {
            (item.dormitory_id, item.table_key): item
            for item in db.scalars(
                select(PersonnelBinding).where(PersonnelBinding.dormitory_id.in_(dormitory_ids))
            )
        },
    }
    result: list[SourceRecord] = []
    for model in SOURCE_MODELS:
        spec = source_spec(model)
        condition = [model.employee_id.is_not(None), model.dormitory_id.in_(dormitory_ids)]
        if employee_ids is not None:
            # Ограничение страницы (#251): читаются строки только отобранных
            # карточек, а не всей области.
            condition.append(model.employee_id.in_(employee_ids))
        rows = db.execute(select(*spec.columns).where(*condition))
        for row in rows:
            employee_id = row[spec.employee_at]
            # Порядок ключей — порядок колонок таблицы, как и раньше: он виден в
            # JSON ответа, поэтому собирается тот же самый dict.
            values: dict[str, Any] = dict(zip(spec.keys, row, strict=False))
            del values["employee_id"]
            stringify_temporal(values, spec)
            key = spec.table_key or f"custom_{values['tab_id']}"
            annotate(db, values, key, lookup)
            result.append(
                SourceRecord(
                    table_key=key,
                    row_id=values["id"],
                    dormitory_id=values["dormitory_id"],
                    employee_id=employee_id,
                    values=values,
                )
            )
    return result


def source_rows(
    db: Session, dormitory_ids: list[int], employee_ids: list[str] | None = None
) -> list[tuple[Row, dict[str, Any]]]:
    """Строки-источники вместе с ORM-объектами — для точечных карточек.

    Массовому чтению (`all_sources`) объекты не нужны: там весь смысл в том,
    чтобы не материализовать десятки тысяч строк (`#237`). Карточке сотрудника
    и плану заезда, наоборот, нужны сами объекты: `record_value` дочитывает
    вычисляемые колонки пользовательских вкладок, а тип строки — корень заезда.
    Поэтому здесь остаётся прежний путь «объект + значения», но выборка сужена
    до `employee_ids`, если они переданы.
    """
    lookup: dict[str, Any] = {
        "dormitories": {
            item.id: item
            for item in db.scalars(select(Dormitory).where(Dormitory.id.in_(dormitory_ids)))
        },
        "hostels": {
            item.id: item
            for item in db.execute(
                select(Hostel.id, Hostel.name).where(Hostel.dormitory_id.in_(dormitory_ids))
            )
        },
        "bindings": {
            (item.dormitory_id, item.table_key): item
            for item in db.scalars(
                select(PersonnelBinding).where(PersonnelBinding.dormitory_id.in_(dormitory_ids))
            )
        },
    }
    return [
        (cast(Row, row), row_values(db, cast(Row, row), lookup))
        for model in SOURCE_MODELS
        for row in db.scalars(
            select(model).where(
                model.employee_id.in_(employee_ids)
                if employee_ids is not None
                else model.employee_id.is_not(None),
                model.dormitory_id.in_(dormitory_ids),
            )
        )
    ]


def source_summary(row: Row, values: dict[str, Any], tabs: dict[str, str]) -> dict[str, Any]:
    key = source_key(row)
    return {
        "table_key": key,
        "row_id": row.id,
        "dormitory_id": row.dormitory_id,
        "source_name": tabs.get(key, SOURCE_NAMES.get(key, key)),
        "values": values,
    }


def employee_group_in_scope(db: Session, ids: list[str], dormitory_ids: list[int]) -> bool:
    if any(
        db.scalar(
            select(model.id)
            .where(model.employee_id.in_(ids), model.dormitory_id.in_(dormitory_ids))
            .limit(1)
        )
        is not None
        for model in SOURCE_MODELS
    ):
        return True
    history = (
        select(EmployeeEvent.id)
        .where(
            EmployeeEvent.employee_id.in_(ids),
            EmployeeEvent.dormitory_id.in_(dormitory_ids),
        )
        .limit(1)
    )
    return db.scalar(history) is not None


def employee_in_scope(
    db: Session,
    employee_id: str,
    dormitory_ids: list[int],
    *,
    organization_id: int | None = None,
) -> Employee:
    """Карточка сотрудника в пределах области. Иначе — `404`, как за несуществующую.

    Видимость — организация карточки (#339) или, для старых карточек без
    организации, строка либо событие в общежитиях области. Карточка известной
    чужой организации не видна, даже если у неё есть строка здесь.
    """
    employee = get_employee(db, employee_id)
    ids = group_ids(db, employee_id)
    known = {
        item
        for item in db.scalars(select(Employee.organization_id).where(Employee.id.in_(ids)))
        if item is not None
    }
    if organization_id is not None and known and organization_id not in known:
        raise HTTPException(404, "Карточка сотрудника не найдена")
    if (organization_id is not None and organization_id in known) or employee_group_in_scope(
        db, ids, dormitory_ids
    ):
        return employee
    raise HTTPException(404, "Карточка сотрудника не найдена")


def identity_index(
    db: Session,
    dormitory_ids: list[int],
    *,
    organization_id: int | None = None,
) -> tuple[dict[str, Employee], dict[str, str], dict[str, dict[str, set[str]]]]:
    """Индекс личностей для подбора кандидатов.

    Для организации (`organization_id`) подбираются карточки по всей организации
    (#422): архивные карточки и карточки чужой организации не участвуют.
    Без организации остаётся прежняя область общежитий.
    """
    employees, roots = root_map(db)
    if organization_id is not None:
        foreign = {
            roots[item.id]
            for item in employees.values()
            if item.organization_id is not None and item.organization_id != organization_id
        }
        active = {
            roots[item.id] for item in employees.values() if item.organization_id == organization_id
        }
        active -= foreign
        active -= archived_card_roots(db, roots)
    else:
        active = {
            roots[id]
            for id in db.scalars(
                select(EmployeeEvent.employee_id)
                .where(EmployeeEvent.dormitory_id.in_(dormitory_ids))
                .distinct()
            )
            # Событие может ссылаться на отсутствующую карточку (исторические данные,
            # SQLite без внешних ключей): такая запись не должна ронять подбор.
            if id in roots
        }
        for model in SOURCE_MODELS:
            active.update(
                roots[id]
                for id in db.scalars(
                    select(model.employee_id)
                    .where(
                        model.employee_id.is_not(None),
                        model.dormitory_id.in_(dormitory_ids),
                    )
                    .distinct()
                )
                if id in roots
            )
    aliases: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for alias in db.scalars(select(EmployeeAlias)):
        root = roots.get(alias.employee_id)
        if root is not None and root in active:
            aliases[root][alias.field].add(alias.value)
    for item in employees.values():
        if roots[item.id] not in active:
            continue
        for field in IDENTITY_FIELDS:
            if value := normalized(field, getattr(item, field)):
                aliases[roots[item.id]][field].add(value)
    return employees, roots, aliases


def score_match(
    left: dict[str, set[str]], right: dict[str, set[str]]
) -> tuple[int, list[str], list[str]]:
    score = 0
    evidence: list[str] = []
    differences: list[str] = []
    labels = {"personnel_number": "Табельный номер", "phone": "Телефон", "full_name": "ФИО"}
    for field, weight in (("personnel_number", 50), ("phone", 55), ("full_name", 35)):
        a, b = left.get(field, set()), right.get(field, set())
        if a & b:
            score += weight
            evidence.append(f"Совпадает {labels[field].lower()}")
        elif a and b:
            differences.append(f"Различается {labels[field].lower()}")
    if not (left.get("full_name", set()) & right.get("full_name", set())):
        names = [
            (a, b) for a in left.get("full_name", set()) for b in right.get("full_name", set())
        ]
        if any(
            a.split()[0] == b.split()[0] or SequenceMatcher(None, a, b).ratio() >= 0.82
            for a, b in names
        ):
            score += 15
            evidence.append("Похожее ФИО или совпадает фамилия")
    return score, evidence, differences


def check_identity(
    db: Session,
    fields: IdentityFields,
    dormitory_ids: list[int],
    *,
    organization_id: int | None = None,
) -> dict[str, Any]:
    employees, roots, aliases = identity_index(db, dormitory_ids, organization_id=organization_id)
    query = {
        field: {value} if (value := normalized(field, getattr(fields, field))) else set()
        for field in IDENTITY_FIELDS
    }
    identities = group_identities(employees, roots)
    candidates: list[dict[str, Any]] = []
    sources = all_sources(db, dormitory_ids)
    for employee_id in sorted(aliases):
        score, evidence, differences = score_match(query, aliases[employee_id])
        if score == 0:
            continue
        employee = employees[employee_id]
        locations = sorted(
            {
                source.values["dormitory_name"]
                for source in sources
                if roots.get(source.employee_id or "") == employee_id
            }
        )
        candidates.append(
            {
                "id": employee.id,
                **identities[employee_id],
                "identity_status": employee.identity_status,
                "dormitories": locations,
                "score": score,
                "evidence": evidence,
                "differences": differences,
            }
        )
    candidates.sort(key=lambda item: (-item["score"], item["full_name"] or "", item["id"]))
    token = digest(
        {
            "fields": fields.model_dump(),
            "candidates": candidates,
            "values": {
                item["id"]: {field: sorted(values) for field, values in aliases[item["id"]].items()}
                for item in candidates
            },
        }
    )
    return {"candidates": candidates, "check_token": token}


def choose_identity(
    db: Session,
    choice: IdentityChoice,
    dormitory_ids: list[int],
    *,
    organization_id: int | None = None,
) -> Employee:
    identity_lock(db)
    fields = IdentityFields(**{field: getattr(choice, field) for field in IDENTITY_FIELDS})
    checked = check_identity(db, fields, dormitory_ids, organization_id=organization_id)
    if checked["check_token"] != choice.check_token:
        raise HTTPException(
            409, "Список совпадений изменился. Повторите проверку перед сохранением"
        )
    if choice.mode == "existing":
        # Привязка не ограничена общежитием коменданта (#422), но карточка
        # чужой организации по-прежнему не проходит.
        return employee_in_scope(
            db,
            str(choice.employee_id),
            dormitory_ids,
            organization_id=organization_id,
        )
    employee = Employee(
        **fields.model_dump(),
        identity_status="confirmed" if choice.mode == "new" else "pending",
        organization_id=organization_id,
    )
    db.add(employee)
    db.flush()
    add_aliases(db, employee.id, fields.model_dump())
    return employee


@dataclass(frozen=True)
class WorkspaceContext:
    """Данные поверхности, общие для карточек, столбцов и превью блоков."""

    dormitory_ids: list[int]
    employees: dict[str, EmployeeRef]
    roots: dict[str, str]
    identities: dict[str, dict[str, Any]]
    dormitories: list[Any]
    tabs: dict[str, str]
    members: frozenset[str] | None = None
    """Чьи карточки собирать: `None` — всех корней области (#251).

    Страница людей собирает карточки только для отобранных строк, поэтому
    ограничение живёт в контексте, а не третьим аргументом `employee_cards`:
    сигнатура `employee_cards(db, context)` остаётся прежней.
    """

    organization_roots: frozenset[str] = frozenset()
    """Корни карточек организации для поиска: без архивных и чужих (#339, #422)."""

    organization_all_roots: frozenset[str] = frozenset()
    """Все корни карточек организации для кадровых чтений, включая архивные (#422)."""

    foreign_roots: frozenset[str] = frozenset()
    """Корни карточек другой организации — они не попадают в список (#339)."""


def archived_card_roots(db: Session, roots: dict[str, str]) -> frozenset[str]:
    """Корни карточек, у которых все строки и события с общежитием — в архивных.

    Событие без общежития (создание карточки, заметки, смена номера) не
    привязывает карточку к действующему дому и архивной её не делает: важны
    только записи, реально относящиеся к общежитию. Карточка без единой такой
    записи тоже не архивная — её заводят в «Персонале» до оформления.
    """
    archived_ids = select(Dormitory.id).where(Dormitory.is_archived.is_(True))
    if db.scalar(archived_ids.limit(1)) is None:
        return frozenset()
    # Один UNION вместо двух: у каждой строки сразу признак «есть в действующем
    # доме». Так `with_sources` и `active` считаются одним обходом таблиц
    # источников, а не двумя одинаковыми (#433).
    rows = union_all(
        *[
            select(
                model.employee_id.label("employee_id"),
                model.dormitory_id.notin_(archived_ids).label("active"),
            ).where(model.employee_id.is_not(None))
            for model in SOURCE_MODELS
        ],
        select(
            EmployeeEvent.employee_id.label("employee_id"),
            EmployeeEvent.dormitory_id.notin_(archived_ids).label("active"),
        ).where(
            EmployeeEvent.employee_id.is_not(None),
            EmployeeEvent.dormitory_id.is_not(None),
        ),
    ).subquery()
    with_sources: set[str] = set()
    active: set[str] = set()
    result_rows = cast(
        Iterable[tuple[str, bool]],
        db.execute(select(rows.c.employee_id, rows.c.active).distinct()),
    )
    for employee_id, is_active in result_rows:
        with_sources.add(employee_id)
        if is_active:
            active.add(employee_id)
    mapped_with_sources = {roots[item] for item in with_sources if item in roots}
    mapped_active = {roots[item] for item in active if item in roots}
    return frozenset(mapped_with_sources - mapped_active)


def workspace_context(
    db: Session,
    dormitory_ids: list[int],
    organization_id: int | None = None,
    *,
    include_archived: bool = True,
) -> WorkspaceContext:
    """Люди, корни слияний, общежития области и вкладки — один раз на запрос.

    `include_archived=False` — вызывающему не нужен список карточек без архивных
    (например, `GET /api/personnel/cards`): тогда UNION по источникам не идёт.
    """
    # Подэтапы контекста размечены отдельно (#375): по ним видно, какая часть
    # `context` стоит секунду на проде. Разметка ничего не меняет в расчётах.
    with stage("context_root_map"):
        employees, roots = employee_registry(db)
    organization_roots: frozenset[str] = frozenset()
    organization_all_roots: frozenset[str] = frozenset()
    foreign_roots: frozenset[str] = frozenset()
    if organization_id is not None:
        foreign_roots = frozenset(
            roots[item_id]
            for item_id, item in employees.items()
            if item.organization_id is not None and item.organization_id != organization_id
        )
        # Общая база карточек организации (#422): в поиск входит любой корень
        # организации, у которого есть история не только в архивных общежитиях.
        # Кадровые чтения (`/cards`) видят и архивные карточки, но строки и
        # события при этом всё равно читаются только по области роли.
        #
        # Источники читаются одним `UNION` вместо списка идентификаторов в `IN`
        # (#375): границу задаёт сам запрос.
        with stage("context_with_sources"):
            archived = archived_card_roots(db, roots) if include_archived else frozenset()
        organization_all_roots = (
            frozenset(
                roots[item_id]
                for item_id, item in employees.items()
                if item.organization_id == organization_id
            )
            - foreign_roots
        )
        organization_roots = organization_all_roots - archived
    with stage("context_identities"):
        identities = group_identities(employees, roots)
    with stage("context_tabs"):
        tabs = {f"custom_{tab.id}": tab.name for tab in db.scalars(select(CustomTab))}
    return WorkspaceContext(
        dormitory_ids=list(dormitory_ids),
        employees=employees,
        roots=roots,
        identities=identities,
        dormitories=list(
            db.execute(
                select(
                    Dormitory.id,
                    Dormitory.name,
                    Dormitory.client_name,
                    Dormitory.is_archived,
                    Dormitory.resident_history_since,
                )
                .where(Dormitory.id.in_(dormitory_ids))
                .order_by(Dormitory.name, Dormitory.id)
            )
        ),
        tabs=tabs,
        organization_roots=organization_roots,
        organization_all_roots=organization_all_roots,
        foreign_roots=foreign_roots,
    )


def employee_cards(db: Session, context: WorkspaceContext) -> list[dict[str, Any]]:
    """Карточки людей области: источники, проживание, история и варианты ФИО.

    Этапы размечены для события `slow_sql_request` (#237): по ним видно, сколько
    времени уходит на загрузку строк-источников, журнал и сборку карточек.

    `context.members` ограничивает выборку корнями отобранной страницы (#251):
    тогда строки-источники читаются только для них, а не для всей области.
    Первые шаги (состав групп и варианты ФИО) тоже сужены этим множеством.
    """
    wanted = context.members
    # Корневые карточки и их состав — одним проходом по `roots`. Прежний вариант
    # перебирал `roots` целиком внутри цикла по карточкам: O(карточек × карточек).
    members: dict[str, list[str]] = defaultdict(list)
    for member, root in context.roots.items():
        if wanted is None or root in wanted:
            members[root].append(member)
    targets = set(members)
    # Строки-источники читаются по всем участникам отобранных групп, а не только
    # по корням: у присоединённой карточки свои строки, и карточка группы обязана
    # их показать (#251).
    group: set[str] | None = None
    if wanted is not None:
        group = {member for ids in members.values() for member in ids}
    sources: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with stage("sources"):
        for source in all_sources(
            db, context.dormitory_ids, context.dormitories, employee_ids=group
        ):
            source_root = context.roots.get(source.employee_id or "")
            if source_root is None:
                # Карточка удалена, а строка-источник осталась с осиротевшим
                # `employee_id`: относить её не к кому, пропускаем (#406).
                continue
            sources[source_root].append(
                {
                    "table_key": source.table_key,
                    "row_id": source.row_id,
                    "dormitory_id": source.dormitory_id,
                    "source_name": context.tabs.get(
                        source.table_key, SOURCE_NAMES.get(source.table_key, source.table_key)
                    ),
                    "values": source.values,
                }
            )
    history_dorms: dict[str, set[int]] = defaultdict(set)
    history_ids: set[str] = set()
    with stage("events"):
        # Журнал раньше читался построчно: по строке на каждое событие человека.
        # Здесь из SQL приходят только различные пары «человек — общежитие», а
        # множество людей и их общежития собираются из них (#251).
        events = select(EmployeeEvent.employee_id, EmployeeEvent.dormitory_id).where(
            EmployeeEvent.dormitory_id.in_(context.dormitory_ids)
        )
        if group is not None:
            # Ограниченный контекст (страница, превью блоков) собирает карточки
            # только отобранных групп. Читаем журнал по всем их участникам, а не
            # по одним корням: у присоединённого участника может быть единственное
            # событие, на котором держится карточка группы (#261).
            events = events.where(EmployeeEvent.employee_id.in_(group))
        for employee_id, dormitory_id in db.execute(events.distinct()):
            event_root = context.roots.get(employee_id)
            if event_root is None:
                continue
            history_ids.add(event_root)
            if dormitory_id:
                history_dorms[event_root].add(dormitory_id)
    variants: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    with stage("aliases"):
        alias_ids = [member for target in targets for member in members[target]]
        aliases = select(EmployeeAlias)
        if wanted is not None:
            aliases = aliases.where(EmployeeAlias.employee_id.in_(alias_ids))
        for alias in db.scalars(aliases):
            alias_root = context.roots.get(alias.employee_id)
            if alias_root is not None:
                variants[alias_root][alias.field].add(alias.raw_value)
    result = []
    with stage("assemble"):
        for id in sorted(targets):
            if id in context.foreign_roots:
                # Карточка чужой организации не показывается, даже если у неё
                # есть строка-источник в общежитии этой организации (#339).
                continue
            item = context.employees[id]
            rows = sources[id]
            if (
                not rows
                and id not in history_ids
                and id not in context.organization_roots
                and id not in context.organization_all_roots
            ):
                continue
            current = [source for source in rows if source["table_key"] == "residents"]
            result.append(
                {
                    "id": id,
                    **context.identities[id],
                    "identity_status": item.identity_status,
                    "member_ids": sorted(members[id]),
                    "sources": rows,
                    "current": current,
                    "history_dormitory_ids": sorted(history_dorms[id]),
                    "variants": {field: sorted(values) for field, values in variants[id].items()},
                }
            )
    return result


def dormitory_list(context: WorkspaceContext) -> list[dict[str, Any]]:
    return [
        {"id": d.id, "name": d.name, "client_name": d.client_name, "is_archived": d.is_archived}
        for d in context.dormitories
    ]


def source_columns_response(db: Session, context: WorkspaceContext) -> list[dict[str, Any]]:
    """Столбцы исходных таблиц области — они же поля условий страницы (#247)."""
    return [
        {
            "id": column.id,
            "dormitory_id": column.dormitory_id,
            "table_key": column.table_key,
            "source_name": context.tabs.get(column.table_key, SOURCE_NAMES.get(column.table_key)),
            "name": column.name,
            "kind": column.kind,
            "builtin_key": column.builtin_key,
            "options": column.options,
        }
        for column in db.scalars(
            select(TableColumn)
            .where(
                TableColumn.archived.is_(False),
                TableColumn.kind != "action",
                TableColumn.dormitory_id.in_(context.dormitory_ids),
            )
            .order_by(TableColumn.dormitory_id, TableColumn.table_key, TableColumn.position)
        )
        if column.table_key in SOURCE_NAMES or column.table_key in context.tabs
    ]


def limited_context(context: WorkspaceContext, ids: Iterable[str]) -> WorkspaceContext:
    """Копия контекста, ограниченная корнями отобранной страницы (#251)."""
    return replace(context, members=frozenset(ids))


def cards_by_ids(
    db: Session, context: WorkspaceContext, ids: Iterable[str]
) -> list[dict[str, Any]]:
    """Карточки только для перечисленных корней — в порядке `ids`.

    `employee_cards` отдаёт карточки по возрастанию `id`; страница и превью
    блоков показывают свой порядок (`sort_name`, а для `ending` — конец вахты),
    поэтому результат переставляется здесь.
    """
    wanted = [id for id in ids if id in context.employees]
    if not wanted:
        return []
    cards = employee_cards(db, limited_context(context, wanted))
    by_id = {card["id"]: card for card in cards}
    return [by_id[id] for id in wanted if id in by_id]


def sources_loader(
    db: Session, context: WorkspaceContext
) -> Callable[[Sequence[int], set[str]], list[SourceRecord]]:
    """Загрузчик строк-источников для условий по столбцам (#251).

    Отдаётся `app.personnel_query` вызывающим слоем: этот модуль зависит от
    `all_sources`, а модуль отбора — нет, поэтому цикл модулей не заводится.
    """

    def load(dormitory_ids: Sequence[int], employee_ids: set[str]) -> list[SourceRecord]:
        return all_sources(db, list(dormitory_ids), context.dormitories, employee_ids=employee_ids)

    return load


def page_view(
    db: Session,
    context: WorkspaceContext,
    criteria: ListCriteria,
    *,
    day: date,
    number: int,
    per_page: int,
    dormitories: list[dict[str, Any]],
    source_columns: list[dict[str, Any]],
) -> tuple[list[str], int, dict[str, int]]:
    """Корни страницы, общее число и сводка по фильтрам — из одного отбора.

    Отбор (`candidates`) уже содержит множества по каждому фильтру срока, поэтому
    `totals` считаются пересечением с ним, а не новым проходом по базе (#375).
    Число каждого фильтра совпадает с `total` одноимённой страницы.
    """
    found = candidates(
        db,
        roots=context.roots,
        identities=context.identities,
        tabs=context.tabs,
        dormitory_ids=context.dormitory_ids,
        criteria=criteria,
        day=day,
        dormitories=dormitories,
        source_columns=source_columns,
        load_sources=sources_loader(db, context),
        organization_roots=context.organization_roots,
        foreign_roots=context.foreign_roots,
    )
    selected, total = person_page(
        db, candidates=found, employees=context.employees, number=number, per_page=per_page
    )
    return selected, total, counts_by_filter(candidates=found)


def page_selection(
    db: Session,
    context: WorkspaceContext,
    criteria: ListCriteria,
    *,
    day: date,
    number: int,
    per_page: int,
    dormitories: list[dict[str, Any]],
    source_columns: list[dict[str, Any]],
) -> tuple[list[str], int]:
    """Корни запрошенной страницы и общее число людей списка (#251)."""
    selected, total, _totals = page_view(
        db,
        context,
        criteria,
        day=day,
        number=number,
        per_page=per_page,
        dormitories=dormitories,
        source_columns=source_columns,
    )
    return selected, total


def workspace(
    db: Session,
    user: User,
    dormitory_ids: list[int],
    *,
    organization_id: int | None = None,
    include_employees: bool = True,
    include_previews: bool = False,
    preview_dormitory: int | None = None,
    days: int = 5,
    period: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Рабочая поверхность персонала в пределах области — общежитий организации.

    `include_employees=False` (`?employees=none`) отдаёт ту же рамку без карточек:
    ответ больше не растёт вместе с числом сотрудников, а страницу людей приносит
    `GET /api/personnel/employees`. Превью блоков (`include_previews`) и сводка
    (`counts`) считаются здесь же — их источники те же карточки, поэтому второй
    сборки не нужно. `days` задаёт срок вахты для счётчика «Завершают вахту».

    В ответе только типы JSON: даты идут строками `YYYY-MM-DD`, чтобы не гонять
    тело через `jsonable_encoder` (см. `app.api.personnel.json_response`).

    Этапы размечены для события `slow_sql_request` (#237): по ним видно, сколько
    времени уходит на загрузку строк-источников, журнал, сборку карточек, планы и
    заезды. Разметка ничего не меняет в вычислениях — только измеряет.

    С #251 превью блоков и сводка считаются отбором в SQL, а не по полному
    массиву карточек: при `?employees=none` карточки не собираются вообще, а
    счётчик блока равен `total` списка с теми же условиями.
    """
    # Полный `root_map` и `group_identities` — отдельный этап (#309): по нему
    # видно, сколько стоит контекст поверхности до карточек и блоков.
    with stage("context"):
        context = workspace_context(db, dormitory_ids, organization_id)
    cards = employee_cards(db, context) if include_employees else []

    def person(id: str) -> str:
        return context.roots[id]

    preferences = db.get(PersonnelPreferences, user.id)
    with stage("plans"):
        plans = [
            {
                "id": p.id,
                "employee_id": person(p.employee_id),
                "kind": p.kind,
                "date": p.date.isoformat(),
                "end": p.end.isoformat() if p.end else None,
                "dormitory_id": p.dormitory_id,
                "confirmed": p.confirmed,
                "comment": p.comment,
            }
            for p in db.scalars(
                select(EmployeePlan)
                .where(EmployeePlan.dormitory_id.in_(dormitory_ids))
                .order_by(EmployeePlan.date, EmployeePlan.id)
            )
        ]
    with stage("arrivals"):
        arrivals = active_arrivals(db, dormitory_ids)
    columns = source_columns_response(db, context)
    dormitories = dormitory_list(context)
    settings = (
        {"revision": preferences.revision, **preferences.settings}
        if preferences
        else {"revision": 0, "blocks": None, "lists": []}
    )
    day = today()
    response: dict[str, Any] = {
        "today": day.isoformat(),
        "dormitories": dormitories,
        "employees": cards if include_employees else [],
        "source_columns": columns,
        "arrival_plans": arrivals,
        "plans": plans,
        "preferences": settings,
    }
    if include_previews:
        # Отбор у блоков и сводки общий: область, срок вахты, поиск и условия
        # столбцов у них совпадают, отличается только фильтр срока. Без кеша
        # каждый блок заново читал строки-источники, журнал и вахты (#251).
        selection = SelectionCache(
            db=db,
            roots=context.roots,
            identities=context.identities,
            tabs=context.tabs,
            dormitory_ids=context.dormitory_ids,
            day=day,
            dormitories=dormitories,
            source_columns=columns,
            load_sources=sources_loader(db, context),
            organization_roots=context.organization_roots,
            foreign_roots=context.foreign_roots,
        )
        with stage("block_previews"):
            response["block_previews"] = block_previews(
                db,
                selection=selection,
                employees=context.employees,
                lists=settings.get("lists") or [],
                blocks=settings.get("blocks"),
                day=day,
                dormitory=preview_dormitory,
                dormitories=dormitories,
                arrivals=arrivals,
                cards_for=lambda ids: cards_by_ids(db, context, ids),
                default_blocks=DEFAULT_BLOCKS,
            )
        # Сводка поверхности: раньше эти три числа считались в браузере по всему
        # массиву карточек, а при `employees=none` массива нет. С #251 числа
        # считает отбор в SQL: у всех трёх фильтров он общий, меняется только срок.
        with stage("counts"):
            criteria = ListCriteria(dormitory=preview_dormitory, days=days, period=period)
            found = selection.get(criteria)
            counts = counts_by_filter(candidates=found)
            response["counts"] = counts
            response["workspace_summary"] = workspace_summary(
                db,
                day=day,
                period=period,
                history_since={
                    item.id: item.resident_history_since
                    for item in context.dormitories
                    if criteria.allowed(item.id)
                },
                roots=context.roots,
                foreign=context.foreign_roots,
                current=found.roots("current"),
                arrivals=arrivals,
            )
            active_ids = tuple(item.id for item in context.dormitories if not item.is_archived)
            if len(active_ids) != len(context.dormitories):
                # Список «Сотрудники» учитывает только действующие общежития.
                if preview_dormitory in active_ids:
                    response["directory_counts"] = counts
                elif preview_dormitory is None and active_ids:
                    response["directory_counts"] = counts_by_filter(
                        candidates=selection.get(replace(criteria, scope=active_ids))
                    )
                else:
                    response["directory_counts"] = dict.fromkeys(counts, 0)
    return response


def employee_detail(
    db: Session, employee_id: str, dormitory_ids: Sequence[int] | None = None
) -> dict[str, Any]:
    return employee_history(
        db, get_employee(db, employee_id).id, group_ids(db, employee_id), dormitory_ids
    )


def employee_history(
    db: Session,
    employee_id: str,
    ids: list[str],
    dormitory_ids: Sequence[int] | None = None,
) -> dict[str, Any]:
    statement = select(EmployeeEvent).where(EmployeeEvent.employee_id.in_(ids))
    if dormitory_ids is not None:
        statement = statement.where(
            or_(
                EmployeeEvent.dormitory_id.is_(None),
                EmployeeEvent.dormitory_id.in_(dormitory_ids),
            )
        )
    events = list(
        db.scalars(statement.order_by(EmployeeEvent.happened_on.desc(), EmployeeEvent.id.desc()))
    )
    notes = list(
        db.scalars(
            select(EmployeeNote)
            .where(EmployeeNote.employee_id.in_(ids))
            .order_by(EmployeeNote.created_at.desc(), EmployeeNote.id.desc())
        )
    )
    merges = list(
        db.scalars(
            select(EmployeeMerge)
            .where((EmployeeMerge.source_id.in_(ids)) | (EmployeeMerge.target_id.in_(ids)))
            .order_by(EmployeeMerge.created_at.desc())
        )
    )
    actor_ids = {item.actor_id for item in events if item.actor_id is not None}
    actor_ids.update(item.actor_id for item in merges if item.actor_id is not None)
    actor_ids.update(note.author_id for note in notes if note.author_id is not None)
    actors = select(User.id, User.full_name).where(User.id.in_(actor_ids))
    names = dict(db.execute(actors).tuples().all()) if actor_ids else {}
    return {
        "employee_id": employee_id,
        "events": [
            {
                "id": e.id,
                "kind": e.kind,
                "title": e.title,
                "date": e.happened_on,
                "created_at": e.created_at,
                "actor": names.get(e.actor_id or 0, "Система"),
                "dormitory_id": e.dormitory_id,
                "source_table": e.source_table,
                "source_id": e.source_id,
                "snapshot": e.snapshot,
            }
            for e in events
        ],
        "notes": [
            {
                "id": n.id,
                "text": n.text,
                "author": names.get(n.author_id or 0, "Удалённый пользователь"),
                "created_at": n.created_at,
            }
            for n in notes
        ],
        "merges": [
            {
                "id": m.id,
                "source_id": m.source_id,
                "target_id": m.target_id,
                "reason": m.reason,
                "actor": names.get(m.actor_id or 0, "Система"),
                "created_at": m.created_at,
                "undone_at": m.undone_at,
            }
            for m in merges
        ],
    }
