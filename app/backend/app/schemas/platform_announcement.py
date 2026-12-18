"""Платформенные баннеры-объявления: схемы ответа и тела запроса (#414).

Текст — plain text, разметка не входит по постановке. `organization_id`
`null` означает объявление для всех пользователей платформы.

Тела запроса проверяются здесь один раз для обоих входов (кабинет пользователя
и кабинет оператора через прокси): пустой заголовок, пустой текст и конец
показа раньше начала — `422` с русским текстом, который фронт печатает как есть.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TITLE_REQUIRED_MESSAGE = "Укажите заголовок"
TEXT_REQUIRED_MESSAGE = "Напишите текст объявления"
PERIOD_INVALID_MESSAGE = "Конец показа должен быть позже начала"


def as_utc(value: datetime) -> datetime:
    """Привести момент к UTC: SQLite отдаёт наивные даты, Postgres — с поясом."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def period_is_valid(published_at: datetime | None, expires_at: datetime | None) -> bool:
    """Верен ли период показа: конец, если задан, обязан быть позже начала."""
    if published_at is None or expires_at is None:
        return True
    return as_utc(expires_at) > as_utc(published_at)


class PlatformAnnouncement(BaseModel):
    """Одна строка реестра объявлений платформы."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: int
    title: str
    text: str
    published_at: datetime | None
    expires_at: datetime | None
    is_active: bool
    author_id: int | None
    organization_id: int | None
    created_at: datetime
    updated_at: datetime


class PlatformAnnouncementPage(BaseModel):
    """Страница реестра объявлений для кабинета оператора: элементы и всего."""

    items: list[PlatformAnnouncement]
    total: int


class PlatformAnnouncementCreate(BaseModel):
    """Тело создания: заголовок, тело, период показа, организация.

    `title` и `text` обязательны и не пустые. `published_at` и `expires_at`
    опциональны: без начала — показывается сразу, без конца — до закрытия
    пользователем. `is_active` по умолчанию включено. `organization_id: null`
    — для всех пользователей.
    """

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    text: str = Field(min_length=1)
    published_at: datetime | None = None
    expires_at: datetime | None = None
    is_active: bool = True
    organization_id: int | None = None

    @field_validator("title")
    @classmethod
    def _title_is_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError(TITLE_REQUIRED_MESSAGE)
        return stripped

    @field_validator("text")
    @classmethod
    def _text_is_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError(TEXT_REQUIRED_MESSAGE)
        # Пробелы по краям не трогаем внутри строки, но пустой текст отсекаем.
        return value.strip("\n")

    @model_validator(mode="after")
    def _period_is_valid(self) -> "PlatformAnnouncementCreate":
        if not period_is_valid(self.published_at, self.expires_at):
            raise ValueError(PERIOD_INVALID_MESSAGE)
        return self


class PlatformAnnouncementUpdate(BaseModel):
    """Тело правки: меняются только присланные поля.

    `is_active: false` снимает объявление с публикации — оно убирается у
    всех пользователей. Удаления нет по постановке. `null` допустим только
    для очищаемых полей (`published_at`, `expires_at`, `organization_id`):
    заголовок, текст и флаг активности обнулить нельзя.
    """

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    text: str | None = Field(default=None, min_length=1)
    published_at: datetime | None = None
    expires_at: datetime | None = None
    is_active: bool | None = None
    organization_id: int | None = None

    @field_validator("title")
    @classmethod
    def _title_is_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError(TITLE_REQUIRED_MESSAGE)
        return stripped

    @field_validator("text")
    @classmethod
    def _text_is_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip():
            raise ValueError(TEXT_REQUIRED_MESSAGE)
        return value.strip("\n")

    @model_validator(mode="after")
    def _required_fields_are_not_null(self) -> "PlatformAnnouncementUpdate":
        for field in ("title", "text", "is_active"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"Поле {field} не может быть пустым")
        return self
