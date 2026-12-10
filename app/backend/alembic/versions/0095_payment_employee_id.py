"""Карточка сотрудника в строке выплаты (#348).

Выплата должна ссылаться на карточку, а не на изменяемый табельный номер.
Колонка аддитивная: старые ручные строки остаются с `NULL`, и только для них
номер служит запасным ключом. Backfill заполняет `employee_id` из связанного
проживания и из однозначного номера в пределах организации; неоднозначные и
пустые номера не трогаются. Суммы, названия и снимки строк не переписываются.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0095_payment_employee_id"
down_revision: str | None = "0094_personnel_import_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_payment_entries_employee_id"

PAYMENTS = sa.table(
    "payment_entries",
    sa.column("id", sa.Integer),
    sa.column("dormitory_id", sa.Integer),
    sa.column("source_resident_id", sa.Integer),
    sa.column("employee_id", sa.String),
    sa.column("personnel_number", sa.String),
)
RESIDENTS = sa.table(
    "residents",
    sa.column("id", sa.Integer),
    sa.column("dormitory_id", sa.Integer),
    sa.column("employee_id", sa.String),
    sa.column("personnel_number", sa.String),
)
EMPLOYEES = sa.table(
    "employees",
    sa.column("id", sa.String),
    sa.column("organization_id", sa.Integer),
    sa.column("personnel_number_norm", sa.String),
    sa.column("merged_into_id", sa.String),
)
DORMITORIES = sa.table(
    "dormitories",
    sa.column("id", sa.Integer),
    sa.column("organization_id", sa.Integer),
)


def normalized_personnel_number(value: str | None) -> str:
    """Копия `app.models.personnel.normalized_personnel_number`: миграция без кода."""
    return " ".join((value or "").casefold().split())


def _link_source_payments(connection: sa.Connection) -> None:
    rows = connection.execute(
        sa.select(
            PAYMENTS.c.id,
            RESIDENTS.c.employee_id,
        ).join(RESIDENTS, RESIDENTS.c.id == PAYMENTS.c.source_resident_id)
    )
    for payment_id, employee_id in rows:
        if employee_id:
            connection.execute(
                PAYMENTS.update().where(PAYMENTS.c.id == payment_id).values(employee_id=employee_id)
            )


def _residents_per_number(connection: sa.Connection) -> dict[tuple[int, str], int]:
    """Сколько проживающих общежития носят этот номер.

    Тот же смысл, что `legacy_number_is_unambiguous` в API: номер, который
    встречается у нескольких проживающих одного общежития, не определяет
    человека, и привязывать к нему выплату нельзя.
    """
    counts: dict[tuple[int, str], int] = {}
    rows = connection.execute(
        sa.select(RESIDENTS.c.dormitory_id, RESIDENTS.c.personnel_number).where(
            RESIDENTS.c.personnel_number.is_not(None)
        )
    )
    for dormitory_id, number in rows:
        norm = normalized_personnel_number(number)
        if norm:
            counts[(dormitory_id, norm)] = counts.get((dormitory_id, norm), 0) + 1
    return counts


def _link_manual_payments(connection: sa.Connection) -> None:
    organizations = {
        row.id: row.organization_id
        for row in connection.execute(sa.select(DORMITORIES.c.id, DORMITORIES.c.organization_id))
        if row.organization_id is not None
    }
    residents = _residents_per_number(connection)
    employees: dict[int, dict[str, list[str]]] = {}
    for row in connection.execute(
        sa.select(
            EMPLOYEES.c.id,
            EMPLOYEES.c.organization_id,
            EMPLOYEES.c.personnel_number_norm,
        ).where(
            EMPLOYEES.c.organization_id.is_not(None),
            EMPLOYEES.c.merged_into_id.is_(None),
            EMPLOYEES.c.personnel_number_norm != "",
        )
    ):
        employees.setdefault(row.organization_id, {}).setdefault(
            row.personnel_number_norm, []
        ).append(row.id)
    rows = connection.execute(
        sa.select(
            PAYMENTS.c.id,
            PAYMENTS.c.dormitory_id,
            PAYMENTS.c.personnel_number,
        ).where(
            PAYMENTS.c.employee_id.is_(None),
            PAYMENTS.c.source_resident_id.is_(None),
            PAYMENTS.c.personnel_number.is_not(None),
        )
    )
    for payment_id, dormitory_id, number in rows:
        organization_id = organizations.get(dormitory_id)
        if organization_id is None:
            continue
        norm = normalized_personnel_number(number)
        # Дубль среди проживающих этого общежития — не определяет человека.
        if residents.get((dormitory_id, norm), 0) > 1:
            continue
        matches = employees.get(organization_id, {}).get(norm, [])
        if len(matches) == 1:
            connection.execute(
                PAYMENTS.update().where(PAYMENTS.c.id == payment_id).values(employee_id=matches[0])
            )


def upgrade() -> None:
    op.add_column("payment_entries", sa.Column("employee_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        "fk_payment_entries_employee",
        "payment_entries",
        "employees",
        ["employee_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(INDEX_NAME, "payment_entries", ["employee_id"])

    connection = op.get_bind()
    _link_source_payments(connection)
    _link_manual_payments(connection)


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="payment_entries")
    op.drop_constraint("fk_payment_entries_employee", "payment_entries", type_="foreignkey")
    op.drop_column("payment_entries", "employee_id")
