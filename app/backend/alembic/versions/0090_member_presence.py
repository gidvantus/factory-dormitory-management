"""Хранить время последнего сигнала участника организации."""

import sqlalchemy as sa

from alembic import op

revision = "0090_member_presence"
down_revision = "0089_remove_empty_row_setting"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organization_members", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("organization_members", "last_seen_at")
