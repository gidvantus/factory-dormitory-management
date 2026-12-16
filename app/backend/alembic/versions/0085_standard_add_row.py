"""Хранить доступность добавления строк в стандартных таблицах."""

import sqlalchemy as sa

from alembic import op

revision = "0085_standard_add_row"
down_revision = "0084_standard_period_filters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dormitories",
        sa.Column("standard_add_row", sa.JSON(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("dormitories", "standard_add_row")
