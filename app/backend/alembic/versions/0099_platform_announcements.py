"""Платформенные баннеры-объявления оператора (#414).

Объявление показывается всем пользователям платформы, пока они не закроют
его сами или не наступит `expires_at`. Прочтение фиксируется строкой на
пользователя в `platform_announcement_read`.

Миграция аддитивна: новые таблицы, никаких существующих данных не задевает.
Откат удаляет обе таблицы вместе с индексами и ограничениями.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0099_platform_announcements"
down_revision: str | None = "0098_dashboard_role_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ANNOUNCEMENTS = "platform_announcements"
READS = "platform_announcement_read"

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        ANNOUNCEMENTS,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        # NULL — объявление опубликовано оператором платформы (сервисный
        # контур), а не пользователем кабинета.
        sa.Column("author_id", sa.Integer(), nullable=True),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_announcements")),
    )
    op.create_index(
        op.f("ix_platform_announcements_is_active"),
        ANNOUNCEMENTS,
        ["is_active"],
    )
    op.create_index(
        op.f("ix_platform_announcements_expires_at"),
        ANNOUNCEMENTS,
        ["expires_at"],
    )
    op.create_index(
        op.f("ix_platform_announcements_author_id"),
        ANNOUNCEMENTS,
        ["author_id"],
    )

    op.create_table(
        READS,
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("announcement_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_platform_announcement_read_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["announcement_id"],
            [f"{ANNOUNCEMENTS}.id"],
            name=op.f("fk_platform_announcement_read_announcement_id_platform_announcements"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "user_id", "announcement_id", name=op.f("pk_platform_announcement_read")
        ),
    )


def downgrade() -> None:
    op.drop_table(READS)
    op.drop_index(op.f("ix_platform_announcements_author_id"), table_name=ANNOUNCEMENTS)
    op.drop_index(op.f("ix_platform_announcements_expires_at"), table_name=ANNOUNCEMENTS)
    op.drop_index(op.f("ix_platform_announcements_is_active"), table_name=ANNOUNCEMENTS)
    op.drop_table(ANNOUNCEMENTS)
