"""Отдельные права изменения разделов и структуры отчёта для должностей (#360).

Флаг раздела до этого означал сразу «видеть» и «писать». Здесь появляются
пять аддитивных флагов: правка Обзора, Персонала, Статистики, карточки
сотрудника и структуры «Общего отчёта». Миграция выставляет дефолты менеджера и
коменданта: разделы видны, но правка выключена; карточка сотрудника
по-прежнему правится. Экспорт закрывается у обеих должностей, а также
закрываются разделы, которых у них не было по новой ролевой модели.
Администратор сохраняет полный доступ.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0097_role_edit_permissions"
down_revision: str | None = "0096_system_identity_from_card"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FIELDS = (
    "overview_edit_enabled",
    "personnel_edit_enabled",
    "statistics_edit_enabled",
    "personnel_card_edit_enabled",
    "report_structure_enabled",
)

# Полная матрица дефолтов на момент миграции: осознанно перезаписывает прежние
# настройки менеджера и коменданта, чтобы новая ролевая модель вступила в силу.
ROLE_DEFAULTS: dict[str, dict[str, bool]] = {
    "admin": {
        "import_enabled": True,
        "export_enabled": True,
        "overview_enabled": True,
        "dormitories_enabled": True,
        "personnel_enabled": True,
        "statistics_enabled": True,
        "documents_enabled": True,
        "shop_enabled": True,
        "organization_enabled": True,
        "members_enabled": True,
        "profile_enabled": True,
        "dormitory_manage_enabled": True,
        "hostel_manage_enabled": True,
        "table_settings_enabled": True,
        "overview_edit_enabled": True,
        "personnel_edit_enabled": True,
        "statistics_edit_enabled": True,
        "personnel_card_edit_enabled": True,
        "report_structure_enabled": True,
    },
    "manager": {
        "import_enabled": True,
        "export_enabled": False,
        "overview_enabled": True,
        "dormitories_enabled": True,
        "personnel_enabled": True,
        "statistics_enabled": True,
        "documents_enabled": False,
        "shop_enabled": False,
        "organization_enabled": False,
        "members_enabled": False,
        "profile_enabled": True,
        "dormitory_manage_enabled": True,
        "hostel_manage_enabled": False,
        "table_settings_enabled": False,
        "overview_edit_enabled": False,
        "personnel_edit_enabled": False,
        "statistics_edit_enabled": False,
        "personnel_card_edit_enabled": True,
        "report_structure_enabled": False,
    },
    "commandant": {
        "import_enabled": True,
        "export_enabled": False,
        "overview_enabled": True,
        "dormitories_enabled": True,
        "personnel_enabled": True,
        "statistics_enabled": True,
        "documents_enabled": False,
        "shop_enabled": False,
        "organization_enabled": False,
        "members_enabled": False,
        "profile_enabled": True,
        "dormitory_manage_enabled": False,
        "hostel_manage_enabled": False,
        "table_settings_enabled": False,
        "overview_edit_enabled": False,
        "personnel_edit_enabled": False,
        "statistics_edit_enabled": False,
        "personnel_card_edit_enabled": True,
        "report_structure_enabled": False,
    },
}


def upgrade() -> None:
    for field in FIELDS:
        op.add_column(
            "role_permissions",
            sa.Column(field, sa.Boolean(), nullable=False, server_default=sa.true()),
        )

    bind = op.get_bind()
    for role, defaults in ROLE_DEFAULTS.items():
        exists = bind.execute(
            sa.text("SELECT 1 FROM role_permissions WHERE role = :role"),
            {"role": role},
        ).first()
        if exists is None:
            op.execute(
                sa.text("INSERT INTO role_permissions (role) VALUES (:role)"),
                {"role": role},
            )
        # Значения передаются параметрами, а не литералами: так UPDATE одинаково
        # работает и на PostgreSQL, и на SQLite юнит-прогона.
        bind.execute(
            sa.text(
                "UPDATE role_permissions SET "
                + ", ".join(f"{field} = :{field}" for field in defaults)
                + " WHERE role = :role"
            ),
            {**defaults, "role": role},
        )


def downgrade() -> None:
    """Удаляет пять колонок.

    Перезапись прежних настроек менеджера и коменданта (см. `upgrade`)
    необратима: миграция не хранит снимок значений, поэтому после отката
    разделы остаются в матрице ролевой модели, а не в том виде, что был до
    релиза. Восстановить прежние права можно только в «Правах доступа».
    """
    for field in reversed(FIELDS):
        op.drop_column("role_permissions", field)
