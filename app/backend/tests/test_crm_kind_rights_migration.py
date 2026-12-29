"""Ревизия `0105_crm_kind_rights`: подмена одного права CRM двумя правами видов."""

from pathlib import Path
from types import ModuleType
from typing import Any

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.role_permission import RolePermission
from tests.migration_support import (
    assert_on_previous_head,
    assert_single_head,
    load_migration,
    with_operations,
)

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
MIGRATION_PATH = ALEMBIC_DIR / "versions" / "0105_crm_kind_rights.py"
REVISION = "0105_crm_kind_rights"
PARENT = "0104_crm_cards_archive"


def migration() -> ModuleType:
    return load_migration(MIGRATION_PATH)


def role_permissions_table() -> sa.Table:
    return sa.Table(
        "role_permissions",
        sa.MetaData(),
        sa.Column("role", sa.String(30), primary_key=True),
        sa.Column("import_enabled", sa.Boolean(), nullable=False),
        sa.Column("crm_enabled", sa.Boolean(), nullable=False),
    )


def seeded_rows() -> list[dict[str, Any]]:
    return [
        {"role": "manager", "import_enabled": True, "crm_enabled": True},
        {"role": "admin", "import_enabled": False, "crm_enabled": False},
        {"role": "commandant", "import_enabled": True, "crm_enabled": True},
    ]


def test_migration_sits_on_top_of_the_previous_head() -> None:
    assert_on_previous_head(migration(), REVISION, PARENT)


def test_revision_tree_has_exactly_one_head() -> None:
    assert_single_head(ALEMBIC_DIR)


def test_model_declares_two_kind_columns_without_the_old_flag() -> None:
    columns = RolePermission.__table__.columns
    for name in ("crm_individual_enabled", "crm_legal_entity_enabled"):
        column = columns[name]
        assert isinstance(column.type, sa.Boolean)
        assert column.nullable is False
        assert column.default is not None
        assert column.server_default is not None
    assert "crm_enabled" not in columns


def test_upgrade_copies_old_flag_into_both_kinds_and_downgrade_restores_or() -> None:
    engine = sa.create_engine("sqlite://")
    table = role_permissions_table()
    table.metadata.create_all(engine)
    with engine.begin() as connection:
        original = seeded_rows()
        connection.execute(table.insert(), original)
        module = with_operations(migration(), Operations(MigrationContext.configure(connection)))

        module.upgrade()

        inspector = sa.inspect(connection)
        columns = {column["name"] for column in inspector.get_columns("role_permissions")}
        assert {"crm_individual_enabled", "crm_legal_entity_enabled"} <= columns
        assert "crm_enabled" not in columns
        upgraded = sa.Table("role_permissions", sa.MetaData(), autoload_with=connection)
        rows = {
            row["role"]: row for row in connection.execute(sa.select(upgraded)).mappings().all()
        }
        assert set(rows) == {"manager", "admin", "commandant"}
        assert rows["manager"]["crm_individual_enabled"] is True
        assert rows["manager"]["crm_legal_entity_enabled"] is True
        assert rows["admin"]["crm_individual_enabled"] is False
        assert rows["admin"]["crm_legal_entity_enabled"] is False
        assert rows["commandant"]["crm_individual_enabled"] is True
        assert rows["commandant"]["crm_legal_entity_enabled"] is True
        assert rows["manager"]["import_enabled"] is True
        assert rows["admin"]["import_enabled"] is False

        # Откат восстанавливает OR: оба выключены / включён один вид / оба включены.
        connection.execute(
            sa.text(
                "UPDATE role_permissions "
                "SET crm_individual_enabled = false, crm_legal_entity_enabled = false "
                "WHERE role = 'manager'"
            )
        )
        connection.execute(
            sa.text(
                "UPDATE role_permissions "
                "SET crm_individual_enabled = true, crm_legal_entity_enabled = false "
                "WHERE role = 'admin'"
            )
        )

        module.downgrade()

        columns = {
            column["name"] for column in sa.inspect(connection).get_columns("role_permissions")
        }
        assert "crm_enabled" in columns
        assert "crm_individual_enabled" not in columns
        assert "crm_legal_entity_enabled" not in columns
        restored = sa.Table("role_permissions", sa.MetaData(), autoload_with=connection)
        rows = {
            row["role"]: row for row in connection.execute(sa.select(restored)).mappings().all()
        }
        assert set(rows) == {"manager", "admin", "commandant"}
        assert rows["manager"]["crm_enabled"] is False
        assert rows["admin"]["crm_enabled"] is True
        assert rows["commandant"]["crm_enabled"] is True
        assert rows["manager"]["import_enabled"] is True
        assert rows["admin"]["import_enabled"] is False
    engine.dispose()
