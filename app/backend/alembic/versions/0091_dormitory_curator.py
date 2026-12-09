"""Курирующий комендант общежития."""

import sqlalchemy as sa

from alembic import op

revision = "0091_dormitory_curator"
down_revision = "0090_member_presence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dormitories",
        sa.Column("curator_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_dormitories_curator_id_users",
        "dormitories",
        "users",
        ["curator_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_dormitories_curator_id", "dormitories", ["curator_id"])


def downgrade() -> None:
    op.drop_index("ix_dormitories_curator_id", table_name="dormitories")
    op.drop_constraint("fk_dormitories_curator_id_users", "dormitories", type_="foreignkey")
    op.drop_column("dormitories", "curator_id")
