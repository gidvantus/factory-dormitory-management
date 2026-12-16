"""Схемы браузерных пушей: подписка, статус и тестовое сообщение.

Контракт один на фронтенд: подписка, проверка состояния и тестовый пуш.
"""

from pydantic import BaseModel, Field

# Тексты отказа кабинета. Технических подробностей в них нет намеренно.
PUSH_NOT_CONFIGURED_DETAIL = "Браузерные пуши не настроены"
PUSH_NOT_SUBSCRIBED_DETAIL = "Вы не подписаны на браузерные пуши"
# Ручки кабинета закрыты, пока пуши выключены флагом окружения.
PUSH_NOTIFICATIONS_DISABLED_DETAIL = "Браузерные пуши отключены"


class PushSubscriptionRequest(BaseModel):
    """`POST /api/push/subscribe` — подписка на пуши браузера."""

    endpoint: str = Field(min_length=1)
    # Открытый ключ пользователя (P-256, base64url).
    p256dh: str = Field(min_length=1)
    # Секрет авторизации подписки (base64url).
    auth: str = Field(min_length=1)


class PushSubscriptionResponse(BaseModel):
    """Ответ подписки: 200 — подписка сохранена."""

    subscribed: bool


class PushStatusResponse(BaseModel):
    """Состояние подписки для карточки кабинета."""

    subscribed: bool


class PushTestResponse(BaseModel):
    """Тестовое пуш-уведомление поставлено в очередь."""

    queued: bool
