"""CRM-карточки и право должности на раздел «CRM».

Ревизия аддитивная: новая таблица `crm_cards` и колонка `crm_enabled` в
`role_permissions` (`server_default=true`, как у остальных разделов).
`down_revision` указывает на `0101_push_event_settings`.

Откат снимает таблицу и колонку; уже существующие права должностей не
меняются.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0102_crm_cards"
down_revision: str | None = "0101_push_event_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORGANIZATION_INDEX = "ix_crm_cards_organization_id"
LIST_INDEX = "ix_crm_cards_organization_created_id"


def upgrade() -> None:
    op.create_table(
        "crm_cards",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("inn", sa.String(length=12), nullable=True),
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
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

    with op.batch_alter_table("role_permissions") as batch_op:
        batch_op.add_column(
            sa.Column("crm_enabled", sa.Boolean(), nullable=False, server_default=sa.true())
        )


def downgrade() -> None:
    with op.batch_alter_table("role_permissions") as batch_op:
        batch_op.drop_column("crm_enabled")

    op.drop_index(LIST_INDEX, table_name="crm_cards")
    op.drop_index(ORGANIZATION_INDEX, table_name="crm_cards")
    op.drop_table("crm_cards")
