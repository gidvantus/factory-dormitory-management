"""Архивирование CRM-карточек: колонка `is_archived` без потери данных.

Существующие карточки получают `false` и остаются активными. Откат удаляет
только эту колонку.
"""

import sqlalchemy as sa

from alembic import op

revision = "0104_crm_cards_archive"
down_revision = "0103_merge_arrival_crm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("crm_cards") as batch:
        batch.add_column(
            sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("crm_cards") as batch:
        batch.drop_column("is_archived")
