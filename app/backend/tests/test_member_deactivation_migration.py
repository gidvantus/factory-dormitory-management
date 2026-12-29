"""Ревизия `0106_member_deactivation`: nullable-колонка `deactivated_at`."""

from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.organization import OrganizationMember
from tests.migration_support import (
    assert_on_previous_head,
    assert_single_head,
    load_migration,
    with_operations,
)

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
MIGRATION_PATH = ALEMBIC_DIR / "versions" / "0106_member_deactivation.py"
REVISION = "0106_member_deactivation"
PARENT = "0105_crm_kind_rights"


def migration() -> ModuleType:
    return load_migration(MIGRATION_PATH)


def test_migration_sits_on_top_of_the_previous_head() -> None:
    assert_on_previous_head(migration(), REVISION, PARENT)


def test_revision_tree_has_exactly_one_head() -> None:
    assert_single_head(ALEMBIC_DIR)


def test_column_is_nullable_and_downgrade_removes_it() -> None:
    column = OrganizationMember.__table__.columns["deactivated_at"]
    assert isinstance(column.type, sa.DateTime)
    assert column.type.timezone is True
    assert column.nullable is True
    assert column.default is None
    assert column.server_default is None

    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    table = sa.Table(
        "organization_members",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("role", sa.String(30), nullable=False),
    )
    table.create(engine)
    with engine.begin() as connection:
        connection.execute(table.insert(), [{"id": 1, "role": "manager"}])
        module = with_operations(migration(), Operations(MigrationContext.configure(connection)))

        module.upgrade()

        columns = {
            item["name"]: item
            for item in sa.inspect(connection).get_columns("organization_members")
        }
        assert "deactivated_at" in columns
        assert columns["deactivated_at"]["nullable"] is True

        module.downgrade()

        columns = {
            item["name"] for item in sa.inspect(connection).get_columns("organization_members")
        }
        assert "deactivated_at" not in columns
    engine.dispose()
