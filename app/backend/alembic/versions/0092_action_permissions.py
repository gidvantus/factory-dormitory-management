"""Отдельные флаги действий внутри общежития для должности коменданта."""

import sqlalchemy as sa

from alembic import op

revision = "0092_action_permissions"
down_revision = "0091_dormitory_curator"
branch_labels = None
depends_on = None

FIELDS = (
    "dormitory_manage_enabled",
    "hostel_manage_enabled",
    "table_settings_enabled",
)

# У коменданта остаются только разделы «Общежития» и «Личные данные», а внутри
# общежития — строки, импорт, заполнение ячеек и архив. Карточка общежития,
# хостелы и настройки таблиц закрыты.
COMMANDANT_DEFAULTS = {
    "import_enabled": True,
    "export_enabled": True,
    "overview_enabled": False,
    "dormitories_enabled": True,
    "personnel_enabled": False,
    "statistics_enabled": False,
    "documents_enabled": False,
    "shop_enabled": False,
    "organization_enabled": False,
    "members_enabled": False,
    "profile_enabled": True,
    "dormitory_manage_enabled": False,
    "hostel_manage_enabled": False,
    "table_settings_enabled": False,
}


def upgrade() -> None:
    for field in FIELDS:
        op.add_column(
            "role_permissions",
            sa.Column(field, sa.Boolean(), nullable=False, server_default=sa.true()),
        )

    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT 1 FROM role_permissions WHERE role = 'commandant'")
    ).first()
    if exists is None:
        op.execute(sa.text("INSERT INTO role_permissions (role) VALUES ('commandant')"))

    # Значения передаются параметрами, а не литералами: так UPDATE одинаково
    # работает и на PostgreSQL, и на SQLite юнит-прогона.
    bind.execute(
        sa.text(
            "UPDATE role_permissions SET "
            + ", ".join(f"{field} = :{field}" for field in COMMANDANT_DEFAULTS)
            + " WHERE role = 'commandant'"
        ),
        COMMANDANT_DEFAULTS,
    )


def downgrade() -> None:
    for field in reversed(FIELDS):
        op.drop_column("role_permissions", field)
