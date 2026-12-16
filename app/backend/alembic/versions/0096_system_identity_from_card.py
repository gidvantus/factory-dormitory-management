"""Системные ФИО, Т·н и телефон из карточки и старых столбцов (#366).

Данные-only миграция: схема не меняется, карточки не пишутся, строки не
создаются и не удаляются, `archived` не трогается. Заполняются только пустые
системные поля строк, привязанных к карточке:

* ФИО и Т·н — карточка, затем старый столбец «ФИО» / «Т/Н», затем текущее
  значение строки;
* телефон проживающих — непустой телефон карточки, затем `residents.phone`,
  затем слияние старых телефонных столбцов;
* телефон притока/оттока — непустой телефон карточки, затем единственный
  named-«Телефон», затем слияние старых, затем телефон проживающих того же
  `employee_id` и общежития.

Пустое значение не затирает непустое. Старые столбцы сливаются в порядке
«больше заполненных значений → видимые → позиция → id»; разные значения в
нескольких старых столбцах — конфликт, поле остаётся пустым и попадает в
отчёт. Несколько точных «Телефон» в одной таблице не сливаются.

Правила — замороженная копия `app/system_identity.py`: миграция не должна
менять поведение вслед за кодом приложения. `downgrade` — no-op: откатить
заполненные значения без потери ручных правок нельзя.
"""

import re
from collections.abc import Iterable, Sequence
from typing import Any

import sqlalchemy as sa

from alembic import op

revision: str = "0096_system_identity_from_card"
down_revision: str | None = "0095_payment_employee_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("residents", "inflow", "outflow")
LEGACY_KEYS = {"full_name": "фио", "personnel_number": "тн", "phone": "телефон"}

COLUMNS = sa.table(
    "table_columns",
    sa.column("id", sa.Integer),
    sa.column("dormitory_id", sa.Integer),
    sa.column("table_key", sa.String),
    sa.column("name", sa.String),
    sa.column("kind", sa.String),
    sa.column("position", sa.Integer),
    sa.column("archived", sa.Boolean),
    sa.column("builtin_key", sa.String),
)
EMPLOYEES = sa.table(
    "employees",
    sa.column("id", sa.String),
    sa.column("full_name", sa.String),
    sa.column("personnel_number", sa.String),
    sa.column("phone", sa.String),
)
DORMITORIES = sa.table("dormitories", sa.column("id", sa.Integer))
RESIDENTS = sa.table(
    "residents",
    sa.column("id", sa.Integer),
    sa.column("dormitory_id", sa.Integer),
    sa.column("employee_id", sa.String),
    sa.column("full_name", sa.String),
    sa.column("personnel_number", sa.String),
    sa.column("phone", sa.String),
    sa.column("custom_values", sa.JSON),
)
INFLOW = sa.table(
    "personnel_inflow",
    sa.column("id", sa.Integer),
    sa.column("dormitory_id", sa.Integer),
    sa.column("employee_id", sa.String),
    sa.column("full_name", sa.String),
    sa.column("personnel_number", sa.String),
    sa.column("custom_values", sa.JSON),
)
OUTFLOW = sa.table(
    "personnel_outflow",
    sa.column("id", sa.Integer),
    sa.column("dormitory_id", sa.Integer),
    sa.column("employee_id", sa.String),
    sa.column("full_name", sa.String),
    sa.column("personnel_number", sa.String),
    sa.column("custom_values", sa.JSON),
)
ROWS = {"residents": RESIDENTS, "inflow": INFLOW, "outflow": OUTFLOW}


def name_key(value: str | None) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", (value or "").casefold().replace("ё", "е"))


def text_value(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    result = str(value).strip()
    return result or None


def legacy_columns(columns: Sequence[Any], field: str) -> list[Any]:
    key = LEGACY_KEYS[field]
    kinds = ("text", "number") if field in ("phone", "personnel_number") else ("text",)
    return [
        column
        for column in columns
        if column.builtin_key is None
        and column.kind in kinds
        and (key in name_key(column.name) if field == "phone" else name_key(column.name) == key)
    ]


def ordered_by_fill(columns: list[Any], rows: list[Any]) -> list[Any]:
    counts = {
        column.id: sum(
            1 for row in rows if text_value((row.custom_values or {}).get(str(column.id)))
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


def merged_value(row: Any, columns: Iterable[Any]) -> tuple[str | None, bool]:
    values = [
        value
        for column in columns
        if (value := text_value((row.custom_values or {}).get(str(column.id))))
    ]
    if len({value.casefold() for value in values}) > 1:
        return None, True
    return (values[0] if values else None), False


def canonical_phone(columns: Sequence[Any]) -> tuple[Any | None, bool]:
    exact = [column for column in columns if name_key(column.name) == LEGACY_KEYS["phone"]]
    if len(exact) == 1:
        return exact[0], False
    return None, len(exact) > 1


def report(message: str) -> None:
    print(f"0096_system_identity_from_card: {message}")


def fill_dormitory(
    connection: sa.Connection, employees: dict[str, Any], dormitory_id: int
) -> dict[str, int]:
    stats = {"full_name": 0, "personnel_number": 0, "phone": 0, "conflicts": 0, "skipped": 0}
    residents_phone: dict[str, dict[str, str]] = {}
    for table_key in TABLES:
        model = ROWS[table_key]
        columns = list(
            connection.execute(
                sa.select(COLUMNS).where(
                    COLUMNS.c.dormitory_id == dormitory_id,
                    COLUMNS.c.table_key == table_key,
                )
            )
        )
        rows = list(
            connection.execute(
                sa.select(model).where(
                    model.c.dormitory_id == dormitory_id,
                    model.c.employee_id.is_not(None),
                )
            )
        )
        if not rows:
            continue
        ordered = {
            field: ordered_by_fill(legacy_columns(columns, field), rows)
            for field in ("full_name", "personnel_number", "phone")
        }
        phone_column = None
        if table_key == "residents":
            legacy_phone = ordered["phone"]
        else:
            phone_column, ambiguous = canonical_phone(columns)
            legacy_phone = [
                column
                for column in ordered["phone"]
                if phone_column is None or column.id != phone_column.id
            ]
            if ambiguous:
                legacy_phone = []
            if phone_column is None:
                stats["skipped"] += len(rows)

        for row in rows:
            employee = employees.get(str(row.employee_id), {})
            changes: dict[str, Any] = {}
            full_name, _ = merged_value(row, ordered["full_name"])
            full_name = text_value(employee.get("full_name")) or full_name
            if not full_name:
                full_name = text_value(row.full_name)
            if full_name and full_name != row.full_name:
                changes["full_name"] = full_name
            number, _ = merged_value(row, ordered["personnel_number"])
            number = text_value(employee.get("personnel_number")) or number
            if not number:
                number = text_value(row.personnel_number)
            if number and number != row.personnel_number:
                changes["personnel_number"] = number

            phone = text_value(employee.get("phone"))
            if not phone and table_key == "residents":
                phone = text_value(row.phone)
            elif not phone and phone_column is not None:
                phone = text_value((row.custom_values or {}).get(str(phone_column.id)))
            legacy_phone_value, conflict = merged_value(row, legacy_phone)
            if not phone:
                phone = legacy_phone_value
            if not phone and table_key != "residents":
                values = list(residents_phone.get(str(row.employee_id), {}).values())
                phone = values[0] if len(values) == 1 else None
            if not phone:
                if conflict:
                    stats["conflicts"] += 1
            elif table_key == "residents":
                if phone != row.phone:
                    changes["phone"] = phone
            elif phone_column is not None:
                current = text_value((row.custom_values or {}).get(str(phone_column.id)))
                if phone != current:
                    changes["phone"] = phone

            if not changes:
                continue
            values: dict[str, Any] = {}
            for field in ("full_name", "personnel_number", "phone"):
                if field not in changes:
                    continue
                if field == "phone" and table_key != "residents":
                    custom = dict(row.custom_values or {})
                    custom[str(phone_column.id)] = changes["phone"]
                    values["custom_values"] = custom
                else:
                    values[field] = changes[field]
                stats[field] += 1
            connection.execute(model.update().where(model.c.id == row.id).values(**values))

        if table_key == "residents":
            for row in connection.execute(
                sa.select(RESIDENTS.c.employee_id, RESIDENTS.c.phone).where(
                    RESIDENTS.c.dormitory_id == dormitory_id,
                    RESIDENTS.c.employee_id.is_not(None),
                )
            ):
                if value := text_value(row.phone):
                    bucket = residents_phone.setdefault(str(row.employee_id), {})
                    bucket.setdefault(value.casefold(), value)
    return stats


def upgrade() -> None:
    connection = op.get_bind()
    employees = {
        row.id: {
            "full_name": row.full_name,
            "personnel_number": row.personnel_number,
            "phone": row.phone,
        }
        for row in connection.execute(
            sa.select(
                EMPLOYEES.c.id,
                EMPLOYEES.c.full_name,
                EMPLOYEES.c.personnel_number,
                EMPLOYEES.c.phone,
            )
        )
    }
    totals = {"full_name": 0, "personnel_number": 0, "phone": 0, "conflicts": 0, "skipped": 0}
    dormitories = [
        row.id for row in connection.execute(sa.select(DORMITORIES.c.id).order_by(DORMITORIES.c.id))
    ]
    for dormitory_id in dormitories:
        stats = fill_dormitory(connection, employees, dormitory_id)
        for key in totals:
            totals[key] += stats[key]
    report(
        "заполнено ФИО {full_name}, Т·н {personnel_number}, телефон {phone}; "
        "конфликтов {conflicts}, без канонического телефона {skipped}".format(**totals)
    )


def downgrade() -> None:
    # Заполнение идемпотентно и неотличимо от ручной правки: откатывать нечего.
    pass
