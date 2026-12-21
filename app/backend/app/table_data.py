"""Общая структура таблиц; идентификаторы столбцов не зависят от их названий."""

from collections.abc import Iterable
from datetime import UTC, date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, cast
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app import read_cache
from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import PersonnelBinding
from app.models.report import ReportRow
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry, TableColumn
from app.schemas.table_column import (
    ArrivalPlanReportLink,
    PlaceReportLink,
    ReportLink,
    ReportSourceLink,
    report_link_adapter,
)
from app.section_state import locked_dormitory, require_section, require_section_writable
from app.table_views import restore_table_colors, table_colors

Record = (
    Resident | PersonnelInflow | PersonnelOutflow | PaymentEntry | ArchiveEntry | CustomTabEntry
)
TABLE_MODELS: dict[str, type[Record]] = {
    "residents": Resident,
    "inflow": PersonnelInflow,
    "outflow": PersonnelOutflow,
    "advance": PaymentEntry,
    "settlement": PaymentEntry,
    "archive": ArchiveEntry,
}
INFLOW_REQUIRED_ACTIONS = frozenset(
    {"action_check_in", "action_outflow", "action_cancel_settlement"}
)
# Последовательность совпадает с существующими таблицами. Служебные кнопки также скрываемы.
DEFAULT_COLUMNS: dict[str, list[tuple[str, str, str]]] = {
    "residents": [
        ("row_number", "№", "action"),
        ("gender", "Пол", "select"),
        ("personnel_number", "Т/н", "text"),
        ("full_name", "ФИО", "text"),
        ("hostel_id", "Место проживания", "hostel"),
        ("shift_start", "Начало вахты", "date"),
        ("shift_count", "Кол-во смен", "number"),
        ("shift_end", "Конец вахты", "date"),
        ("phone", "Номер телефона", "text"),
        ("medical_book", "ЛМК", "select"),
        ("notes", "Доп. информация", "text"),
        ("action_advance", "Запись на аванс", "action"),
        ("action_settlement", "Запись на расчёт", "action"),
        ("action_transfer", "Перевод", "action"),
        ("action_outflow", "В отток", "action"),
        ("action_delete", "Удалить", "action"),
    ],
    "inflow": [
        ("settlement_date", "Дата заселения", "date"),
        ("personnel_number", "Т/н", "text"),
        ("full_name", "ФИО", "text"),
        ("citizenship", "Гражданство", "text"),
        ("notes", "Примечание", "text"),
        ("shift_count", "Кол-во смен", "number"),
        ("action_check_in", "Заселить", "action"),
        ("action_outflow", "В отток", "action"),
        ("action_cancel_settlement", "Отменить заселение", "action"),
        ("action_delete", "Удалить", "action"),
    ],
    "outflow": [
        ("departure_date", "Дата выезда", "date"),
        ("personnel_number", "Т/н", "text"),
        ("full_name", "ФИО", "text"),
        ("shift_start", "Начало вахты", "date"),
        ("reason", "Причина", "text"),
        ("notes", "Примечание", "text"),
        ("additional_info", "Доп. информация", "text"),
        ("action_evict", "Выселение", "action"),
        ("action_delete", "Удалить", "action"),
    ],
    "advance": [
        ("personnel_number", "Т/н", "text"),
        ("full_name", "ФИО", "text"),
        ("advance_amount", "Сумма аванса", "number"),
        ("action_delete", "Удалить", "action"),
    ],
    "settlement": [
        ("personnel_number", "Т/н", "text"),
        ("full_name", "ФИО", "text"),
        ("settlement_date", "Дата расчёта", "date"),
        ("action_delete", "Удалить", "action"),
    ],
    "archive": [("action_delete", "Удалить", "action")],
}

# Системные поля, которые обязаны быть в стандартных таблицах (#349). У жителей
# ФИО, табельный номер и телефон — поля модели. У притока и оттока телефона в
# модели нет, поэтому он хранится в `custom_values` и опознаётся по имени
# (`SYSTEM_NAMED`), а не по `builtin_key`: так он остаётся обычным столбцом для
# записи, импорта и экспорта.
SYSTEM_BUILTINS: dict[str, tuple[str, ...]] = {
    "residents": ("personnel_number", "full_name", "phone"),
    "inflow": ("personnel_number", "full_name"),
    "outflow": ("personnel_number", "full_name"),
}
SYSTEM_NAMED: dict[str, tuple[tuple[str, str], ...]] = {
    "inflow": (("Телефон", "text"),),
    "outflow": (("Телефон", "text"),),
}


def lock_dormitory(db: Session, dormitory_id: int) -> None:
    locked_dormitory(db, dormitory_id)


def get_custom_tab(
    db: Session,
    dormitory_id: int,
    tab_id: int,
    *,
    require_table: bool = False,
    require_active: bool = False,
) -> CustomTab:
    tab = db.scalar(
        select(CustomTab)
        .where(CustomTab.id == tab_id, CustomTab.dormitory_id == dormitory_id)
        .execution_options(populate_existing=True)
    )
    if tab is None:
        raise HTTPException(404, "Вкладка не найдена")
    if require_table and tab.kind == "archive":
        raise HTTPException(
            409, "Архив действий доступен через историю и не является ручной таблицей"
        )
    if require_active and not tab.is_active:
        raise HTTPException(
            409, "Вкладка скрыта и доступна только для просмотра. Сначала восстановите её."
        )
    if require_active and tab.parent_id:
        get_custom_tab(db, dormitory_id, tab.parent_id, require_active=True)
    if require_active and tab.parent_section:
        require_section_writable(db, dormitory_id, tab.parent_section)
    if require_table and not tab.table_created:
        raise HTTPException(409, "Сначала создайте таблицу во вкладке")
    return tab


def require_writable_table(
    db: Session, dormitory_id: int, table_key: str, *, data: bool = False
) -> None:
    if table_key.startswith("custom_"):
        tab = get_custom_tab(
            db, dormitory_id, int(table_key.removeprefix("custom_")), require_active=True
        )
        if tab.kind == "archive":
            raise HTTPException(
                409, "Архив действий заполняется автоматически и доступен только для чтения"
            )
        if data and (tab.options or {}).get("data_source") == "arrival_plan":
            raise HTTPException(409, "Данные этой вкладки изменяются в плане заездов персонала")
    else:
        require_section_writable(db, dormitory_id, table_key)


def columns_for(db: Session, dormitory_id: int, table_key: str) -> list[TableColumn]:
    return list(
        db.scalars(
            select(TableColumn)
            .where(
                TableColumn.dormitory_id == dormitory_id,
                TableColumn.table_key == table_key,
            )
            .order_by(TableColumn.position, TableColumn.id)
        )
    )


def columns_for_dormitories(
    db: Session, dormitory_ids: "Iterable[int]"
) -> dict[tuple[int, str], list[TableColumn]]:
    """Столбцы сразу всех общежитий набора — одним `SELECT` (#291).

    Порядок внутри пары тот же, что у `columns_for`: `position, id`. Общежитие
    или таблица без столбцов в результат не попадает; вызывающий кэш кладёт
    пустой список сам.
    """
    ids = list(dict.fromkeys(dormitory_ids))
    grouped: dict[tuple[int, str], list[TableColumn]] = {}
    for column in db.scalars(
        select(TableColumn)
        .where(TableColumn.dormitory_id.in_(ids))
        .order_by(TableColumn.dormitory_id, TableColumn.position, TableColumn.id)
    ):
        grouped.setdefault((column.dormitory_id, column.table_key), []).append(column)
    return grouped


def required_missing(table_key: str, columns: list[TableColumn]) -> set[str]:
    """Обязательные builtin-ключи, которых у таблицы нет (#310, #349).

    Единственное правило готовности таблицы: его использует `ensure_columns`,
    который досоздаёт недостающее, и `_needs_ensure`, который решает, нужен ли
    вызов `ensure_columns` вовсе. Скрытый столбец остаётся в списке и потому
    присутствует: восстановление не показывает его заново. Новое обязательное
    условие добавляется здесь.
    """
    present = {column.builtin_key for column in columns}
    missing = set(SYSTEM_BUILTINS.get(table_key, ()))
    if table_key == "inflow":
        missing |= INFLOW_REQUIRED_ACTIONS
    elif table_key == "residents":
        missing.add("action_settlement")
    return missing - present


def _system_name(value: str) -> str:
    return " ".join(value.split()).casefold()


def _system_named_missing(table_key: str, columns: list[TableColumn]) -> list[str]:
    """Системные столбцы без `builtin_key`, которых нет по имени (#349)."""
    present = {_system_name(column.name) for column in columns}
    return [
        name for name, _kind in SYSTEM_NAMED.get(table_key, ()) if _system_name(name) not in present
    ]


def system_named_column(column: TableColumn) -> bool:
    """Столбец из `SYSTEM_NAMED`: имя — его единственный стабильный признак."""
    return column.builtin_key is None and any(
        _system_name(name) == _system_name(column.name)
        for name, _kind in SYSTEM_NAMED.get(column.table_key, ())
    )


PHONE_NAMED = "Телефон"


def named_phone_column(
    columns: Iterable[TableColumn], *, include_archived: bool = False
) -> TableColumn | None:
    """Системный named-столбец «Телефон» в наборе столбцов таблицы (#350).

    У притока и оттока телефона нет в модели строки — он хранится в
    `custom_values` под этим столбцом. Ищем именно системный named-столбец,
    а не любой пользовательский с тем же названием. `include_archived` нужен
    синхронизации карточки: непустой телефон карточки перекрывает табличный,
    даже если столбец скрыт (#366).
    """
    return next(
        (
            column
            for column in columns
            if (include_archived or not column.archived)
            and column.kind == "text"
            and system_named_column(column)
            and _system_name(column.name) == _system_name(PHONE_NAMED)
        ),
        None,
    )


def require_system_named_unchanged(column: TableColumn, *, name: str, kind: str) -> None:
    """Системный named-столбец нельзя переименовать или сменить ему тип (#349).

    Имя для него — идентификатор: после переименования `ensure_columns` добавит
    новый пустой столбец, а данные останутся под старым id.
    """
    if not system_named_column(column):
        return
    if name != column.name:
        raise HTTPException(409, f"Системный столбец «{column.name}» нельзя переименовать")
    if kind != column.kind:
        raise HTTPException(409, f"Тип системного столбца «{column.name}» изменить нельзя")


def _default_definition(table_key: str, builtin_key: str) -> tuple[str, str]:
    for key, name, kind in DEFAULT_COLUMNS[table_key]:
        if key == builtin_key:
            return name, kind
    raise KeyError(builtin_key)


def _insert_system_builtins(
    db: Session, dormitory_id: int, table_key: str, columns: list[TableColumn], keys: set[str]
) -> None:
    ordered = [key for key in SYSTEM_BUILTINS[table_key] if key in keys]
    if not ordered:
        return
    action = next((col for col in columns if col.kind == "action"), None)
    position = action.position if action else max((col.position for col in columns), default=-1) + 1
    for col in columns:
        if col.position >= position:
            col.position += len(ordered)
    for offset, key in enumerate(ordered):
        name, kind = _default_definition(table_key, key)
        db.add(
            TableColumn(
                dormitory_id=dormitory_id,
                table_key=table_key,
                builtin_key=key,
                name=name,
                kind=kind,
                position=position + offset,
                options=[],
            )
        )


def _insert_named_system(
    db: Session, dormitory_id: int, table_key: str, columns: list[TableColumn], missing: list[str]
) -> None:
    definitions = [
        (name, kind) for name, kind in SYSTEM_NAMED.get(table_key, ()) if name in missing
    ]
    if not definitions:
        return
    identity = max(
        (col.position for col in columns if col.builtin_key in ("personnel_number", "full_name")),
        default=None,
    )
    if identity is None:
        action = next((col for col in columns if col.kind == "action"), None)
        position = (
            action.position if action else max((col.position for col in columns), default=-1) + 1
        )
    else:
        position = identity + 1
    for col in columns:
        if col.position >= position:
            col.position += len(definitions)
    for offset, (name, kind) in enumerate(definitions):
        db.add(
            TableColumn(
                dormitory_id=dormitory_id,
                table_key=table_key,
                builtin_key=None,
                name=name,
                kind=kind,
                position=position + offset,
                options=[],
            )
        )


def _restore_actions(
    db: Session, dormitory_id: int, table_key: str, columns: list[TableColumn], keys: set[str]
) -> None:
    if table_key == "inflow":
        missing = [(key, name) for key, name, _kind in DEFAULT_COLUMNS["inflow"] if key in keys]
        delete = next((col for col in columns if col.builtin_key == "action_delete"), None)
        position = delete.position if delete else max(col.position for col in columns) + 1
        for col in columns:
            if col.position >= position:
                col.position += len(missing)
        for offset, (key, name) in enumerate(missing):
            db.add(
                TableColumn(
                    dormitory_id=dormitory_id,
                    table_key="inflow",
                    builtin_key=key,
                    name=name,
                    kind="action",
                    position=position + offset,
                    archived=any(
                        not col.archived and col.name.casefold() == name.casefold()
                        for col in columns
                    ),
                    options=[],
                )
            )
    elif table_key == "residents" and "action_settlement" in keys:
        advance = next((col for col in columns if col.builtin_key == "action_advance"), None)
        position = advance.position + 1 if advance else max(col.position for col in columns) + 1
        for col in columns:
            if col.position >= position:
                col.position += 1
        db.add(
            TableColumn(
                dormitory_id=dormitory_id,
                table_key=table_key,
                builtin_key="action_settlement",
                name="Запись на расчёт",
                kind="action",
                position=position,
                options=[],
            )
        )


def _restore_columns(
    db: Session,
    dormitory_id: int,
    table_key: str,
    columns: list[TableColumn],
    missing_keys: set[str],
    missing_named: list[str],
) -> None:
    system_keys = missing_keys & set(SYSTEM_BUILTINS.get(table_key, ()))
    if system_keys:
        _insert_system_builtins(db, dormitory_id, table_key, columns, system_keys)
        db.flush()
        columns = columns_for(db, dormitory_id, table_key)
    action_keys = missing_keys - system_keys
    if action_keys:
        _restore_actions(db, dormitory_id, table_key, columns, action_keys)
        db.flush()
        columns = columns_for(db, dormitory_id, table_key)
    if missing_named:
        _insert_named_system(db, dormitory_id, table_key, columns, missing_named)
        db.flush()


def _fill_system_identity(db: Session, dormitory_id: int, table_key: str) -> None:
    """Заполнить системные ФИО/Т·н/телефон после создания столбцов (#366).

    Импорт локальный: `app.system_identity` читает те же модели, а `table_data`
    остаётся свободным от встречной зависимости на уровне модуля.
    """
    if table_key not in ("residents", "inflow", "outflow"):
        return
    from app.system_identity import backfill_table

    backfill_table(db, dormitory_id, table_key)


def _custom_columns(db: Session, dormitory_id: int, table_key: str) -> list[TableColumn]:
    tab = get_custom_tab(db, dormitory_id, int(table_key[7:]), require_table=True)
    if tab.options.get("data_source") == "arrival_plan":
        from app.arrival_columns import ensure_arrival_columns

        dorm = db.get(Dormitory, dormitory_id)
        assert dorm is not None
        ensure_arrival_columns(db, [tab], dorm)
    return columns_for(db, dormitory_id, table_key)


def ensure_columns(db: Session, dormitory_id: int, table_key: str) -> list[TableColumn]:
    lock_dormitory(db, dormitory_id)
    if table_key.startswith("custom_"):
        return _custom_columns(db, dormitory_id, table_key)
    require_section(db, dormitory_id, table_key)
    columns = columns_for(db, dormitory_id, table_key)
    if columns:
        missing_keys = required_missing(table_key, columns)
        missing_named = _system_named_missing(table_key, columns)
        if missing_keys or missing_named:
            _restore_columns(db, dormitory_id, table_key, columns, missing_keys, missing_named)
            if missing_keys & set(SYSTEM_BUILTINS.get(table_key, ())) or missing_named:
                _fill_system_identity(db, dormitory_id, table_key)
            return columns_for(db, dormitory_id, table_key)
        return columns
    for position, (key, name, kind) in enumerate(DEFAULT_COLUMNS[table_key]):
        options = {"gender": ["М", "Ж"], "medical_book": ["Есть", "Нет", "Делается"]}.get(key, [])
        db.add(
            TableColumn(
                dormitory_id=dormitory_id,
                table_key=table_key,
                builtin_key=key,
                name=name,
                kind=kind,
                position=4 if table_key == "archive" else position,
                options=[{"id": value, "label": value, "archived": False} for value in options],
            )
        )
    if table_key == "archive":
        for position, (name, kind) in enumerate(
            [
                ("ФИО", "text"),
                ("Т/н", "text"),
                ("Дата архива", "date"),
                ("Примечание", "text"),
            ],
            start=0,
        ):
            db.add(
                TableColumn(
                    dormitory_id=dormitory_id,
                    table_key=table_key,
                    name=name,
                    kind=kind,
                    position=position,
                    options=[],
                )
            )
    db.flush()
    columns = columns_for(db, dormitory_id, table_key)
    missing_named = _system_named_missing(table_key, columns)
    if missing_named:
        _insert_named_system(db, dormitory_id, table_key, columns, missing_named)
        db.flush()
    _fill_system_identity(db, dormitory_id, table_key)
    return columns_for(db, dormitory_id, table_key)


def _needs_ensure(table_key: str, columns: list[TableColumn]) -> bool:
    return (
        not columns
        or bool(required_missing(table_key, columns))
        or bool(_system_named_missing(table_key, columns))
    )


def ensure_columns_bulk(
    db: Session, dormitory_id: int, table_keys: Iterable[str]
) -> dict[str, list[TableColumn]]:
    """Гарантировать стандартные столбцы нескольких таблиц одним чтением.

    Снимок настроек вызывает `ensure_columns` для каждой стандартной таблицы.
    Обычно столбцы уже есть, и каждый вызов — лишний `SELECT` и блокировка
    общежития; здесь столбцы читаются одним запросом, а `ensure_columns` идёт
    только туда, где действительно не хватает строк (#310).
    """
    keys = list(dict.fromkeys(table_keys))
    grouped: dict[str, list[TableColumn]] = {}
    for (_, table_key), columns in columns_for_dormitories(db, [dormitory_id]).items():
        grouped[table_key] = columns
    missing = [key for key in keys if _needs_ensure(key, grouped.get(key, []))]
    for key in missing:
        ensure_columns(db, dormitory_id, key)
    if missing:
        grouped = {}
        for (_, table_key), columns in columns_for_dormitories(db, [dormitory_id]).items():
            grouped[table_key] = columns
    return {key: grouped.get(key, []) for key in keys}


def read_columns(db: Session, dormitory_id: int, table_key: str) -> list[TableColumn]:
    """Чтение готовых столбцов не ждёт блокировку, которую держит импорт."""
    if table_key.startswith("custom_"):
        return _custom_columns(db, dormitory_id, table_key)
    require_section(db, dormitory_id, table_key)
    columns = columns_for(db, dormitory_id, table_key)
    if columns and not _needs_ensure(table_key, columns):
        return columns
    return ensure_columns(db, dormitory_id, table_key)


def get_column(db: Session, dormitory_id: int, table_key: str, column_id: int) -> TableColumn:
    column = db.get(TableColumn, column_id)
    if column is None or column.dormitory_id != dormitory_id or column.table_key != table_key:
        raise HTTPException(404, "Столбец не найден")
    return column


def records_for(db: Session, dormitory_id: int, table_key: str) -> list[Record]:
    model = CustomTabEntry if table_key.startswith("custom_") else TABLE_MODELS[table_key]
    query = select(model).where(model.dormitory_id == dormitory_id)
    if table_key.startswith("custom_"):
        query = query.where(CustomTabEntry.tab_id == int(table_key.removeprefix("custom_")))
    if table_key in ("advance", "settlement"):
        query = query.where(PaymentEntry.kind == table_key)
    return list(db.scalars(query.order_by(model.id)))


def records_for_dormitories(
    db: Session, dormitory_ids: "Iterable[int]", table_key: str
) -> dict[int, list[Record]]:
    """Строки таблицы сразу всех общежитий набора — одним `SELECT` (#291).

    `records_for` обходит общежития по одному, и дашборд на 12 общежитий давал
    12 запросов на каждую таблицу. Порядок внутри общежития тот же: `id`.
    Общежитие без строк присутствует в результате пустым списком, чтобы кэш не
    возвращался к базе за отсутствующими строками.
    """
    ids = list(dict.fromkeys(dormitory_ids))
    grouped: dict[int, list[Record]] = {item: [] for item in ids}
    if not ids:
        return grouped
    model = CustomTabEntry if table_key.startswith("custom_") else TABLE_MODELS[table_key]
    query = select(model).where(model.dormitory_id.in_(ids))
    if table_key.startswith("custom_"):
        query = query.where(CustomTabEntry.tab_id == int(table_key.removeprefix("custom_")))
    if table_key in ("advance", "settlement"):
        query = query.where(PaymentEntry.kind == table_key)
    for row in cast("list[Record]", list(db.scalars(query.order_by(model.id)))):
        grouped[row.dormitory_id].append(row)
    return grouped


def column_type_change_reason(
    db: Session,
    column: TableColumn,
    *,
    lock: bool = True,
    dependencies: list[str] | None = None,
) -> str | None:
    if column.builtin_key:
        return "Тип стандартного столбца связан с работой системы"
    if column.fill:
        return "Сначала отключите связь заполнения ячеек"
    # `used_by` снимка уже посчитал зависимости этого столбца: второй расчёт по
    # тем же коллекциям не нужен (#310).
    used = dependencies if dependencies is not None else column_dependencies(db, column, lock=lock)
    if used:
        return "Столбец используется в формулах, связях или настройках"
    binding = read_cache.personnel_bindings(db, column.dormitory_id).get(column.table_key)
    if binding and column.id in binding.fields.values():
        return "Столбец связан с карточкой сотрудника"
    if column.table_key.startswith("custom_"):
        tab = db.get(CustomTab, int(column.table_key.removeprefix("custom_")))
        if tab and tab.options.get("date_column_id") == column.id:
            return "Столбец используется для фильтрации по периоду"
    if column.id in read_cache.nonempty_columns(db, column.dormitory_id, column.table_key):
        return "Тип можно изменить только у полностью пустого столбца"
    return None


def require_column_type_change(db: Session, column: TableColumn, kind: str) -> None:
    if kind == column.kind:
        return
    if kind in ("action", "hostel"):
        raise HTTPException(422, "Выберите пользовательский тип данных")
    if reason := column_type_change_reason(db, column):
        raise HTTPException(409, reason)


def get_record(db: Session, dormitory_id: int, table_key: str, row_id: int) -> Record:
    model = CustomTabEntry if table_key.startswith("custom_") else TABLE_MODELS[table_key]
    row = cast(
        Record | None,
        db.scalar(
            select(model)
            .where(model.dormitory_id == dormitory_id, model.id == row_id)
            .with_for_update()
        ),
    )
    if (
        row is None
        or (isinstance(row, PaymentEntry) and row.kind != table_key)
        or (isinstance(row, CustomTabEntry) and table_key != f"custom_{row.tab_id}")
    ):
        raise HTTPException(404, "Запись не найдена")
    return row


def normalize_value(column: TableColumn, value: Any, *, allow_archived: bool = False) -> Any:
    if value is None or value == "":
        return None
    if column.kind == "checkbox":
        if not isinstance(value, bool):
            raise HTTPException(422, "Для чекбокса укажите да или нет")
        return value
    if column.kind == "number":
        try:
            if len(str(value)) > 100:
                raise InvalidOperation
            number = Decimal(str(value).replace(",", "."))
            if (
                not number.is_finite()
                or abs(number) > Decimal("1e15")
                or (number != 0 and cast(int, number.as_tuple().exponent) < -12)
            ):
                raise InvalidOperation
            return format(number.normalize(), "f")
        except InvalidOperation as exc:
            raise HTTPException(
                422, "Укажите число до 10¹⁵ по модулю и до 12 знаков после запятой"
            ) from exc
    if not isinstance(value, str) or len(value) > 5000 or "\x00" in value:
        raise HTTPException(422, "Укажите текст не длиннее 5000 символов")
    value = value.strip()
    if not value:
        return None
    if column.kind == "date":
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(422, "Укажите дату в формате ГГГГ-ММ-ДД") from exc
    elif column.kind == "select":
        if not any(
            option["id"] == value and (allow_archived or not option["archived"])
            for option in column.options
        ):
            raise HTTPException(422, "Выберите существующий вариант списка")
    elif column.kind != "text":
        raise HTTPException(422, "Этот столбец недоступен для связи")
    return value


def record_value(row: Record, column: TableColumn, fill_resolver: Any = None) -> Any:
    if column.fill and isinstance(row, CustomTabEntry):
        from app.cell_fill import FillResolver

        db = object_session(row)
        if db is None:
            raise HTTPException(409, "Не удалось прочитать источник связанной ячейки")
        return (fill_resolver or FillResolver(db, row.dormitory_id)).value(row, column)
    value = (
        getattr(row, column.builtin_key, None)
        if column.builtin_key
        else row.custom_values.get(str(column.id))
    )
    if column.kind == "checkbox" and value is None:
        return False
    if isinstance(value, date):
        return value.isoformat()
    if value is not None and column.kind == "number":
        return format(Decimal(str(value)).normalize(), "f")
    return value


def validate_resident_gender(
    db: Session, dormitory_id: int, value: str | None, *, previous: str | None = None
) -> None:
    if value is None or value == previous:
        return
    columns = ensure_columns(db, dormitory_id, "residents")
    column = next((item for item in columns if item.builtin_key == "gender"), None)
    if column is None or column.archived:
        raise HTTPException(422, "Для выбора пола покажите столбец «Пол»")
    normalize_value(column, value)


def validate_link(db: Session, dormitory_id: int, link: ReportSourceLink) -> ReportSourceLink:
    """Проверить связь — один раз на общежитие и правило за запрос.

    Отчёт с несколькими строками размещения проверял одну и ту же связь
    повторно; на каждую проверку приходился `db.get(Hostel)`. Кэш на запрос
    убирает повторы, `after_commit`/`after_rollback`/`before_flush` его
    сбрасывают (#320).
    """
    return read_cache.validated_link(
        db,
        dormitory_id,
        link,
        lambda: _validate_link(db, dormitory_id, link),
    )


def _validate_link(db: Session, dormitory_id: int, link: ReportSourceLink) -> ReportSourceLink:
    if isinstance(link, ArrivalPlanReportLink):
        return link
    if isinstance(link, PlaceReportLink):
        require_section(db, dormitory_id, "places")
        if link.hostel_id is not None and not any(
            hostel.id == link.hostel_id for hostel in read_cache.hostels(db, dormitory_id)
        ):
            raise HTTPException(404, "Хостел не найден")
        return link
    if link.table_key.startswith("custom_"):
        read_cache.custom_tab(db, dormitory_id, int(link.table_key.removeprefix("custom_")))
    column = read_cache.column(db, dormitory_id, link.table_key, link.column_id)
    if column.archived:
        raise HTTPException(422, "Столбец скрыт. Покажите его или измените связь")
    if column.kind not in ("text", "number", "date", "checkbox", "select"):
        raise HTTPException(422, "Этот столбец недоступен для связи")
    value = None
    if link.operator == "equals":
        value = normalize_value(column, link.value, allow_archived=True)
        if value is None:
            raise HTTPException(422, "Выберите значение для подсчёта")
    if link.date_column_id is not None:
        date_column = read_cache.column(db, dormitory_id, link.table_key, link.date_column_id)
        if date_column.archived or date_column.kind != "date":
            raise HTTPException(422, "Выберите действующий столбец с датой")
    return link.model_copy(update={"value": value})


def build_link_count_index(
    db: Session,
    dormitory_id: int,
    column: TableColumn,
    date_column: TableColumn | None,
    records: list[Record],
    hostel_id: int | None,
) -> tuple[dict[object, dict[date, int]], dict[date, int]]:
    """Один проход по записям таблицы: `значение -> день -> count` (#291).

    День берётся из `date_column`, иначе из `created_at` в московской зоне —
    ровно как в прежнем `linked_counts`. Параметр `not_empty` получает отдельную
    карту, потому что пустое значение — не ключ сравнения, а условие.

    `fill` сохраняется: если у столбца значения или даты есть связь заполнения,
    значения читаются через один `FillResolver`, как раньше на каждый вызов.
    """
    from app.cell_fill import FillResolver

    resolver = (
        FillResolver(db, dormitory_id)
        if column.fill or (date_column and date_column.fill)
        else None
    )
    index: dict[object, dict[date, int]] = {}
    present: dict[date, int] = {}
    for row in records:
        if hostel_id is not None and (not isinstance(row, Resident) or row.hostel_id != hostel_id):
            continue
        source_value = record_value(row, column, resolver)
        if source_value is None or (isinstance(source_value, str) and not source_value.strip()):
            continue
        if date_column:
            value = record_value(row, date_column, resolver)
            if not value:
                continue
            day = date.fromisoformat(value)
        else:
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            day = created.astimezone(ZoneInfo("Europe/Moscow")).date()
        bucket = index.setdefault(source_value, {})
        bucket[day] = bucket.get(day, 0) + 1
        present[day] = present.get(day, 0) + 1
    return index, present


def linked_counts(
    db: Session,
    dormitory_id: int,
    link: ReportLink,
    records: list[Record],
    start: date,
    end: date,
    *,
    hostel_id: int | None = None,
) -> dict[date, int]:
    validated = validate_link(db, dormitory_id, link)
    assert isinstance(validated, ReportLink)
    return linked_counts_validated(
        db, dormitory_id, validated, records, start, end, hostel_id=hostel_id
    )


def linked_counts_validated(
    db: Session,
    dormitory_id: int,
    link: ReportLink,
    records: list[Record],
    start: date,
    end: date,
    *,
    hostel_id: int | None = None,
) -> dict[date, int]:
    """`linked_counts` для уже проверенной связи — без повторного `validate_link`."""
    column = read_cache.column(db, dormitory_id, link.table_key, link.column_id)
    date_column = (
        read_cache.column(db, dormitory_id, link.table_key, link.date_column_id)
        if link.date_column_id is not None
        else None
    )
    index, present = read_cache.link_count_index(
        db, dormitory_id, link.table_key, column, date_column, records, hostel_id
    )
    source = present if link.operator == "not_empty" else index.get(link.value, {})
    return {day: count for day, count in source.items() if start <= day <= end}


def linked_place_values_bulk(
    db: Session,
    dormitory_id: int,
    links: dict[int, PlaceReportLink],
    start: date,
    end: date,
) -> dict[int, tuple[dict[date, Decimal], dict[date, str], set[date]]]:
    """Строки размещения отчёта — `place_days` на набор хостелов и метрики одним проходом.

    Набор хостелов — ключ кэша `place_days`, поэтому строки с одинаковым
    фильтром делят чтение и агрегацию; метрики группы собираются одним проходом
    через `aggregate_place_metrics`, а не по проходу на строку отчёта (#320).

    Ошибка чтения группы (легаси/частичные данные хостела: `ValidationError` —
    это `ValueError`) деградирует только строки этой группы: их значения пусты,
    а ошибка стоит на каждом дне периода. Соседняя группа со своим хостелом
    считается как обычно.
    """
    from app.hostel_rows import aggregate_place_metrics

    all_hostels = read_cache.hostels(db, dormitory_id)
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    groups: dict[int | None, list[int]] = {}
    for row_id, link in links.items():
        groups.setdefault(link.hostel_id, []).append(row_id)
    result: dict[int, tuple[dict[date, Decimal], dict[date, str], set[date]]] = {}
    for hostel_id, row_ids in groups.items():
        try:
            hostels = (
                all_hostels if hostel_id is None else [h for h in all_hostels if h.id == hostel_id]
            )
            metrics = {links[row_id].metric for row_id in row_ids}
            entries = read_cache.place_days(db, hostels, start, end, metrics)
            aggregated = aggregate_place_metrics(entries, metrics)
        except (HTTPException, ValueError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            error = f"Проверьте связь: {detail}"
            for row_id in row_ids:
                result[row_id] = ({}, dict.fromkeys(days, error), set())
            continue
        for row_id in row_ids:
            result[row_id] = aggregated[links[row_id].metric]
    return result


def _column_dependencies(
    db: Session, column: TableColumn, *, include_fill: bool, lock: bool
) -> list[str]:
    from app.cell_fill import fill_dependencies
    from app.personnel_builder_dependencies import builder_dependencies

    columns = sorted(
        (
            item
            for table_columns in read_cache.columns_by_table(db, column.dormitory_id).values()
            for item in table_columns
        ),
        key=lambda item: item.id,
    )
    hostel_dependencies = {
        f"Размещение персонала · {hostel.name} · {row['name']}"
        for hostel in read_cache.hostels(db, column.dormitory_id)
        for rows in hostel.layouts.values()
        for row in rows
        if not row.get("archived")
        and (rule := row.get("link"))
        and column.id
        in (
            rule.get("column_id"),
            rule.get("date_column_id"),
            (rule.get("stay_start") or {}).get("column_id"),
            (rule.get("stay_end") or {}).get("column_id"),
        )
    }

    return (
        sorted(hostel_dependencies)
        + builder_dependencies(
            db,
            column.dormitory_id,
            {f"dorm:{column.dormitory_id}:{column.table_key}"},
            field=str(column.id),
            lock=lock,
        )
        + (fill_dependencies(db, column, columns=columns) if include_fill else [])
        + [
            row.name
            for row in read_cache.report_rows_natural(db, column.dormitory_id)
            if row.link and column.id in (row.link.get("column_id"), row.link.get("date_column_id"))
        ]
    )


def column_dependencies(
    db: Session, column: TableColumn, *, include_fill: bool = True, lock: bool = True
) -> list[str]:
    """Зависимости столбца по коллекциям, прочитанным один раз на запрос.

    Хостелы, все столбцы общежития, строки отчёта и конструктор персонала
    берутся из `read_cache`; результат кэшируется по `(id, include_fill, lock)`,
    чтобы `used_by` и `type_change_reason` не считали одно и то же дважды (#310).
    """
    return read_cache.column_dependencies(
        db,
        column.id,
        include_fill=include_fill,
        lock=lock,
        compute=lambda: _column_dependencies(db, column, include_fill=include_fill, lock=lock),
    )


def snapshot_link(db: Session, row: ReportRow) -> dict[str, Any] | None:
    if not row.link:
        return None
    link = validate_link(db, row.dormitory_id, report_link_adapter.validate_python(row.link))
    if isinstance(link, PlaceReportLink):
        hostel = db.get(Hostel, link.hostel_id) if link.hostel_id is not None else None
        dorm = db.get(Dormitory, row.dormitory_id)
        assert dorm is not None
        return {
            "rule": link.model_dump(),
            "table_colors": table_colors(db, dorm, "places"),
            "hostel": {
                "name": hostel.name,
                "active_from_month": hostel.active_from_month.isoformat(),
                "active_until_month": hostel.active_until_month.isoformat()
                if hostel.active_until_month
                else None,
            }
            if hostel
            else None,
        }
    if isinstance(link, ArrivalPlanReportLink):
        return {"rule": link.model_dump()}
    snapshot = snapshot_table(db, row.dormitory_id, link.table_key, link.model_dump())
    visited = {link.table_key}
    pending = [snapshot]
    dependencies: list[dict[str, Any]] = []
    while pending:
        current_snapshot = pending.pop()
        for column in current_snapshot["columns"]:
            fill = column.get("fill")
            if not fill or fill["source"] == "personnel" or fill["source"] in visited:
                continue
            visited.add(fill["source"])
            dependency = snapshot_table(
                db,
                row.dormitory_id,
                fill["source"],
                {
                    "table_key": fill["source"],
                    "column_id": int(fill["field"]),
                    "operator": "not_empty",
                    "value": None,
                    "date_column_id": None,
                },
            )
            dependencies.append(dependency)
            pending.append(dependency)
    if dependencies:
        snapshot["fill_sources"] = dependencies
    return snapshot


def snapshot_table(
    db: Session, dormitory_id: int, table_key: str, rule: dict[str, Any]
) -> dict[str, Any]:
    # Preserve the full source schema, including removed built-ins. Otherwise a custom
    # replacement named "Причина" would collide with the default field in a new dormitory.
    columns = columns_for(db, dormitory_id, table_key)
    dorm = db.get(Dormitory, dormitory_id)
    assert dorm is not None
    colors = table_colors(db, dorm, table_key)
    colors.pop("row_colors", None)
    snapshot: dict[str, Any] = {
        "rule": rule,
        "table_colors": colors,
        "columns": [
            {
                "id": col.id,
                "builtin_key": col.builtin_key,
                "name": col.name,
                "kind": col.kind,
                "options": col.options,
                "position": col.position,
                "archived": col.archived,
                "fill": col.fill,
            }
            for col in columns
        ],
    }
    if table_key.startswith("custom_"):
        tab = get_custom_tab(
            db, dormitory_id, int(table_key.removeprefix("custom_")), require_table=True
        )
        snapshot["tab_name"] = tab.name
        parents: list[dict[str, Any]] = []
        current = tab
        while current.parent_id:
            current = get_custom_tab(db, dormitory_id, current.parent_id)
            parents.insert(0, {"id": current.id, "name": current.name})
        snapshot["parent_tabs"] = parents
        snapshot["parent_section"] = current.parent_section
        binding = db.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == dormitory_id,
                PersonnelBinding.table_key == table_key,
            )
        )
        if binding and binding.fields:
            snapshot["binding"] = dict(binding.fields)
    return snapshot


def restore_link(
    db: Session,
    dormitory_id: int,
    snapshot: dict[str, Any] | None,
    mapped: dict[int, int],
    sources: dict[str, int],
    *,
    remap_fill: bool = True,
) -> dict[str, Any] | None:
    if snapshot is None:
        return None
    rule = dict(snapshot["rule"])
    if rule["table_key"] == "arrival_plan":
        return rule
    colors = snapshot.get("table_colors", {})
    dorm = db.get(Dormitory, dormitory_id)
    assert dorm is not None
    if rule["table_key"] == "places":
        if rule.get("hostel_id") is not None:
            key = f"hostel_{rule['hostel_id']}"
            if key not in sources:
                source = snapshot["hostel"]
                hostel = Hostel(
                    dormitory_id=dormitory_id,
                    name=source["name"],
                    active_from_month=date.fromisoformat(source["active_from_month"]),
                    active_until_month=date.fromisoformat(source["active_until_month"])
                    if source["active_until_month"]
                    else None,
                )
                db.add(hostel)
                db.flush()
                sources[key] = hostel.id
            rule["hostel_id"] = sources[key]
        restore_table_colors(db, dorm, "places", colors)
        return rule
    if rule["table_key"].startswith("custom_"):
        key = rule["table_key"]
        if key not in sources:
            parent_id = None
            parent_section = snapshot.get("parent_section")
            parents = snapshot.get(
                "parent_tabs", [snapshot["parent_tab"]] if snapshot.get("parent_tab") else []
            )
            for parent in parents:
                parent_key = f"custom_{parent['id']}"
                if parent_key not in sources:
                    group = CustomTab(
                        dormitory_id=dormitory_id,
                        name=parent["name"],
                        is_group=True,
                        parent_id=parent_id,
                        parent_section=parent_section if not parent_id else None,
                    )
                    db.add(group)
                    db.flush()
                    sources[parent_key] = group.id
                parent_id = sources[parent_key]
            tab = CustomTab(
                dormitory_id=dormitory_id,
                name=snapshot["tab_name"],
                table_created=True,
                parent_id=parent_id,
                parent_section=parent_section if not parent_id else None,
            )
            db.add(tab)
            db.flush()
            sources[key] = tab.id
        else:
            existing = db.get(CustomTab, sources[key])
            assert existing is not None
            existing.table_created = True
        rule["table_key"] = f"custom_{sources[key]}"
    columns = columns_for(db, dormitory_id, rule["table_key"])
    previously_mapped = set(mapped)
    for source in snapshot["columns"]:
        if source["id"] in mapped:
            continue
        target = next(
            (
                col
                for col in columns
                if source["builtin_key"] and col.builtin_key == source["builtin_key"]
            ),
            None,
        )
        if target is None:
            target = TableColumn(
                dormitory_id=dormitory_id,
                table_key=rule["table_key"],
                **{key: value for key, value in source.items() if key != "id"},
            )
            db.add(target)
            db.flush()
        else:
            target.name = source["name"]
        mapped[source["id"]] = target.id
    binding_fields = snapshot.get("binding")
    if rule["table_key"].startswith("custom_") and binding_fields:
        mapped_fields: dict[str, int] = {}
        for field, column_id in binding_fields.items():
            try:
                original_id = int(column_id)
            except (TypeError, ValueError):
                continue
            if original_id in mapped:
                mapped_fields[field] = mapped[original_id]
        if mapped_fields:
            target_key = rule["table_key"]
            binding = db.scalar(
                select(PersonnelBinding).where(
                    PersonnelBinding.dormitory_id == dormitory_id,
                    PersonnelBinding.table_key == target_key,
                )
            )
            if binding is None:
                binding = PersonnelBinding(dormitory_id=dormitory_id, table_key=target_key)
            binding.fields = {**(binding.fields or {}), **mapped_fields}
            db.add(binding)
            db.flush()
    restore_table_colors(db, dorm, rule["table_key"], colors, row_ids={}, column_ids=mapped)
    for dependency in snapshot.get("fill_sources", []):
        restore_link(db, dormitory_id, dependency, mapped, sources, remap_fill=False)
    if remap_fill:
        from app.cell_fill import remap_copied_fills

        remap_copied_fills(
            db,
            dormitory_id,
            mapped,
            {key: f"custom_{value}" for key, value in sources.items() if key.startswith("custom_")},
            copied_ids={value for key, value in mapped.items() if key not in previously_mapped},
        )
    rule["column_id"] = mapped[rule["column_id"]]
    if rule.get("date_column_id") is not None:
        rule["date_column_id"] = mapped[rule["date_column_id"]]
    return rule
