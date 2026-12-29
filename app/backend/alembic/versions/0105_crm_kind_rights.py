"""Права CRM по видам: `crm_enabled` заменяется на физлиц и юрлиц.

Старое значение переносится в оба новых флага до удаления колонки. Откат
восстанавливает `crm_enabled` как `OR` новых флагов и не теряет данные ролей.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0105_crm_kind_rights"
down_revision: str | None = "0104_crm_cards_archive"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("role_permissions") as batch_op:
        batch_op.add_column(
            sa.Column(
                "crm_individual_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "crm_legal_entity_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
    op.execute(
        sa.text(
            "UPDATE role_permissions "
            "SET crm_individual_enabled = crm_enabled, "
            "crm_legal_entity_enabled = crm_enabled"
        )
    )
    with op.batch_alter_table("role_permissions") as batch_op:
        batch_op.drop_column("crm_enabled")


def downgrade() -> None:
    with op.batch_alter_table("role_permissions") as batch_op:
        batch_op.add_column(
            sa.Column(
                "crm_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
    op.execute(
        sa.text(
            "UPDATE role_permissions "
            "SET crm_enabled = CASE "
            "WHEN crm_individual_enabled OR crm_legal_entity_enabled "
            "THEN true ELSE false END"
        )
    )
    with op.batch_alter_table("role_permissions") as batch_op:
        batch_op.drop_column("crm_individual_enabled")
        batch_op.drop_column("crm_legal_entity_enabled")
