"""Ревизия `0104_crm_cards_archive`: колонка архива без потери существующих карточек."""

from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models.crm import CrmCard
from tests.migration_support import (
    assert_on_previous_head,
    assert_single_head,
    load_migration,
    with_operations,
)

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
MIGRATION_PATH = ALEMBIC_DIR / "versions" / "0104_crm_cards_archive.py"
REVISION = "0104_crm_cards_archive"
PARENT = "0103_merge_arrival_crm"


def migration() -> ModuleType:
    return load_migration(MIGRATION_PATH)


def test_migration_sits_on_top_of_the_previous_head() -> None:
    assert_on_previous_head(migration(), REVISION, PARENT)


def test_revision_tree_has_exactly_one_head() -> None:
    assert_single_head(ALEMBIC_DIR)


def test_model_declares_archive_column() -> None:
    column = CrmCard.__table__.columns["is_archived"]
    assert isinstance(column.type, sa.Boolean)
    assert column.nullable is False
    assert column.default is not None
    assert column.server_default is not None


def test_upgrade_marks_existing_cards_active_and_downgrade_keeps_data() -> None:
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    cards = sa.Table(
        "crm_cards",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("organization_id", sa.Integer, nullable=False),
        sa.Column("created_by_id", sa.Integer, nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("inn", sa.String(12), nullable=True),
        sa.Column("phone", sa.String(30), nullable=True),
        sa.Column("email", sa.String(320), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    original: dict[str, Any] = {
        "id": 7,
        "organization_id": 10,
        "created_by_id": None,
        "kind": "individual",
        "name": "Иванов Иван",
        "inn": None,
        "phone": "+7 (921) 555-18-42",
        "email": "ivanov@example.com",
        "created_at": datetime(2026, 12, 24, 12, 0),
    }
    with engine.begin() as connection:
        metadata.create_all(connection)
        connection.execute(cards.insert(), original)
        module = with_operations(migration(), Operations(MigrationContext.configure(connection)))

        module.upgrade()

        columns = {
            column["name"]: column for column in sa.inspect(connection).get_columns("crm_cards")
        }
        assert "is_archived" in columns
        assert columns["is_archived"]["nullable"] is False
        upgraded = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        row = connection.execute(sa.select(upgraded)).mappings().one()
        assert row["is_archived"] is False
        assert {key: row[key] for key in original} == original

        module.downgrade()

        columns = {
            column["name"]: column for column in sa.inspect(connection).get_columns("crm_cards")
        }
        assert "is_archived" not in columns
        restored = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        assert set(restored.c.keys()) == set(original)
        row = connection.execute(sa.select(restored)).mappings().one()
        assert {key: row[key] for key in original} == original
    engine.dispose()
