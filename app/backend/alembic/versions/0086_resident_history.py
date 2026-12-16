"""Поимённая история состава с даты включения."""

from datetime import datetime
from zoneinfo import ZoneInfo

import sqlalchemy as sa

from alembic import op

revision = "0086_resident_history"
down_revision = "0085_standard_add_row"
branch_labels = None
depends_on = None


def upgrade() -> None:
    start = datetime.now(ZoneInfo("Europe/Moscow")).date()
    op.add_column(
        "dormitories",
        sa.Column(
            "resident_history_since", sa.Date(), nullable=False, server_default=start.isoformat()
        ),
    )
    op.alter_column("dormitories", "resident_history_since", server_default=sa.func.current_date())
    op.add_column("residents", sa.Column("history_started_on", sa.Date(), nullable=True))
    op.create_table(
        "resident_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "dormitory_id",
            sa.Integer(),
            sa.ForeignKey("dormitories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("resident_id", sa.Integer(), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("full_name", sa.Text()),
        sa.Column("personnel_number", sa.String(40)),
        sa.Column("hostel_name", sa.String(255)),
        sa.CheckConstraint("starts_on < ends_on", name="ck_resident_history_dates"),
    )
    op.create_index(
        "ix_resident_history_dormitory_dates",
        "resident_history",
        ["dormitory_id", "ends_on", "starts_on"],
    )
    op.create_index("ix_resident_history_resident_id", "resident_history", ["resident_id"])


def downgrade() -> None:
    op.drop_table("resident_history")
    op.drop_column("residents", "history_started_on")
    op.drop_column("dormitories", "resident_history_since")
