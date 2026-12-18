"""Браузерные пуши: таблица подписок и связь с очередью доставки.

Ревизия аддитивная: новая таблица `push_subscriptions`, в `notification_deliveries`
колонка `chat_id` становится nullable (для пушей адрес берётся из подписки),
появляется nullable FK `push_subscription_id`. Существующие данные не пересекаются.

Откат удаляет таблицу подписок и откатывает изменения в `notification_deliveries`,
возвращая `chat_id` в `NOT NULL`. Пуш-доставки без `chat_id` в старой схеме
несовместимы, поэтому откат удаляет их; Telegram-доставки сохраняются.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0099_push_notifications"
down_revision: str | None = "0098_dashboard_role_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PUSH_SUBSCRIPTIONS_USER_INDEX = "ix_push_subscriptions_user_id"
PUSH_SUBSCRIPTIONS_USER_UNIQUE = "uq_push_subscriptions_user_id"
DELIVERIES_PUSH_SUBSCRIPTION_INDEX = "ix_notification_deliveries_push_subscription_id"
DELIVERIES_PUSH_SUBSCRIPTION_FK = "fk_notification_deliveries_push_subscription_id"


def upgrade() -> None:
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh_key", sa.Text(), nullable=False),
        sa.Column("auth_key", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.UniqueConstraint("user_id", name=PUSH_SUBSCRIPTIONS_USER_UNIQUE),
    )
    op.create_index(PUSH_SUBSCRIPTIONS_USER_INDEX, "push_subscriptions", ["user_id"])

    # chat_id становится nullable: для пушей адрес берётся из push_subscriptions.
    # batch_alter_table нужен ради SQLite: прямой ALTER COLUMN там не работает.
    with op.batch_alter_table("notification_deliveries") as batch_op:
        batch_op.alter_column(
            "chat_id",
            existing_type=sa.String(length=32),
            nullable=True,
        )
        batch_op.add_column(sa.Column("push_subscription_id", sa.Integer(), nullable=True))
        batch_op.create_index(
            DELIVERIES_PUSH_SUBSCRIPTION_INDEX,
            ["push_subscription_id"],
        )
        batch_op.create_foreign_key(
            DELIVERIES_PUSH_SUBSCRIPTION_FK,
            "push_subscriptions",
            ["push_subscription_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    # Старая схема требует chat_id NOT NULL: пуш-доставки без chat_id удаляем.
    op.execute(sa.text("DELETE FROM notification_deliveries WHERE chat_id IS NULL"))

    with op.batch_alter_table("notification_deliveries") as batch_op:
        batch_op.drop_constraint(DELIVERIES_PUSH_SUBSCRIPTION_FK, type_="foreignkey")
        batch_op.drop_index(DELIVERIES_PUSH_SUBSCRIPTION_INDEX)
        batch_op.drop_column("push_subscription_id")
        batch_op.alter_column(
            "chat_id",
            existing_type=sa.String(length=32),
            nullable=False,
        )

    op.drop_index(PUSH_SUBSCRIPTIONS_USER_INDEX, table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
