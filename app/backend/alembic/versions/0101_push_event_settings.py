"""Настройки push-событий сотрудников и время запланированной доставки.

Ревизия аддитивная: новая таблица `push_event_settings` (пара «сотрудник —
событие», флаг включения и время `HH:MM` по Москве) и nullable-колонка
`scheduled_at` в `notification_deliveries` (`NULL` — отправлять сразу).
Существующие Telegram-таблицы, правила и очередь не меняются.

`down_revision` указывает на `0101_merge_heads`: голова develop-m уже слила
две ветки `0100_*`, и вторая голова сломала бы `alembic upgrade head`.

Откат снимает колонку и таблицу целиком; старые строки доставок сохраняются.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0101_push_event_settings"
down_revision: str | None = "0101_merge_heads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SETTINGS_USER_UNIQUE = "uq_push_event_settings_user_event"
SETTINGS_USER_INDEX = "ix_push_event_settings_user_id"


def upgrade() -> None:
    op.create_table(
        "push_event_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_code", sa.String(length=60), nullable=False),
        sa.Column(
            "is_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "notify_time",
            sa.String(length=5),
            nullable=False,
            server_default="09:00",
        ),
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
        sa.UniqueConstraint("user_id", "event_code", name=SETTINGS_USER_UNIQUE),
    )
    op.create_index(SETTINGS_USER_INDEX, "push_event_settings", ["user_id"])

    with op.batch_alter_table("notification_deliveries") as batch_op:
        batch_op.add_column(sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("notification_deliveries") as batch_op:
        batch_op.drop_column("scheduled_at")

    op.drop_index(SETTINGS_USER_INDEX, table_name="push_event_settings")
    op.drop_table("push_event_settings")
