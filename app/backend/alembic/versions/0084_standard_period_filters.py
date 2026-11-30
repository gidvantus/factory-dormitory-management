"""Хранить выбор столбца для фильтра по периоду."""

import sqlalchemy as sa
from alembic import op

revision = "0084_standard_period_filters"
down_revision = "0083_formula_display_percent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dormitories",
        sa.Column("standard_period_filters", sa.JSON(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("dormitories", "standard_period_filters")
