"""Браузерные пуши: подписка пользователя и очередь доставки.

Подписка живёт в CRM: браузер отдаёт endpoint и ключи, фронт присылает их сюда,
а сервер хранит до отписки. Публичного вебхука нет — сервер сам шлёт запрос в
пуш-сервис браузера (Web Push протокол).

`endpoint` и ключи — персональные данные: они не попадают в логи, а при отписке
строка помечается неактивной, а не удаляется. История доставок остаётся целой,
а сообщения человеку больше не уходят.
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PushSubscription(Base):
    """Подписка одного пользователя на браузерные пуши.

    У пользователя не больше одной активной подписки: `unique` по `user_id`.
    Повторная подписка не заводит вторую строку, а обновляет ключи той же:
    `endpoint`, `p256dh_key` и `auth_key` заменяются, `is_active` снова становится
    `TRUE`, а `updated_at` обновляется.
    """

    __tablename__ = "push_subscriptions"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_push_subscriptions_user_id"),
        Index("ix_push_subscriptions_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Адрес пуш-сервиса браузера: полный URL, полученный из PushManager.subscribe.
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    # Открытый ключ пользователя для шифрования полезной нагрузки (P-256, base64url).
    p256dh_key: Mapped[str] = mapped_column(Text, nullable=False)
    # Секрет авторизации подписки (base64url).
    auth_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    # Подписка активна: `false` после отписки, пуши больше не уходят.
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )


class PushEventSetting(Base):
    """Настройка одного push-события для одного сотрудника.

    Строка есть только у пары, которую владелец менял хотя бы раз. Отсутствие
    строки читается как «выключено, 09:00» — и в ответе API, и при постановке
    доставок. Время хранится строкой `HH:MM` в поясе `Europe/Moscow`; формат
    проверяет домен (`app/push_events.py`), а не схема базы.
    """

    __tablename__ = "push_event_settings"
    __table_args__ = (
        UniqueConstraint("user_id", "event_code", name="uq_push_event_settings_user_event"),
        Index("ix_push_event_settings_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_code: Mapped[str] = mapped_column(String(60), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    notify_time: Mapped[str] = mapped_column(
        String(5), nullable=False, default="09:00", server_default="09:00"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


# Вид события для тестового пуш-сообщения: отдельный код, чтобы тестовая
# доставка не путалась с настоящим событием из персональных правил.
PUSH_TEST_KIND = "push_test"

# Заголовок вида события для кабинета.
PUSH_KIND_TITLES = {
    PUSH_TEST_KIND: "Тестовое уведомление",
}


def push_kind_title(kind: str) -> str:
    """Заголовок вида события для кабинета. Незнакомый код отдаётся как есть."""
    return PUSH_KIND_TITLES.get(kind, kind)
