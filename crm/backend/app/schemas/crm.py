"""Контракт CRM-карточек: создание, ответ и тексты отказов проверки."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

CrmCardKind = Literal["individual", "legal_entity"]

NAME_REQUIRED_MESSAGE = "Укажите ФИО или наименование"
NAME_TOO_LONG_MESSAGE = "ФИО или наименование не длиннее 255 символов"
PHONE_REQUIRED_MESSAGE = "Укажите телефон для физического лица"
PHONE_INVALID_MESSAGE = "Укажите номер телефона из 10–15 цифр"
INN_REQUIRED_MESSAGE = "Укажите ИНН для юридического лица"
INN_FORMAT_MESSAGE = "ИНН должен состоять из 10 или 12 цифр"
INN_INDIVIDUAL_MESSAGE = "ИНН указывается только для юридического лица"
EMAIL_INVALID_MESSAGE = "Укажите корректный email"
ARCHIVE_STATUS_MESSAGE = "Укажите статус архива"
RESPONSIBLE_REQUIRED_MESSAGE = "Укажите ответственного сотрудника"
RESPONSIBLE_NAME_MAX_LENGTH = 255
ENTITY_ID_MAX = 2147483647

NAME_MAX_LENGTH = 255
PHONE_MAX_LENGTH = 30
PHONE_NORMALIZED_MAX_LENGTH = 20
EMAIL_MAX_LENGTH = 320
INN_PATTERN = re.compile(r"^[0-9]{10}$|^[0-9]{12}$")
PHONE_PATTERN = re.compile(r"\+?[0-9 ()-]+")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_phone_digits(value: str | None) -> str | None:
    """Ключ дедупликации телефона: только цифры, российские 10/8 → 7.

    Формат хранения и отдачи `phone` не меняется — это отдельное производное
    значение для поиска дублей внутри организации.
    """
    if value is None:
        return None
    digits = re.sub(r"\D", "", value)
    if not digits:
        return None
    if len(digits) == 10:
        return "7" + digits
    if len(digits) == 11 and digits[0] == "8":
        return "7" + digits[1:]
    return digits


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
    custom_values: dict[str, str] = Field(default_factory=dict)
    phone: str | None = None
    email: str | None = None
    inn: str | None = None
    status_id: int | None = None
    responsible_user_id: int | None = None
    responsible_name: str | None = None


class CrmCardUpdate(BaseModel):
    """Тело частичной правки карточки.

    `kind` не редактируется: переданный отдельно, как и `id`,
    `organization_id`, `created_by_id` и любые лишние поля, отклоняется
    `extra="forbid"`. Применяются только поля из `model_fields_set`.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    phone: str | None = None
    email: str | None = None
    inn: str | None = None
    is_archived: StrictBool | None = None
    custom_values: dict[str, str] = Field(default_factory=dict)
    revision: int | None = Field(default=None, ge=1, strict=True)
    status_id: int | None = None
    responsible_user_id: int | None = None
    responsible_name: str | None = None


class CrmCardResponse(BaseModel):
    """Карточка организации в списке и при чтении."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: CrmCardKind
    name: str
    phone: str | None
    email: str | None
    inn: str | None
    status_id: int | None = None
    status_name: str | None = None
    is_archived: bool
    created_at: datetime
    custom_values: dict[str, str]
    revision: int
    responsible_user_id: int | None = None
    responsible_name: str | None = None


@dataclass(frozen=True)
class CrmCardData:
    """Проверенные и нормализованные значения для записи в базу."""

    kind: CrmCardKind
    name: str
    phone: str | None
    email: str | None
    inn: str | None
    is_archived: bool = False
    responsible_user_id: int | None = None
    responsible_name: str | None = None


def _normalize_name(value: str | None) -> str:
    if value is None or "\x00" in value:
        raise CrmCardValidationError(NAME_REQUIRED_MESSAGE)
    name = " ".join(value.split())
    if not name:
        raise CrmCardValidationError(NAME_REQUIRED_MESSAGE)
    if len(name) > NAME_MAX_LENGTH:
        raise CrmCardValidationError(NAME_TOO_LONG_MESSAGE)
    return name


def _normalize_phone(value: str | None) -> str | None:
    if value is None:
        return None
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


def _normalize_inn(value: str | None) -> str | None:
    if value is None:
        return None
    inn = value.strip()
    if not inn:
        return None
    if not INN_PATTERN.fullmatch(inn):
        raise CrmCardValidationError(INN_FORMAT_MESSAGE)
    return inn


def _normalize_email(value: str | None) -> str | None:
    if value is None:
        return None
    email = value.strip()
    if not email:
        return None
    if len(email) > EMAIL_MAX_LENGTH or not EMAIL_PATTERN.fullmatch(email):
        raise CrmCardValidationError(EMAIL_INVALID_MESSAGE)
    return email


def _normalize_responsible_name(value: str | None) -> str:
    if value is None or "\x00" in value:
        raise CrmCardValidationError(RESPONSIBLE_REQUIRED_MESSAGE)
    name = " ".join(value.split())
    if not name or len(name) > RESPONSIBLE_NAME_MAX_LENGTH:
        raise CrmCardValidationError(RESPONSIBLE_REQUIRED_MESSAGE)
    return name


def _validate_responsible_pair(
    user_id: int | None, name: str | None
) -> tuple[int | None, str | None]:
    if user_id is None:
        if name is not None:
            raise CrmCardValidationError(RESPONSIBLE_REQUIRED_MESSAGE)
        return None, None
    if user_id < 1 or user_id > ENTITY_ID_MAX:
        raise CrmCardValidationError(RESPONSIBLE_REQUIRED_MESSAGE)
    return user_id, _normalize_responsible_name(name)


def _updated_responsible(
    fields: set[str], payload: CrmCardUpdate, current: CrmCardData
) -> tuple[int | None, str | None]:
    if "responsible_user_id" in fields:
        if payload.responsible_user_id is None:
            return None, None
        if payload.responsible_user_id < 1 or payload.responsible_user_id > ENTITY_ID_MAX:
            raise CrmCardValidationError(RESPONSIBLE_REQUIRED_MESSAGE)
        if "responsible_name" not in fields:
            raise CrmCardValidationError(RESPONSIBLE_REQUIRED_MESSAGE)
        return (
            payload.responsible_user_id,
            _normalize_responsible_name(payload.responsible_name),
        )
    if "responsible_name" in fields:
        raise CrmCardValidationError(RESPONSIBLE_REQUIRED_MESSAGE)
    return current.responsible_user_id, current.responsible_name


def validate_card(payload: CrmCardCreate) -> CrmCardData:
    """Проверить карточку по правилам вида и вернуть чистые значения.

    Текст исключения — дословная строка из «Контракта половин»: роут отдаёт
    её как `422 {"detail": "..."}`, фронтенд показывает без переписывания.
    """
    name = _normalize_name(payload.name)
    phone = _normalize_phone(payload.phone)
    email = _normalize_email(payload.email)
    inn = _normalize_inn(payload.inn)
    responsible_user_id, responsible_name = _validate_responsible_pair(
        payload.responsible_user_id, payload.responsible_name
    )

    if payload.kind == "individual":
        if inn is not None:
            raise CrmCardValidationError(INN_INDIVIDUAL_MESSAGE)
        if phone is None:
            raise CrmCardValidationError(PHONE_REQUIRED_MESSAGE)
        return CrmCardData(
            kind="individual",
            name=name,
            phone=phone,
            email=email,
            inn=None,
            responsible_user_id=responsible_user_id,
            responsible_name=responsible_name,
        )

    if inn is None:
        raise CrmCardValidationError(INN_REQUIRED_MESSAGE)
    return CrmCardData(
        kind="legal_entity",
        name=name,
        phone=phone,
        email=email,
        inn=inn,
        responsible_user_id=responsible_user_id,
        responsible_name=responsible_name,
    )


def validate_card_update(current: CrmCardData, payload: CrmCardUpdate) -> CrmCardData:
    """Проверить только переданные поля правки по текущему виду карточки.

    Непереданные поля сохраняют прежние значения; ошибка до записи в базу
    гарантирует, что частично валидное тело ничего не меняет.
    """
    fields = payload.model_fields_set
    name = current.name
    phone = current.phone
    email = current.email
    inn = current.inn
    is_archived = current.is_archived

    if "name" in fields:
        name = _normalize_name(payload.name)
    if "phone" in fields:
        phone = _normalize_phone(payload.phone)
    if "email" in fields:
        email = _normalize_email(payload.email)
    if "inn" in fields:
        inn = _normalize_inn(payload.inn)
    if "is_archived" in fields:
        if payload.is_archived is None:
            raise CrmCardValidationError(ARCHIVE_STATUS_MESSAGE)
        is_archived = payload.is_archived
    responsible_user_id, responsible_name = _updated_responsible(fields, payload, current)

    if current.kind == "individual":
        if inn is not None:
            raise CrmCardValidationError(INN_INDIVIDUAL_MESSAGE)
        if phone is None:
            raise CrmCardValidationError(PHONE_REQUIRED_MESSAGE)
        return CrmCardData(
            kind="individual",
            name=name,
            phone=phone,
            email=email,
            inn=None,
            is_archived=is_archived,
            responsible_user_id=responsible_user_id,
            responsible_name=responsible_name,
        )

    if inn is None:
        raise CrmCardValidationError(INN_REQUIRED_MESSAGE)
    return CrmCardData(
        kind="legal_entity",
        name=name,
        phone=phone,
        email=email,
        inn=inn,
        is_archived=is_archived,
        responsible_user_id=responsible_user_id,
        responsible_name=responsible_name,
    )
