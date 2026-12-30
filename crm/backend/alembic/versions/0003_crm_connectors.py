"""Коннекторы Avito Job и связи откликов с CRM-карточками (#471)."""

import sqlalchemy as sa
from alembic import op

revision = "0003_crm_connectors"
down_revision = "0002_crm_phone_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crm_connectors",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False, server_default="avito"),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("client_id", sa.String(255), nullable=False),
        sa.Column("client_secret_encrypted", sa.Text(), nullable=False),
        sa.Column("fetch_limit", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("sync_cursor", sa.String(255), nullable=True),
        sa.Column("sync_updated_at_from", sa.Date(), nullable=True),
        sa.Column("sync_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("provider IN ('avito')", name="ck_crm_connectors_provider"),
        sa.UniqueConstraint(
            "organization_id", "provider", "client_id", name="uq_crm_connectors_org_provider_client"
        ),
    )
    op.create_index("ix_crm_connectors_organization_id", "crm_connectors", ["organization_id"])
    op.create_table(
        "crm_connector_applications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "connector_id",
            sa.Integer(),
            sa.ForeignKey("crm_connectors.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_id", sa.String(64), nullable=False),
        sa.Column(
            "card_id",
            sa.Integer(),
            sa.ForeignKey("crm_cards.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("external_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "connector_id", "external_id", name="uq_crm_connector_applications_external"
        ),
    )
    op.create_index(
        "ix_crm_connector_applications_connector_id",
        "crm_connector_applications",
        ["connector_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_crm_connector_applications_connector_id",
        table_name="crm_connector_applications",
    )
    op.drop_table("crm_connector_applications")
    op.drop_index("ix_crm_connectors_organization_id", table_name="crm_connectors")
    op.drop_table("crm_connectors")
