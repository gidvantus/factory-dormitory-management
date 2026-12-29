"""Права должностей привязаны к организации: новая таблица и снимок глобальных прав.

Для каждой существующей организации заводится по три строки из прежней общей
таблицы `role_permissions`; если глобальной строки роли нет — все флаги
включены. Старая таблица не меняется и не удаляется, откат убирает только
новую таблицу.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0107_org_role_permissions"
down_revision: str | None = "0106_member_deactivation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = ("manager", "admin", "commandant")
FIELDS = (
    "import_enabled",
    "export_enabled",
    "overview_enabled",
    "dormitories_enabled",
    "personnel_enabled",
    "crm_individual_enabled",
    "crm_legal_entity_enabled",
    "statistics_enabled",
    "documents_enabled",
    "shop_enabled",
    "organization_enabled",
    "members_enabled",
    "profile_enabled",
    "dormitory_manage_enabled",
    "hostel_manage_enabled",
    "table_settings_enabled",
    "overview_edit_enabled",
    "personnel_edit_enabled",
    "statistics_edit_enabled",
    "personnel_card_edit_enabled",
    "report_structure_enabled",
)


def upgrade() -> None:
    table = op.create_table(
        "organization_role_permissions",
        sa.Column(
            "organization_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(30), nullable=False),
        *[
            sa.Column(field, sa.Boolean(), nullable=False, server_default=sa.true())
            for field in FIELDS
        ],
        sa.PrimaryKeyConstraint(
            "organization_id", "role", name="pk_organization_role_permissions"
        ),
        sa.CheckConstraint(
            "role IN ('manager', 'admin', 'commandant')",
            name="ck_organization_role_permissions_role",
        ),
    )

    bind = op.get_bind()
    organization_ids = list(
        bind.execute(sa.text("SELECT id FROM organizations ORDER BY id")).scalars().all()
    )
    if not organization_ids:
        return
    global_rows = {
        str(row["role"]): row
        for row in bind.execute(sa.text("SELECT * FROM role_permissions")).mappings().all()
    }
    rows: list[dict[str, object]] = []
    for organization_id in organization_ids:
        for role in ROLES:
            source = global_rows.get(role)
            row: dict[str, object] = {"organization_id": organization_id, "role": role}
            for field in FIELDS:
                row[field] = True if source is None else bool(source[field])
            rows.append(row)
    op.bulk_insert(table, rows)


def downgrade() -> None:
    op.drop_table("organization_role_permissions")
