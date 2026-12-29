"""Деактивация сотрудника организации: колонка `deactivated_at` в членстве.

Существующие строки остаются активными (`NULL`). Откат удаляет колонку вместе
с историей деактиваций.
"""

import sqlalchemy as sa

from alembic import op

revision = "0106_member_deactivation"
down_revision = "0105_crm_kind_rights"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organization_members",
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("organization_members", "deactivated_at")
