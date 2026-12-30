"""Настройки карточек и проверка пользовательских значений CRM."""

import re
from datetime import UTC, date, datetime
from math import isfinite
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.crm import EMAIL_MAX_LENGTH, EMAIL_PATTERN, CrmCardValidationError

FieldFormat = Literal["text", "textarea", "number", "date", "tel", "email", "checkbox", "select"]
CORE_IDS = frozenset({"name", "phone", "email"})


class CardField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,69}$")
    title: str
    format: FieldFormat
    options: list[str] | None = None


class CardSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    fields: list[CardField]
    tile_field_ids: list[str]


class SettingsResponse(CardSettings):
    author: str


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=10000)


class HistoryEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    at: datetime
    author: str
    action: Literal["created", "changed", "message", "archived", "restored"]
    field: dict[str, str] | None = None
    before: str | None = None
    after: str | None = None
    text: str | None = None

    @field_validator("at")
    @classmethod
    def with_timezone(cls, value: datetime) -> datetime:
        return value if value.tzinfo else value.replace(tzinfo=UTC)


def default_settings() -> CardSettings:
    return CardSettings(
        revision=0,
        fields=[
            CardField(id="name", title="ФИО", format="text"),
            CardField(id="phone", title="Телефон", format="tel"),
            CardField(id="email", title="Email", format="email"),
            CardField(
                id="stage",
                title="Статус",
                format="select",
                options=["Новый", "В работе", "Договор заключён"],
            ),
            CardField(id="manager", title="Ответственный", format="text"),
            CardField(id="beds", title="Количество мест", format="number"),
            CardField(id="meeting", title="Дата встречи", format="date"),
        ],
        tile_field_ids=["phone", "email"],
    )


def validate_settings(previous: CardSettings, changes: CardSettings) -> None:
    saved = {field.id: field for field in previous.fields}
    ids: set[str] = set()
    titles: set[str] = set()
    for field in changes.fields:
        if field.id in ids or field.id in {"inn", "constructor", "prototype"}:
            raise CrmCardValidationError("Недопустимый или повторный идентификатор поля")
        ids.add(field.id)
        field.title = field.title.strip()
        title = " ".join(field.title.split()).casefold()
        if not title or len(field.title) > 70 or "\x00" in title:
            raise CrmCardValidationError("Укажите название поля до 70 символов")
        if title in titles:
            raise CrmCardValidationError("Поле с таким названием уже есть")
        titles.add(title)
        old = saved.get(field.id)
        if old and old.format != field.format:
            raise CrmCardValidationError("Формат сохранённого поля изменить нельзя")
        if field.format == "select":
            choices = [item.strip() for item in field.options or []]
            if not choices or any(not item or len(item) > 80 or "\x00" in item for item in choices):
                raise CrmCardValidationError("Укажите варианты списка до 80 символов")
            if len({" ".join(item.split()).casefold() for item in choices}) != len(choices):
                raise CrmCardValidationError("Такой вариант уже есть")
            if old and old.options and choices[: len(old.options)] != old.options:
                raise CrmCardValidationError("Сохранённые варианты списка можно только дополнять")
            field.options = choices
        elif field.options is not None:
            raise CrmCardValidationError("Варианты доступны только для выпадающего списка")
    if not ids.issuperset(saved):
        raise CrmCardValidationError("Сохранённые поля удалять нельзя")
    extra = changes.tile_field_ids
    if len(extra) > 2 or len(set(extra)) != len(extra) or not set(extra) <= ids - {"name", "stage"}:
        raise CrmCardValidationError("К ФИО и статусу можно добавить до двух разных полей")


def merge_values(
    current: dict[str, str], changes: dict[str, str], settings: CardSettings
) -> dict[str, str]:
    fields = {field.id: field for field in settings.fields if field.id not in CORE_IDS}
    result = current.copy()
    for key, raw in changes.items():
        field = fields.get(key)
        if not field:
            raise CrmCardValidationError("Неизвестное поле карточки. Обновите страницу.")
        value = raw.strip()
        if not value:
            result.pop(key, None)
            continue
        if not _valid(field, value):
            raise CrmCardValidationError(f"Проверьте значение поля «{field.title}»")
        result[key] = value
    return result


def _valid(field: CardField, value: str) -> bool:
    if "\x00" in value or len(value) > 10000:
        return False
    if field.format == "select":
        return value in (field.options or [])
    if field.format == "checkbox":
        return value in ("yes", "no")
    if field.format == "number":
        return bool(
            re.fullmatch(r"-?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value)
        ) and isfinite(float(value))
    if field.format == "date":
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    if field.format == "email":
        return len(value) <= EMAIL_MAX_LENGTH and bool(EMAIL_PATTERN.fullmatch(value))
    if field.format == "tel":
        return (
            bool(re.fullmatch(r"\+?[0-9 ()-]+", value))
            and 10 <= sum(c.isdigit() for c in value) <= 15
        )
    return True
