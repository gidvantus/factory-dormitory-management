"""Браузерные пуши: таблица подписок и связь с очередью доставки.

Ревизия аддитивная: новая таблица `push_subscriptions`, в `notification_deliveries`
колонка `chat_id` становится nullable (для пушей адрес берётся из подписки),
появляется nullable FK `push_subscription_id`. Существующие данные не пересекаются.

Откат удаляет таблицу подписок и откатывает изменения в `notification_deliveries`
— данные доставок и пользователей не затрагиваются.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0099_push_notifications"
down_revision: str | None = "0098_dashboard_role_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
            index=True,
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
            onupdate=sa.func.now(),
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )

    # chat_id становится nullable: для пушей адрес берётся из push_subscriptions.
    op.alter_column(
        "notification_deliveries",
        "chat_id",
        existing_type=sa.String(length=32),
        nullable=True,
    )

    op.add_column(
        "notification_deliveries",
        sa.Column(
            "push_subscription_id",
            sa.Integer(),
            sa.ForeignKey("push_subscriptions.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("notification_deliveries", "push_subscription_id")
    op.alter_column(
        "notification_deliveries",
        "chat_id",
        existing_type=sa.String(length=32),
        nullable=False,
    )
    op.drop_table("push_subscriptions")
