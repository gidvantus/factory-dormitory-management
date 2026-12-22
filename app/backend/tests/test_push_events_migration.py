"""Ревизия `0101_push_event_settings`: таблица настроек и `scheduled_at`."""

from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests.migration_support import (
    assert_on_previous_head,
    assert_single_head,
    load_migration,
    with_operations,
)

BACKEND = Path(__file__).resolve().parents[1]
VERSIONS = BACKEND / "alembic/versions"
ALEMBIC_DIR = BACKEND / "alembic"

REVISION = "0101_push_event_settings"
PARENT = "0101_merge_heads"


def migration() -> ModuleType:
    return load_migration(VERSIONS / f"{REVISION}.py")


def build_schema(connection: sa.Connection) -> None:
    metadata = sa.MetaData()
    sa.Table("users", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    deliveries = sa.Table(
        "notification_deliveries",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("chat_id", sa.String(32), nullable=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("event_key", sa.String(80), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
    )
    metadata.create_all(connection)
    connection.execute(
        deliveries.insert(),
        [
            {
                "id": 1,
                "chat_id": "100500",
                "kind": "telegram_test",
                "event_key": "telegram_test:1",
                "title": "Тест",
                "body": "Текст",
                "status": "pending",
            }
        ],
    )


def test_revision_stands_on_the_single_current_head() -> None:
    assert_on_previous_head(migration(), REVISION, PARENT)
    assert_single_head(ALEMBIC_DIR)


def test_upgrade_adds_settings_table_and_scheduled_at_and_downgrade_reverts() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        build_schema(connection)
        module = with_operations(migration(), Operations(MigrationContext.configure(connection)))

        module.upgrade()

        inspector = sa.inspect(connection)
        assert "push_event_settings" in inspector.get_table_names()
        settings_columns = {
            column["name"]: column for column in inspector.get_columns("push_event_settings")
        }
        assert set(settings_columns) == {
            "id",
            "user_id",
            "event_code",
            "is_enabled",
            "notify_time",
            "created_at",
            "updated_at",
        }
        assert settings_columns["user_id"]["nullable"] is False
        assert settings_columns["event_code"]["nullable"] is False
        assert settings_columns["is_enabled"]["nullable"] is False
        assert settings_columns["notify_time"]["nullable"] is False
        assert "uq_push_event_settings_user_event" in {
            constraint["name"]
            for constraint in inspector.get_unique_constraints("push_event_settings")
        }
        assert "ix_push_event_settings_user_id" in {
            index["name"] for index in inspector.get_indexes("push_event_settings")
        }
        delivery_columns = {
            column["name"]: column for column in inspector.get_columns("notification_deliveries")
        }
        assert "scheduled_at" in delivery_columns
        assert delivery_columns["scheduled_at"]["nullable"] is True

        connection.execute(sa.text("INSERT INTO users (id) VALUES (1)"))
        connection.execute(
            sa.text(
                "INSERT INTO push_event_settings (user_id, event_code) "
                "VALUES (1, 'owner_invoice_issued_or_paid')"
            )
        )
        row = connection.execute(
            sa.text(
                "SELECT is_enabled, notify_time FROM push_event_settings "
                "WHERE user_id = 1 AND event_code = 'owner_invoice_issued_or_paid'"
            )
        ).one()
        assert bool(row[0]) is False
        assert row[1] == "09:00"
        connection.execute(
            sa.text(
                "INSERT INTO notification_deliveries "
                "(id, chat_id, kind, event_key, title, body, status, scheduled_at) "
                "VALUES (2, NULL, 'event', 'event:1', 'Тема', 'Текст', "
                "'pending', '2026-12-21 06:00:00')"
            )
        )

        module.downgrade()

        inspector = sa.inspect(connection)
        assert "push_event_settings" not in inspector.get_table_names()
        delivery_columns = {
            column["name"]: column for column in inspector.get_columns("notification_deliveries")
        }
        assert "scheduled_at" not in delivery_columns
        old_row = connection.execute(
            sa.text("SELECT chat_id, kind FROM notification_deliveries WHERE id = 1")
        ).one()
        assert tuple(old_row) == ("100500", "telegram_test")
        event_row = connection.execute(
            sa.text("SELECT title, body FROM notification_deliveries WHERE id = 2")
        ).one()
        assert tuple(event_row) == ("Тема", "Текст")
    engine.dispose()
