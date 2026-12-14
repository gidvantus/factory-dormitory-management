"""Настройки верхней сводки обзора для каждой организации."""

import sqlalchemy as sa
from alembic import op

revision = "0097_dashboard_summary_settings"
down_revision = "0096_system_identity_from_card"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dashboard_layout",
        sa.Column("summary_settings", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )


def downgrade() -> None:
    op.drop_column("dashboard_layout", "summary_settings")
