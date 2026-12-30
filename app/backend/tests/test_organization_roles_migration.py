"""Ревизия `0108_organization_roles`: гибкие роли и перенос прежних флагов."""

from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests.migration_support import (
    assert_on_previous_head,
    assert_single_head,
    load_migration,
    with_operations,
)

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
MIGRATION_PATH = ALEMBIC_DIR / "versions" / "0108_organization_roles.py"
REVISION = "0108_organization_roles"
PARENT = "0107_org_role_permissions"

OLD_FIELDS = (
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


def build_old_tables(connection: sa.Connection) -> None:
    metadata = sa.MetaData()
    sa.Table("organizations", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    sa.Table("users", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    sa.Table(
        "organization_members",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(30), nullable=False),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'manager', 'commandant', 'member')",
            name="ck_organization_members_role",
        ),
    )
    sa.Table(
        "organization_role_permissions",
        metadata,
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(30), nullable=False),
        *[
            sa.Column(field, sa.Boolean(), nullable=False, server_default=sa.true())
            for field in OLD_FIELDS
        ],
        sa.PrimaryKeyConstraint("organization_id", "role", name="pk_organization_role_permissions"),
    )
    metadata.create_all(connection)


def old_row(role: str, **overrides: bool) -> dict[str, object]:
    values: dict[str, object] = dict.fromkeys(OLD_FIELDS, True)
    values.update(overrides)
    return {"role": role, **values}


def test_migration_sits_on_previous_head_and_tree_has_one_head() -> None:
    module = load_migration(MIGRATION_PATH)
    assert_on_previous_head(module, REVISION, PARENT)
    assert_single_head(ALEMBIC_DIR)


def test_upgrade_preserves_effective_rights_and_downgrade_returns_flags() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        build_old_tables(connection)
        connection.execute(sa.text("INSERT INTO organizations (id) VALUES (1)"))
        connection.execute(sa.text("INSERT INTO users (id) VALUES (1), (2), (3), (4)"))
        connection.execute(
            sa.text(
                "INSERT INTO organization_members (id, organization_id, user_id, role) VALUES "
                "(1, 1, 1, 'owner'), (2, 1, 2, 'member'), (3, 1, 3, 'commandant')"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO organization_role_permissions (organization_id, role, "
                + ", ".join(OLD_FIELDS)
                + ") VALUES (:organization_id, :role, "
                + ", ".join(f":{field}" for field in OLD_FIELDS)
                + ")"
            ),
            {"organization_id": 1, **old_row("admin")},
        )
        connection.execute(
            sa.text(
                "INSERT INTO organization_role_permissions (organization_id, role, "
                + ", ".join(OLD_FIELDS)
                + ") VALUES (:organization_id, :role, "
                + ", ".join(f":{field}" for field in OLD_FIELDS)
                + ")"
            ),
            {
                "organization_id": 1,
                **old_row(
                    "manager",
                    export_enabled=False,
                    documents_enabled=False,
                    shop_enabled=False,
                    organization_enabled=False,
                    members_enabled=False,
                    hostel_manage_enabled=False,
                    table_settings_enabled=False,
                    overview_edit_enabled=False,
                    personnel_edit_enabled=False,
                    statistics_edit_enabled=False,
                    report_structure_enabled=False,
                ),
            },
        )
        connection.execute(
            sa.text(
                "INSERT INTO organization_role_permissions (organization_id, role, "
                + ", ".join(OLD_FIELDS)
                + ") VALUES (:organization_id, :role, "
                + ", ".join(f":{field}" for field in OLD_FIELDS)
                + ")"
            ),
            {
                "organization_id": 1,
                **old_row(
                    "commandant",
                    export_enabled=False,
                    documents_enabled=False,
                    shop_enabled=False,
                    organization_enabled=False,
                    members_enabled=False,
                    dormitory_manage_enabled=False,
                    hostel_manage_enabled=False,
                    table_settings_enabled=False,
                    overview_edit_enabled=False,
                    personnel_edit_enabled=False,
                    statistics_edit_enabled=False,
                    report_structure_enabled=False,
                ),
            },
        )

        module = with_operations(
            load_migration(MIGRATION_PATH), Operations(MigrationContext.configure(connection))
        )
        module.upgrade()

        inspector = sa.inspect(connection)
        assert "organization_roles" in inspector.get_table_names()
        columns = {
            column["name"] for column in inspector.get_columns("organization_role_permissions")
        }
        assert columns == {"role_id", "permission_key", "level"}
        roles = {
            row["code"]: row
            for row in connection.execute(
                sa.text(
                    "SELECT id, organization_id, name, code, is_owner, "
                    "only_own_dormitories FROM organization_roles"
                )
            ).mappings()
        }
        assert set(roles) == {"owner", "admin", "manager", "commandant"}
        assert roles["owner"]["is_owner"] == 1
        assert roles["commandant"]["only_own_dormitories"] == 1
        assert roles["manager"]["only_own_dormitories"] == 0

        def levels(code: str) -> dict[str, str]:
            rows = connection.execute(
                sa.text(
                    "SELECT permission_key, level FROM organization_role_permissions "
                    "WHERE role_id = :role_id"
                ),
                {"role_id": roles[code]["id"]},
            ).mappings()
            return {row["permission_key"]: row["level"] for row in rows}

        assert all(level == "edit" for level in levels("owner").values())
        assert len(levels("owner")) == 17
        manager = levels("manager")
        assert manager["overview"] == "view"
        assert manager["dormitories"] == "edit"
        assert manager["hostels"] == "view"
        assert manager.get("documents", "none") == "none"
        assert manager.get("shop", "none") == "none"
        assert manager.get("members", "none") == "none"
        assert manager["import"] == "edit"
        commandant = levels("commandant")
        assert commandant["dormitories"] == "view"
        assert commandant["hostels"] == "view"
        assert commandant["profile"] == "edit"
        assert commandant.get("documents", "none") == "none"
        admin = levels("admin")
        assert admin["organization"] == "edit"
        assert admin["members"] == "edit"

        members = {
            row["id"]: row
            for row in connection.execute(
                sa.text("SELECT id, role, role_id FROM organization_members")
            ).mappings()
        }
        assert members[1]["role_id"] == roles["owner"]["id"]
        assert members[2]["role_id"] == roles["manager"]["id"]
        assert members[2]["role"] == "manager"
        assert members[3]["role_id"] == roles["commandant"]["id"]

        member_columns = {
            column["name"]: column for column in inspector.get_columns("organization_members")
        }
        assert member_columns["role"]["nullable"] is True

        custom_role_id = int(
            connection.execute(
                sa.text(
                    "INSERT INTO organization_roles "
                    "(organization_id, name, description, code, is_owner, only_own_dormitories) "
                    "VALUES (1, 'Смотритель', NULL, NULL, 0, 0)"
                )
            ).lastrowid
        )
        connection.execute(
            sa.text(
                "INSERT INTO organization_members (id, organization_id, user_id, role, role_id) "
                "VALUES (4, 1, 4, NULL, :role_id)"
            ),
            {"role_id": custom_role_id},
        )

        module.downgrade()
        inspector = sa.inspect(connection)
        assert "organization_roles" not in inspector.get_table_names()
        member_columns = {
            column["name"]: column for column in inspector.get_columns("organization_members")
        }
        assert member_columns["role"]["nullable"] is False
        downgraded_member = connection.execute(
            sa.text("SELECT role FROM organization_members WHERE id = 4")
        ).scalar_one()
        assert downgraded_member == "manager"
        old_columns = {
            column["name"] for column in inspector.get_columns("organization_role_permissions")
        }
        assert set(OLD_FIELDS) <= old_columns
        assert "permission_key" not in old_columns
        member_columns = {
            column["name"] for column in inspector.get_columns("organization_members")
        }
        assert "role_id" not in member_columns
        rows = {
            row["role"]: row
            for row in connection.execute(
                sa.text("SELECT * FROM organization_role_permissions")
            ).mappings()
        }
        assert set(rows) == {"admin", "manager", "commandant"}
        assert bool(rows["manager"]["export_enabled"]) is False
        assert bool(rows["manager"]["overview_enabled"]) is True
        assert bool(rows["manager"]["overview_edit_enabled"]) is False
        assert bool(rows["commandant"]["dormitory_manage_enabled"]) is False
        assert bool(rows["admin"]["organization_enabled"]) is True
        assert bool(rows["admin"]["members_enabled"]) is True
    engine.dispose()
