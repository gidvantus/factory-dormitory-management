"""Миграция сохраняет прежний доступ и создаёт ровно три должности."""

import importlib.util
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_migration_seeds_enabled_rights_and_can_be_reverted() -> None:
    path = Path(__file__).parents[1] / "alembic/versions/0069_role_permissions.py"
    spec = importlib.util.spec_from_file_location("role_permissions_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite:///:memory:")
    with (
        engine.begin() as connection,
        Operations.context(MigrationContext.configure(connection)),
    ):
        migration.upgrade()
        rows = connection.execute(
            sa.text(
                "SELECT role, import_enabled, export_enabled FROM role_permissions ORDER BY role"
            )
        ).all()
        assert rows == [("admin", 1, 1), ("commandant", 1, 1), ("manager", 1, 1)]
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(sa.text("INSERT INTO role_permissions (role) VALUES ('owner')"))
        migration.downgrade()
        assert "role_permissions" not in sa.inspect(connection).get_table_names()
    engine.dispose()


def test_sidebar_migration_preserves_exchange_settings_and_downgrades() -> None:
    def read_migration(filename: str) -> Any:
        spec = importlib.util.spec_from_file_location(
            filename, Path(__file__).parents[1] / "alembic/versions" / filename
        )
        assert spec is not None and spec.loader is not None
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    original = read_migration("0069_role_permissions.py")
    sidebar = read_migration("0070_sidebar_permissions.py")
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        original.upgrade()
        connection.execute(
            sa.text("UPDATE role_permissions SET import_enabled = false WHERE role = 'manager'")
        )
        sidebar.upgrade()
        rows = connection.execute(sa.text("SELECT * FROM role_permissions")).mappings().all()
        assert len(rows) == 3 and all(all(row[field] for field in sidebar.FIELDS) for row in rows)
        assert next(row for row in rows if row["role"] == "manager")["import_enabled"] == 0
        sidebar.downgrade()
        assert {
            column["name"] for column in sa.inspect(connection).get_columns("role_permissions")
        } == {"role", "import_enabled", "export_enabled"}
    engine.dispose()


def test_action_permissions_migration_sets_commandant_defaults_and_reverts() -> None:
    def read_migration(filename: str) -> Any:
        spec = importlib.util.spec_from_file_location(
            filename, Path(__file__).parents[1] / "alembic/versions" / filename
        )
        assert spec is not None and spec.loader is not None
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    original = read_migration("0069_role_permissions.py")
    sidebar = read_migration("0070_sidebar_permissions.py")
    action = read_migration("0092_action_permissions.py")
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        original.upgrade()
        sidebar.upgrade()
        # Оператор уже настраивал коменданта: миграция обязана вернуть дефолты.
        connection.execute(
            sa.text(
                "UPDATE role_permissions SET overview_enabled = true, "
                "personnel_enabled = true WHERE role = 'commandant'"
            )
        )
        action.upgrade()
        rows = (
            connection.execute(sa.text("SELECT * FROM role_permissions ORDER BY role"))
            .mappings()
            .all()
        )
        commandant = next(row for row in rows if row["role"] == "commandant")
        assert commandant["overview_enabled"] == 0
        assert commandant["personnel_enabled"] == 0
        assert commandant["dormitories_enabled"] == 1
        assert commandant["profile_enabled"] == 1
        assert commandant["import_enabled"] == 1
        assert commandant["export_enabled"] == 1
        assert commandant["dormitory_manage_enabled"] == 0
        assert commandant["hostel_manage_enabled"] == 0
        assert commandant["table_settings_enabled"] == 0
        for role in ("manager", "admin"):
            row = next(item for item in rows if item["role"] == role)
            assert all(row[field] == 1 for field in action.FIELDS)

        action.downgrade()
        assert {
            column["name"] for column in sa.inspect(connection).get_columns("role_permissions")
        } == {
            "role",
            "import_enabled",
            "export_enabled",
            *sidebar.FIELDS,
        }
    engine.dispose()


def test_edit_permissions_migration_sets_defaults_and_reverts() -> None:
    def read_migration(filename: str) -> Any:
        spec = importlib.util.spec_from_file_location(
            filename, Path(__file__).parents[1] / "alembic/versions" / filename
        )
        assert spec is not None and spec.loader is not None
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    original = read_migration("0069_role_permissions.py")
    sidebar = read_migration("0070_sidebar_permissions.py")
    action = read_migration("0092_action_permissions.py")
    edit = read_migration("0097_role_edit_permissions.py")
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        original.upgrade()
        sidebar.upgrade()
        action.upgrade()
        # Оператор уже настраивал должности: миграция возвращает новые дефолты.
        connection.execute(
            sa.text("UPDATE role_permissions SET export_enabled = true WHERE role = 'manager'")
        )
        edit.upgrade()
        rows = (
            connection.execute(sa.text("SELECT * FROM role_permissions ORDER BY role"))
            .mappings()
            .all()
        )
        admin = next(row for row in rows if row["role"] == "admin")
        manager = next(row for row in rows if row["role"] == "manager")
        commandant = next(row for row in rows if row["role"] == "commandant")
        assert all(admin[field] == 1 for field in edit.FIELDS)
        for row in (manager, commandant):
            assert row["overview_enabled"] == 1
            assert row["personnel_enabled"] == 1
            assert row["statistics_enabled"] == 1
            assert row["personnel_card_edit_enabled"] == 1
            assert row["overview_edit_enabled"] == 0
            assert row["personnel_edit_enabled"] == 0
            assert row["statistics_edit_enabled"] == 0
            assert row["report_structure_enabled"] == 0
            assert row["export_enabled"] == 0
            assert row["documents_enabled"] == 0
            assert row["shop_enabled"] == 0
            assert row["organization_enabled"] == 0
            assert row["members_enabled"] == 0
            assert row["profile_enabled"] == 1
            assert row["hostel_manage_enabled"] == 0
            assert row["table_settings_enabled"] == 0
        assert manager["dormitory_manage_enabled"] == 1
        assert commandant["dormitory_manage_enabled"] == 0

        edit.downgrade()
        assert {
            column["name"] for column in sa.inspect(connection).get_columns("role_permissions")
        } == {
            "role",
            "import_enabled",
            "export_enabled",
            *sidebar.FIELDS,
            *action.FIELDS,
        }
    engine.dispose()


def test_crm_migration_adds_table_and_permission_and_preserves_existing_rights() -> None:
    from tests.migration_support import assert_on_previous_head

    def read_migration(filename: str) -> Any:
        spec = importlib.util.spec_from_file_location(
            filename, Path(__file__).parents[1] / "alembic/versions" / filename
        )
        assert spec is not None and spec.loader is not None
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    original = read_migration("0069_role_permissions.py")
    sidebar = read_migration("0070_sidebar_permissions.py")
    crm = read_migration("0102_crm_cards.py")
    assert_on_previous_head(crm, "0102_crm_cards", "0101_push_event_settings")

    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        metadata = sa.MetaData()
        sa.Table("users", metadata, sa.Column("id", sa.Integer(), primary_key=True))
        sa.Table("organizations", metadata, sa.Column("id", sa.Integer(), primary_key=True))
        metadata.create_all(connection)
        original.upgrade()
        sidebar.upgrade()
        connection.execute(
            sa.text("UPDATE role_permissions SET overview_enabled = false WHERE role = 'manager'")
        )

        crm.upgrade()

        inspector = sa.inspect(connection)
        assert "crm_cards" in inspector.get_table_names()
        assert {column["name"] for column in inspector.get_columns("crm_cards")} == {
            "id",
            "organization_id",
            "created_by_id",
            "kind",
            "name",
            "inn",
            "phone",
            "email",
            "created_at",
        }
        assert {index["name"] for index in inspector.get_indexes("crm_cards")} >= {
            "ix_crm_cards_organization_id",
            "ix_crm_cards_organization_created_id",
        }
        rows = connection.execute(sa.text("SELECT * FROM role_permissions")).mappings().all()
        assert len(rows) == 3 and all(row["crm_enabled"] == 1 for row in rows)
        manager = next(row for row in rows if row["role"] == "manager")
        assert manager["overview_enabled"] == 0

        connection.execute(sa.text("INSERT INTO organizations (id) VALUES (1)"))
        connection.execute(sa.text("INSERT INTO users (id) VALUES (1)"))
        connection.execute(
            sa.text(
                "INSERT INTO crm_cards (organization_id, created_by_id, kind, name) "
                "VALUES (1, 1, 'individual', 'Иван')"
            )
        )
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(
                sa.text(
                    "INSERT INTO crm_cards (organization_id, kind, name) "
                    "VALUES (1, 'unknown', 'Плохой вид')"
                )
            )

        crm.downgrade()

        inspector = sa.inspect(connection)
        assert "crm_cards" not in inspector.get_table_names()
        assert "crm_enabled" not in {
            column["name"] for column in inspector.get_columns("role_permissions")
        }
        rows = connection.execute(sa.text("SELECT * FROM role_permissions")).mappings().all()
        assert len(rows) == 3
        manager = next(row for row in rows if row["role"] == "manager")
        assert manager["overview_enabled"] == 0
    engine.dispose()
