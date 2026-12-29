"""CRM-карточки: таблица `crm_cards` со своей базой сервиса CRM.

Ревизия создаёт таблицу сразу с полем `is_archived` (как в основном приложении
после #448), ограничением вида и индексом списка. Внешних ключей нет:
`organization_id` и `created_by_id` — идентификаторы Домового, а таблиц
организаций и пользователей в базе CRM нет. Откат удаляет таблицу.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0001_crm_cards"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORGANIZATION_INDEX = "ix_crm_cards_organization_id"
LIST_INDEX = "ix_crm_cards_organization_created_id"


def upgrade() -> None:
    op.create_table(
        "crm_cards",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("inn", sa.String(length=12), nullable=True),
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column(
            "is_archived",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "kind IN ('individual', 'legal_entity')", name="ck_crm_cards_kind"
        ),
    )
    op.create_index(ORGANIZATION_INDEX, "crm_cards", ["organization_id"])
    op.create_index(LIST_INDEX, "crm_cards", ["organization_id", "created_at", "id"])


def downgrade() -> None:
    op.drop_index(LIST_INDEX, table_name="crm_cards")
    op.drop_index(ORGANIZATION_INDEX, table_name="crm_cards")
    op.drop_table("crm_cards")
