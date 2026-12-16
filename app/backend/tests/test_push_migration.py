"""Миграция браузерных пушей: таблица подписок и nullable chat_id доставок."""

from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests.migration_support import assert_on_previous_head, assert_single_head, load_migration

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
MIGRATION_PATH = ALEMBIC_DIR / "versions" / "0099_push_notifications.py"
REVISION = "0099_push_notifications"
PARENT = "0098_dashboard_role_permissions"


def migration() -> Any:
    return load_migration(MIGRATION_PATH)


def test_migration_sits_on_top_of_the_previous_head() -> None:
    assert_on_previous_head(migration(), REVISION, PARENT)


def test_revision_tree_has_exactly_one_head() -> None:
    assert_single_head(ALEMBIC_DIR)


def test_upgrade_adds_subscriptions_and_keeps_existing_deliveries() -> None:
    module = migration()
    metadata = sa.MetaData()
    sa.Table(
        "users",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
    )
    deliveries = sa.Table(
        "notification_deliveries",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("chat_id", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
    )
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        metadata.create_all(connection)
        connection.execute(
            deliveries.insert(),
            [
                {
                    "id": 1,
                    "chat_id": "100500",
                    "kind": "telegram_test",
                }
            ],
        )
        module.op = Operations(MigrationContext.configure(connection))
        module.upgrade()

        inspector = sa.inspect(connection)
        assert "push_subscriptions" in inspector.get_table_names()
        delivery_columns = {
            column["name"]: column for column in inspector.get_columns("notification_deliveries")
        }
        assert delivery_columns["chat_id"]["nullable"] is True
        assert "push_subscription_id" in delivery_columns
        assert delivery_columns["push_subscription_id"]["nullable"] is True
        assert "ix_notification_deliveries_push_subscription_id" in {
            index["name"] for index in inspector.get_indexes("notification_deliveries")
        }
        assert "ix_push_subscriptions_user_id" in {
            index["name"] for index in inspector.get_indexes("push_subscriptions")
        }
        assert "uq_push_subscriptions_user_id" in {
            constraint["name"]
            for constraint in inspector.get_unique_constraints("push_subscriptions")
        }
        row = connection.execute(
            sa.text("SELECT chat_id FROM notification_deliveries WHERE id = 1")
        ).one()
        assert row[0] == "100500"

        connection.execute(sa.text("INSERT INTO users (id) VALUES (1)"))
        connection.execute(
            sa.text(
                "INSERT INTO push_subscriptions "
                "(id, user_id, endpoint, p256dh_key, auth_key, is_active) "
                "VALUES (1, 1, 'https://push.example.test/send/1', 'p', 'a', 1)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO notification_deliveries "
                "(id, chat_id, push_subscription_id, kind) "
                "VALUES (2, NULL, 1, 'push_test')"
            )
        )
        push_row = connection.execute(
            sa.text(
                "SELECT chat_id, push_subscription_id FROM notification_deliveries WHERE id = 2"
            )
        ).one()
        assert push_row[0] is None
        assert push_row[1] == 1

        # Откат сам удаляет пуш-доставки без chat_id: старая схема требует
        # chat_id NOT NULL. Telegram-доставка при этом остаётся.
        module.downgrade()

        inspector = sa.inspect(connection)
        assert "push_subscriptions" not in inspector.get_table_names()
        delivery_columns = {
            column["name"]: column for column in inspector.get_columns("notification_deliveries")
        }
        assert "push_subscription_id" not in delivery_columns
        assert delivery_columns["chat_id"]["nullable"] is False
        row = connection.execute(
            sa.text("SELECT chat_id FROM notification_deliveries WHERE id = 1")
        ).one()
        assert row[0] == "100500"
        push_rows = connection.execute(
            sa.text("SELECT COUNT(*) FROM notification_deliveries WHERE id = 2")
        ).scalar_one()
        assert push_rows == 0
    engine.dispose()
