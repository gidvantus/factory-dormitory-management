"""Контракт CRM-карточек: создание, ответ и тексты отказов проверки."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

CrmCardKind = Literal["individual", "legal_entity"]

NAME_REQUIRED_MESSAGE = "Укажите ФИО или наименование"
NAME_TOO_LONG_MESSAGE = "ФИО или наименование не длиннее 255 символов"
PHONE_REQUIRED_MESSAGE = "Укажите телефон для физического лица"
PHONE_INVALID_MESSAGE = "Укажите номер телефона из 10–15 цифр"
INN_REQUIRED_MESSAGE = "Укажите ИНН для юридического лица"
INN_FORMAT_MESSAGE = "ИНН должен состоять из 10 или 12 цифр"
INN_INDIVIDUAL_MESSAGE = "ИНН указывается только для юридического лица"
EMAIL_INVALID_MESSAGE = "Укажите корректный email"

NAME_MAX_LENGTH = 255
PHONE_MAX_LENGTH = 30
EMAIL_MAX_LENGTH = 320
INN_PATTERN = re.compile(r"^\d{10}$|^\d{12}$")
PHONE_PATTERN = re.compile(r"\+?[0-9 ()-]+")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CrmCardValidationError(ValueError):
    """Ошибка проверки карточки: текст уходит клиенту дословно."""


class CrmCardCreate(BaseModel):
    """Тело создания карточки.

    Лишние поля, включая `user_id` и `organization_id`, отклоняются
    `extra="forbid"`: принадлежность и автора ставит сервер. Обязательность
    и формат полей проверяет `validate_card` — чтобы текст отказа приходил
    строкой в `detail`, а не списком pydantic.
    """

    model_config = ConfigDict(extra="forbid")

    kind: CrmCardKind
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    inn: str | None = None


class CrmCardResponse(BaseModel):
    """Карточка организации в списке и при чтении."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: CrmCardKind
    name: str
    phone: str | None
    email: str | None
    inn: str | None
    created_at: datetime


@dataclass(frozen=True)
class CrmCardData:
    """Проверенные и нормализованные значения для записи в базу."""

    kind: CrmCardKind
    name: str
    phone: str | None
    email: str | None
    inn: str | None


def _normalize_name(value: Any) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise CrmCardValidationError(NAME_REQUIRED_MESSAGE)
    name = " ".join(value.split())
    if not name:
        raise CrmCardValidationError(NAME_REQUIRED_MESSAGE)
    if len(name) > NAME_MAX_LENGTH:
        raise CrmCardValidationError(NAME_TOO_LONG_MESSAGE)
    return name


def _normalize_phone(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CrmCardValidationError(PHONE_INVALID_MESSAGE)
    phone = value.strip()
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if (
        len(phone) > PHONE_MAX_LENGTH
        or not PHONE_PATTERN.fullmatch(phone)
        or not 10 <= len(digits) <= 15
    ):
        raise CrmCardValidationError(PHONE_INVALID_MESSAGE)
    return phone


def _normalize_inn(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CrmCardValidationError(INN_FORMAT_MESSAGE)
    inn = value.strip()
    if not inn:
        return None
    if not INN_PATTERN.fullmatch(inn):
        raise CrmCardValidationError(INN_FORMAT_MESSAGE)
    return inn


def _normalize_email(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CrmCardValidationError(EMAIL_INVALID_MESSAGE)
    email = value.strip()
    if not email:
        return None
    if len(email) > EMAIL_MAX_LENGTH or not EMAIL_PATTERN.fullmatch(email):
        raise CrmCardValidationError(EMAIL_INVALID_MESSAGE)
    return email


def validate_card(payload: CrmCardCreate) -> CrmCardData:
    """Проверить карточку по правилам вида и вернуть чистые значения.

    Текст исключения — дословная строка из «Контракта половин»: роут отдаёт
    её как `422 {"detail": "..."}`, фронтенд показывает без переписывания.
    """
    name = _normalize_name(payload.name)
    phone = _normalize_phone(payload.phone)
    email = _normalize_email(payload.email)
    inn = _normalize_inn(payload.inn)

    if payload.kind == "individual":
        if inn is not None:
            raise CrmCardValidationError(INN_INDIVIDUAL_MESSAGE)
        if phone is None:
            raise CrmCardValidationError(PHONE_REQUIRED_MESSAGE)
        return CrmCardData(kind="individual", name=name, phone=phone, email=email, inn=None)

    if inn is None:
        raise CrmCardValidationError(INN_REQUIRED_MESSAGE)
    return CrmCardData(kind="legal_entity", name=name, phone=phone, email=email, inn=inn)
