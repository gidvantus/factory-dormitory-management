"""Схемы запросов и ответов Telegram-уведомлений.

Контракт один на две аудитории: бот (сервисный токен) и кабинет (cookie). Роуты
бота и кабинета живут в одном файле `app/api/telegram.py`, поэтому и схемы
рядом — так по одному файлу видно, что именно уходит наружу.
"""

from pydantic import BaseModel, Field

# Тексты отказа кабинета. Технических подробностей в них нет намеренно.
TELEGRAM_NOT_CONFIGURED_DETAIL = "Telegram не настроен"
TELEGRAM_NOT_CONNECTED_DETAIL = "Telegram не подключён"
# Ручки кабинета и бота закрыты, пока уведомления выключены флагом окружения.
TELEGRAM_NOTIFICATIONS_DISABLED_DETAIL = "Уведомления в Telegram отключены"

# Причина 410 у бота: код неизвестен, просрочен или уже погашен.
INVALID_LINK_CODE_REASON = "invalid_code"


class ChatLinkRequest(BaseModel):
    """`POST /api/telegram/chat` — привязка чата по коду из кабинета."""

    code: str = Field(min_length=1, max_length=512)
    chat_id: str = Field(min_length=1, max_length=32)
    username: str | None = Field(default=None, max_length=64)


class ChatLinkResponse(BaseModel):
    """Ответ привязки. 200 — `linked: true`, 410 — `linked: false` с причиной."""

    linked: bool
    full_name: str | None = None
    reason: str | None = None


class FeedItemResponse(BaseModel):
    """Одно готовое сообщение для бота."""

    id: int
    text: str


class FeedResponse(BaseModel):
    """Лента чата. Пустая лента — это 200 с пустым `items`."""

    items: list[FeedItemResponse]


class ChatsResponse(BaseModel):
    """Чаты с живой привязкой — по этому списку бот обходит ленты.

    Отдельная ручка, а не поле в `feed`: лента адресована одному чату, а список
    отвечает на вопрос «кому вообще может быть что-то доставить». Без него бот
    знал бы только те чаты, откуда пришло обновление, и готовое уведомление
    ждало бы, пока получатель сам напишет боту.
    """

    items: list[str]


class BadRequestResponse(BaseModel):
    """Тело запроса не разбирается: его отдаёт Starlette до валидации схемы."""

    detail: str


class DeliveryFailedRequest(BaseModel):
    """`POST /api/telegram/feed/{id}/failed` — Bot API отказал.

    Длина здесь не ограничена: текст обрезается до длины колонки в
    `app/notifications.py`, чтобы длинное значение не превращалось в 422 вместо
    отметки `failed`.
    """

    error: str = Field(default="")


class TelegramStatusResponse(BaseModel):
    """Состояние подключения для карточки кабинета."""

    connected: bool
    username: str | None
    bot_username: str


class TelegramConnectResponse(BaseModel):
    """Код привязки и ссылка на бота: имя бота фронт не знает, его даёт сервер."""

    code: str
    deep_link: str
    expires_at: str


class TelegramDisconnectResponse(BaseModel):
    connected: bool


class TestMessageResponse(BaseModel):
    """Тестовое сообщение поставлено в очередь."""

    queued: bool
