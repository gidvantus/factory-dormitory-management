"""Платформенные баннеры-объявления оператора (#414).

Объявление показывается всем пользователям платформы, пока они не закроют
его сами или не наступит `expires_at`. Прочтение фиксируется строкой на
пользователя в `platform_announcement_read`.
"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

ORGANIZATION_FOR_ALL = None  # organization_id NULL означает «всем пользователям»


class PlatformAnnouncement(Base):
    """Объявление платформы: заголовок, тело и период показа."""

    __tablename__ = "platform_announcements"
    __table_args__ = (
        Index("ix_platform_announcements_is_active", "is_active"),
        Index("ix_platform_announcements_expires_at", "expires_at"),
        Index("ix_platform_announcements_author_id", "author_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    # Автор из кабинета пользователя (роль owner/admin) — его `users.id`.
    # Объявление из кабинета оператора создаёт сервисный контур: строки в
    # `users` у него нет, поэтому `author_id` там `NULL`.
    author_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    organization_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class PlatformAnnouncementRead(Base):
    """Факт прочтения объявления пользователем: одна строка на пользователя."""

    __tablename__ = "platform_announcement_read"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    announcement_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("platform_announcements.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
