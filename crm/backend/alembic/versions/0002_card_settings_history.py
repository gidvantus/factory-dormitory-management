"""Общие поля организации, значения карточек и журнал изменений CRM."""

import sqlalchemy as sa
from alembic import op

revision = "0002_card_settings_history"
down_revision = "0001_crm_cards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "crm_cards", sa.Column("custom_values", sa.JSON(), nullable=False, server_default="{}")
    )
    op.add_column(
        "crm_cards", sa.Column("revision", sa.Integer(), nullable=False, server_default="1")
    )
    op.create_table(
        "crm_card_settings",
        sa.Column("organization_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("tile_field_ids", sa.JSON(), nullable=False),
    )
    op.create_table(
        "crm_card_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "card_id",
            sa.Integer(),
            sa.ForeignKey("crm_cards.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column("author", sa.String(255), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("field", sa.JSON(), nullable=True),
        sa.Column("before", sa.Text(), nullable=True),
        sa.Column("after", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
    )
    op.create_index("ix_crm_card_events_card_id_id", "crm_card_events", ["card_id", "id"])


def downgrade() -> None:
    op.drop_table("crm_card_events")
    op.drop_table("crm_card_settings")
    op.drop_column("crm_cards", "revision")
    op.drop_column("crm_cards", "custom_values")
