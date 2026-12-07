"""Настройка удаления пустых строк в стандартных таблицах."""

import sqlalchemy as sa

from alembic import op

revision = "0088_standard_delete_empty_row"
down_revision = "0087_merge_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dormitories",
        sa.Column("standard_delete_empty_row", sa.JSON(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("dormitories", "standard_delete_empty_row")
