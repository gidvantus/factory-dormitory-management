"""Свести головы alembic: 0097_dashboard_summary_settings, 0097_role_edit_permissions.

Ревизия создана `python _tools/alembic-heads.py --merge`: в дереве было
2 головы, а `alembic upgrade head` работает только с одной. Головы
расходятся, когда develop-s и develop-m (или две ветки задач) независимо
добавляют ревизии, а слияние не сводит их между собой.

Ревизия пустая — только сводит головы, схемы и данных не касается. Допишите
причину, если она не сводится к параллельному слиянию веток.

Идентификатор короче 32 символов: alembic_version.version_num — varchar(32), а
более длинный id роняет `alembic upgrade head` на записи версии после того, как
миграция уже выполнилась.
"""

revision = "0098_dashboard_role_permissions"
down_revision = ("0097_dashboard_summary_settings", "0097_role_edit_permissions")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
