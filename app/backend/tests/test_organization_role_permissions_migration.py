"""Ревизия `0107_org_role_permissions`: снимок глобальных прав во все организации."""

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.role_permission import PERMISSION_FIELDS
from tests.migration_support import (
    assert_on_previous_head,
    assert_single_head,
    load_migration,
    with_operations,
)

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
MIGRATION_PATH = ALEMBIC_DIR / "versions" / "0107_org_role_permissions.py"
REVISION = "0107_org_role_permissions"
PARENT = "0106_member_deactivation"


def migration() -> ModuleType:
    return load_migration(MIGRATION_PATH)


def build_source_tables(connection: sa.Connection) -> None:
    metadata = sa.MetaData()
    sa.Table("organizations", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    sa.Table(
        "role_permissions",
        metadata,
        sa.Column("role", sa.String(30), primary_key=True),
        *[
            sa.Column(field, sa.Boolean(), nullable=False, server_default=sa.true())
            for field in PERMISSION_FIELDS
        ],
        sa.CheckConstraint(
            "role IN ('manager', 'admin', 'commandant')",
            name="ck_role_permissions_role",
        ),
    )
    metadata.create_all(connection)


def insert_global_row(connection: sa.Connection, role: str, values: dict[str, bool]) -> None:
    columns = ", ".join(("role", *PERMISSION_FIELDS))
    placeholders = ", ".join(f":{name}" for name in ("role", *PERMISSION_FIELDS))
    connection.execute(
        sa.text(f"INSERT INTO role_permissions ({columns}) VALUES ({placeholders})"),
        {"role": role, **values},
    )


def global_rows(connection: sa.Connection) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in connection.execute(
            sa.text("SELECT * FROM role_permissions ORDER BY role")
        ).mappings()
    ]


def test_migration_sits_on_top_of_previous_head() -> None:
    assert_on_previous_head(migration(), REVISION, PARENT)


def test_revision_tree_has_exactly_one_head() -> None:
    assert_single_head(ALEMBIC_DIR)


def test_upgrade_snapshots_global_rights_and_downgrade_removes_only_new_table() -> None:
    manager = dict.fromkeys(PERMISSION_FIELDS, True)
    manager["import_enabled"] = False
    manager["crm_individual_enabled"] = False
    commandant = dict.fromkeys(PERMISSION_FIELDS, True)
    commandant["documents_enabled"] = False

    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        build_source_tables(connection)
        connection.execute(sa.text("INSERT INTO organizations (id) VALUES (1), (2)"))
        insert_global_row(connection, "manager", manager)
        insert_global_row(connection, "commandant", commandant)
        before = global_rows(connection)

        module = with_operations(migration(), Operations(MigrationContext.configure(connection)))
        module.upgrade()

        inspector = sa.inspect(connection)
        assert "organization_role_permissions" in inspector.get_table_names()
        columns = {
            column["name"] for column in inspector.get_columns("organization_role_permissions")
        }
        assert columns == {"organization_id", "role", *PERMISSION_FIELDS}
        primary_key = inspector.get_pk_constraint("organization_role_permissions")
        assert primary_key["constrained_columns"] == ["organization_id", "role"]
        checks = inspector.get_check_constraints("organization_role_permissions")
        assert any(
            "manager" in check["sqltext"]
            and "admin" in check["sqltext"]
            and "commandant" in check["sqltext"]
            for check in checks
        )
        foreign_keys = inspector.get_foreign_keys("organization_role_permissions")
        assert any(
            foreign_key["referred_table"] == "organizations"
            and str(foreign_key.get("options", {}).get("ondelete", "")).upper() == "CASCADE"
            for foreign_key in foreign_keys
        )

        table = sa.Table("organization_role_permissions", sa.MetaData(), autoload_with=connection)
        rows = (
            connection.execute(sa.select(table).order_by(table.c.organization_id, table.c.role))
            .mappings()
            .all()
        )
        assert len(rows) == 6
        by_key = {(row["organization_id"], row["role"]): row for row in rows}
        for organization_id in (1, 2):
            assert {role for (owner_id, role) in by_key if owner_id == organization_id} == {
                "manager",
                "admin",
                "commandant",
            }
            manager_row = by_key[(organization_id, "manager")]
            assert {field: bool(manager_row[field]) for field in PERMISSION_FIELDS} == manager
            admin_row = by_key[(organization_id, "admin")]
            assert all(bool(admin_row[field]) for field in PERMISSION_FIELDS)
            commandant_row = by_key[(organization_id, "commandant")]
            assert {field: bool(commandant_row[field]) for field in PERMISSION_FIELDS} == commandant

        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(
                sa.text(
                    "INSERT INTO organization_role_permissions (organization_id, role) "
                    "VALUES (1, 'owner')"
                )
            )
        assert global_rows(connection) == before

        module.downgrade()

        inspector = sa.inspect(connection)
        assert "organization_role_permissions" not in inspector.get_table_names()
        assert "organizations" in inspector.get_table_names()
        assert "role_permissions" in inspector.get_table_names()
        assert global_rows(connection) == before
    engine.dispose()
