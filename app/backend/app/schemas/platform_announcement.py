"""Платформенные баннеры-объявления: схемы ответа и тела запроса (#414).

Текст — plain text, разметка не входит по постановке. `organization_id`
`null` означает объявление для всех пользователей платформы.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class PlatformAnnouncement(BaseModel):
    """Одна строка реестра объявлений платформы."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: int
    title: str
    text: str
    published_at: datetime | None
    expires_at: datetime | None
    is_active: bool
    author_id: int
    organization_id: int | None
    created_at: datetime
    updated_at: datetime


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


class PlatformAnnouncementUpdate(BaseModel):
    """Тело правки: меняются только присланные поля.

    `is_active: false` снимает объявление с публикации — оно убирается у
    всех пользователей. Удаления нет по постановке.
    """

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    text: str | None = Field(default=None, min_length=1)
    published_at: datetime | None = None
    expires_at: datetime | None = None
    is_active: bool | None = None
    organization_id: int | None = None
