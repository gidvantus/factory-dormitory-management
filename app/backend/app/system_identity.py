"""Системные ФИО, Т·н и телефон строк общежитий (#366).

Системные столбцы читают поля модели, но исторические данные лежат в старых
пользовательских столбцах «ФИО», «Т/Н» и «Телефон». Этот модуль — общая
проекция заполнения для живого пути (`ensure_columns`): карточка сотрудника
стоит первой, затем старый столбец, затем текущее значение строки. Пустое
значение не затирает непустое, карточка сотрудника здесь только читается.

Миграция `0096_system_identity_from_card` держит замороженную копию этих
правил: миграция не должна меняться вместе с кодом приложения.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.personnel import Employee
from app.models.resident import Resident
from app.models.table_column import TableColumn

TABLES: tuple[str, ...] = ("residents", "inflow", "outflow")
MODELS: dict[str, type[Any]] = {
    "residents": Resident,
    "inflow": PersonnelInflow,
    "outflow": PersonnelOutflow,
}
# Ключ имени старого столбца: регистр, пробелы, точки и дефисы не различаются.
LEGACY_NAME_KEYS: dict[str, str] = {
    "full_name": "фио",
    "personnel_number": "тн",
    "phone": "телефон",
}
IDENTITY_FIELDS = ("full_name", "personnel_number", "phone")


def name_key(value: str | None) -> str:
    """Форма сравнения названия столбца: «Т/Н», «Т.н.» и «Т н» — одно имя."""
    return re.sub(r"[^0-9a-zа-я]+", "", (value or "").casefold().replace("ё", "е"))


def text_value(value: Any) -> str | None:
    """Непустое текстовое значение или `None`."""
    if value is None or isinstance(value, bool):
        return None
    result = str(value).strip()
    return result or None


def legacy_columns(columns: Iterable[TableColumn], field: str) -> list[TableColumn]:
    """Пользовательские столбцы, которые считаются старым источником поля."""
    key = LEGACY_NAME_KEYS[field]
    kinds = ("text", "number") if field in ("phone", "personnel_number") else ("text",)
    return [
        column
        for column in columns
        if column.builtin_key is None
        and column.kind in kinds
        and (key in name_key(column.name) if field == "phone" else name_key(column.name) == key)
    ]


def canonical_phone_column(columns: Sequence[TableColumn]) -> tuple[TableColumn | None, bool]:
    """Единственный «Телефон» притока/оттока и признак неоднозначности.

    Имя — единственный признак системного named-столбца, поэтому несколько
    столбцов с точным названием «Телефон» не дают выбрать канонический: такой
    случай показывается отчётом и не сливается.
    """
    exact = [column for column in columns if name_key(column.name) == LEGACY_NAME_KEYS["phone"]]
    if len(exact) == 1:
        return exact[0], False
    return None, len(exact) > 1


@dataclass(frozen=True)
class RowUpdate:
    """Значения, которые нужно записать в строку, и адрес телефона."""

    row_id: int
    values: dict[str, str]
    phone_column_id: int | None = None


@dataclass
class TablePlan:
    """План заполнения одной таблицы общежития; ничего не пишет в базу."""

    dormitory_id: int
    table_key: str
    rows: int = 0
    updates: list[RowUpdate] = field(default_factory=list)
    conflicts: list[int] = field(default_factory=list)
    skipped_no_phone_column: int = 0


def _ordered_by_fill(columns: Sequence[TableColumn], rows: Sequence[Any]) -> list[TableColumn]:
    """Порядок слияния: больше заполненных ячеек, затем видимые, затем позиция."""
    counts = {
        column.id: sum(
            1
            for row in rows
            if text_value((getattr(row, "custom_values", None) or {}).get(str(column.id)))
        )
        for column in columns
    }
    return sorted(
        columns,
        key=lambda column: (
            -counts[column.id],
            bool(column.archived),
            column.position,
            column.id,
        ),
    )


def merged_value(row: Any, columns: Sequence[TableColumn]) -> tuple[str | None, bool]:
    """Первое непустое значение старых столбцов и признак конфликта.

    Конфликт — разные непустые значения в нескольких старых столбцах: такое
    поле не перезаписывается и попадает в отчёт.
    """
    values = [
        value
        for column in columns
        if (value := text_value((getattr(row, "custom_values", None) or {}).get(str(column.id))))
    ]
    if len({value.casefold() for value in values}) > 1:
        return None, True
    return (values[0] if values else None), False


def _resident_phones(
    db: Session, dormitory_id: int, employee_ids: Iterable[str]
) -> dict[str, list[str]]:
    """Непустые телефоны проживающих того же общежития по `employee_id`."""
    ids = {employee_id for employee_id in employee_ids if employee_id}
    if not ids:
        return {}
    phones: dict[str, dict[str, str]] = {}
    rows = db.scalars(
        select(Resident).where(
            Resident.dormitory_id == dormitory_id,
            Resident.employee_id.in_(ids),
        )
    )
    for row in rows:
        if value := text_value(row.phone):
            phones.setdefault(str(row.employee_id), {}).setdefault(value.casefold(), value)
    return {employee_id: list(values.values()) for employee_id, values in phones.items()}


def _phone_from_residents(phones: dict[str, list[str]], employee_id: str | None) -> str | None:
    """Единственный телефон проживающих; разные номера — конфликт."""
    values = phones.get(str(employee_id), []) if employee_id else []
    return values[0] if len(values) == 1 else None


def plan_table(db: Session, dormitory_id: int, table_key: str) -> TablePlan:
    """Рассчитать заполнение строк одной таблицы по правилам #366."""
    model = MODELS[table_key]
    plan = TablePlan(dormitory_id=dormitory_id, table_key=table_key)
    columns = list(
        db.scalars(
            select(TableColumn)
            .where(
                TableColumn.dormitory_id == dormitory_id,
                TableColumn.table_key == table_key,
            )
            .order_by(TableColumn.position, TableColumn.id)
        )
    )
    rows: list[Any] = list(
        db.scalars(
            select(model).where(
                model.dormitory_id == dormitory_id,
                model.employee_id.is_not(None),
            )
        )
    )
    plan.rows = len(rows)
    if not rows:
        return plan
    employees = {
        employee.id: employee
        for employee in db.scalars(
            select(Employee).where(Employee.id.in_({str(row.employee_id) for row in rows}))
        )
    }
    ordered = {
        field: _ordered_by_fill(legacy_columns(columns, field), rows)
        for field in ("full_name", "personnel_number", "phone")
    }
    phone_column: TableColumn | None = None
    if table_key == "residents":
        legacy_phone_columns = ordered["phone"]
    else:
        phone_column, ambiguous = canonical_phone_column(columns)
        # Канонический телефон исключается из слияния: его значение уже текущее.
        legacy_phone_columns = [
            column
            for column in ordered["phone"]
            if phone_column is None or column.id != phone_column.id
        ]
        if phone_column is None:
            plan.skipped_no_phone_column = len(rows)
        if ambiguous:
            legacy_phone_columns = []
    phones = (
        _resident_phones(db, dormitory_id, (str(row.employee_id) for row in rows))
        if table_key != "residents"
        else {}
    )
    for row in rows:
        employee = employees.get(str(row.employee_id))
        values: dict[str, str] = {}
        full_name, _ = merged_value(row, ordered["full_name"])
        full_name = text_value(getattr(employee, "full_name", None)) or full_name
        if not full_name:
            full_name = text_value(getattr(row, "full_name", None))
        if full_name and full_name != getattr(row, "full_name", None):
            values["full_name"] = full_name

        number, _ = merged_value(row, ordered["personnel_number"])
        number = text_value(getattr(employee, "personnel_number", None)) or number
        if not number:
            number = text_value(getattr(row, "personnel_number", None))
        if number and number != getattr(row, "personnel_number", None):
            values["personnel_number"] = number

        phone = text_value(getattr(employee, "phone", None))
        if not phone and table_key == "residents":
            phone = text_value(getattr(row, "phone", None))
        elif not phone and phone_column is not None:
            phone = text_value(
                (getattr(row, "custom_values", None) or {}).get(str(phone_column.id))
            )
        legacy_phone, conflict = merged_value(row, legacy_phone_columns)
        if not phone:
            phone = legacy_phone
        if not phone and table_key != "residents":
            phone = _phone_from_residents(phones, str(row.employee_id))
        if not phone:
            if conflict:
                plan.conflicts.append(row.id)
        elif table_key == "residents":
            if phone != getattr(row, "phone", None):
                values["phone"] = phone
        elif phone_column is not None:
            current = text_value(
                (getattr(row, "custom_values", None) or {}).get(str(phone_column.id))
            )
            if phone != current:
                values["phone"] = phone
        if values:
            plan.updates.append(
                RowUpdate(
                    row_id=row.id,
                    values=values,
                    phone_column_id=phone_column.id if phone_column is not None else None,
                )
            )
    return plan


def apply_plan(db: Session, plan: TablePlan) -> int:
    """Записать план в строки. Пустые значения никогда не пишутся."""
    if not plan.updates:
        return 0
    model = MODELS[plan.table_key]
    rows: dict[int, Any] = {}
    found = cast(
        "Iterable[Any]",
        db.scalars(select(model).where(model.id.in_({update.row_id for update in plan.updates}))),
    )
    for row in found:
        rows[row.id] = row
    changed = 0
    for update in plan.updates:
        row = rows.get(update.row_id)
        if row is None:
            continue
        dirty = False
        for name, value in update.values.items():
            if name == "phone" and update.phone_column_id is not None:
                custom = dict(getattr(row, "custom_values", None) or {})
                custom[str(update.phone_column_id)] = value
                row.custom_values = custom
                dirty = True
            elif value and getattr(row, name, None) != value:
                setattr(row, name, value)
                dirty = True
        changed += int(dirty)
    db.flush()
    return changed


def backfill_table(
    db: Session, dormitory_id: int, table_key: str, *, dry_run: bool = False
) -> tuple[TablePlan, int]:
    """Заполнить системные поля таблицы и вернуть план с числом изменённых строк."""
    plan = plan_table(db, dormitory_id, table_key)
    if dry_run:
        return plan, len(plan.updates)
    return plan, apply_plan(db, plan)
