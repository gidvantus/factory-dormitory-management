"""Убрать настройку удаления пустых строк."""

import sqlalchemy as sa

from alembic import op

revision = "0089_remove_empty_row_setting"
down_revision = "0088_standard_delete_empty_row"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("dormitories", "standard_delete_empty_row")


def downgrade() -> None:
    op.add_column(
        "dormitories",
        sa.Column("standard_delete_empty_row", sa.JSON(), nullable=False, server_default="{}"),
    )
