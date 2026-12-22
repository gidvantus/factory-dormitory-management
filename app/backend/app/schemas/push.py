"""Схемы браузерных пушей: подписка, статус и тестовое сообщение.

Контракт один на фронтенд: подписка, проверка состояния и тестовый пуш.
"""

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Потолок длины ключей подписки: валидные P-256/base64url заметно короче.
MAX_KEY_LENGTH = 512
MAX_ENDPOINT_LENGTH = 2048

# Тексты отказа кабинета. Технических подробностей в них нет намеренно.
PUSH_NOT_CONFIGURED_DETAIL = "Браузерные пуши не настроены"
PUSH_NOT_SUBSCRIBED_DETAIL = "Вы не подписаны на браузерные пуши"
# Ручки кабинета закрыты, пока пуши выключены флагом окружения.
PUSH_NOTIFICATIONS_DISABLED_DETAIL = "Браузерные пуши отключены"


class PushSubscriptionRequest(BaseModel):
    """`POST /api/push/subscribe` — подписка на пуши браузера."""

    endpoint: str = Field(min_length=1, max_length=MAX_ENDPOINT_LENGTH)
    # Открытый ключ пользователя (P-256, base64url).
    p256dh: str = Field(min_length=1, max_length=MAX_KEY_LENGTH)
    # Секрет авторизации подписки (base64url).
    auth: str = Field(min_length=1, max_length=MAX_KEY_LENGTH)

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        """Только https-URL с непустым хостом: endpoint уходит в HTTP-запрос.

        `app/push.py` передаёт endpoint в `pywebpush.webpush` как адрес запроса,
        поэтому `http://` и адреса без хоста отклоняются: иначе подпиской можно
        превратить тестовый пуш в запрос к произвольному внутреннему адресу.
        """
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or any(char.isspace() for char in value)
        ):
            raise ValueError("endpoint должен быть https-URL с непустым хостом")
        return value


class PushSubscriptionResponse(BaseModel):
    """Ответ подписки: 200 — подписка сохранена."""

    subscribed: bool


class PushStatusResponse(BaseModel):
    """Состояние подписки для карточки кабинета."""

    subscribed: bool


class PushTestResponse(BaseModel):
    """Тестовое пуш-уведомление поставлено в очередь."""

    queued: bool


class PushEmployeeResponse(BaseModel):
    """Сотрудник организации для выбора в матрице push-событий."""

    user_id: int
    full_name: str
    email: str
    role: str
    is_subscribed: bool


class PushEventResponse(BaseModel):
    """Событие фиксированного каталога push-уведомлений."""

    code: str
    title: str
    description: str
    roles: list[str]


class PushEventSettingResponse(BaseModel):
    """Одно событие в настройках сотрудника."""

    event_code: str
    title: str
    description: str
    is_enabled: bool
    notify_time: str


class PushEmployeeSettingsResponse(BaseModel):
    """Матрица событий выбранного сотрудника."""

    employee_id: int
    full_name: str
    role: str
    is_subscribed: bool
    events: list[PushEventSettingResponse]


class PushEventSettingUpdateRequest(BaseModel):
    """`PUT /api/push/settings/{employee_id}/{event_code}`.

    Оба поля обязательны, лишние запрещены. Время проверяет домен после
    проверок сотрудника и события — порядок отказов часть контракта, поэтому
    регулярки в схеме нет.
    """

    model_config = ConfigDict(extra="forbid")

    is_enabled: bool
    notify_time: str


class PushEventSettingUpdateResponse(BaseModel):
    """Сохранённая строка настройки события."""

    event_code: str
    is_enabled: bool
    notify_time: str
