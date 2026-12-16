"""Организация и нормализованный табельный номер карточки сотрудника (#339).

Ключ сотрудника в пределах организации — табельный номер. Для проверки нужна
его форма сравнения (`personnel_number_norm`: trim, повторные пробелы и регистр
не различаются, ведущие нули значимы) и сама организация карточки, чтобы
карточка без проживания была видна только своей организации.

Миграция аддитивная: колонки добавляются, старые строки заполняются из строк-
источников и журнала, данные ФИО, номера, телефона и таблиц не переписываются.
Частичный уникальный индекс `(organization_id, personnel_number_norm)` в эту
ревизию не входит: сначала нужен отчёт о существующих дублях и ручной разбор.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0093_employee_personnel_numbers"
down_revision: str | None = "0092_action_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_employees_organization_number"

EMPLOYEES = sa.table(
    "employees",
    sa.column("id", sa.String),
    sa.column("personnel_number", sa.String),
    sa.column("personnel_number_norm", sa.String),
    sa.column("organization_id", sa.Integer),
)
DORMITORIES = sa.table(
    "dormitories",
    sa.column("id", sa.Integer),
    sa.column("organization_id", sa.Integer),
)


def normalized_personnel_number(value: str | None) -> str:
    """Копия `app.models.personnel.normalized_personnel_number`: миграция без кода."""
    return " ".join((value or "").casefold().split())


def _backfill_organization(connection: sa.Connection) -> None:
    """Организация карточки — из общежития её строки-источника или события."""
    organizations = {
        row.id: row.organization_id
        for row in connection.execute(sa.select(DORMITORIES.c.id, DORMITORIES.c.organization_id))
        if row.organization_id is not None
    }
    if not organizations:
        return
    found: dict[str, int] = {}
    for table in (
        "residents",
        "archive_entries",
        "custom_tab_entries",
        "personnel_inflow",
        "personnel_outflow",
        "employee_events",
    ):
        rows = connection.execute(
            sa.text(
                f"SELECT employee_id, dormitory_id FROM {table} "
                "WHERE employee_id IS NOT NULL AND dormitory_id IS NOT NULL"
            )
        )
        for employee_id, dormitory_id in rows:
            if employee_id in found:
                continue
            organization_id = organizations.get(dormitory_id)
            if organization_id is not None:
                found[employee_id] = organization_id
    for employee_id, organization_id in found.items():
        connection.execute(
            EMPLOYEES.update()
            .where(EMPLOYEES.c.id == employee_id)
            .values(organization_id=organization_id)
        )


def _backfill_numbers(connection: sa.Connection) -> None:
    """Форма сравнения номера — у всех карточек, где номер уже заполнен."""
    for employee_id, number in connection.execute(
        sa.select(EMPLOYEES.c.id, EMPLOYEES.c.personnel_number)
    ):
        value = normalized_personnel_number(number)
        if value:
            connection.execute(
                EMPLOYEES.update()
                .where(EMPLOYEES.c.id == employee_id)
                .values(personnel_number_norm=value)
            )


def upgrade() -> None:
    op.add_column(
        "employees",
        sa.Column("personnel_number_norm", sa.String(length=40), nullable=False, server_default=""),
    )
    op.add_column(
        "employees",
        sa.Column("organization_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_employees_organization",
        "employees",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(INDEX_NAME, "employees", ["organization_id", "personnel_number_norm"])

    connection = op.get_bind()
    _backfill_organization(connection)
    _backfill_numbers(connection)


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="employees")
    op.drop_constraint("fk_employees_organization", "employees", type_="foreignkey")
    op.drop_column("employees", "organization_id")
    op.drop_column("employees", "personnel_number_norm")
