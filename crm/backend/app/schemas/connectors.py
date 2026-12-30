"""Контракт коннекторов Avito Job: тела запросов, ответы и тексты 422."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, StrictBool

CONNECTORS_FORBIDDEN_DETAIL = "Настраивать интеграции могут только владелец и администратор"
CONNECTOR_NOT_FOUND_DETAIL = "Коннектор не найден"
CONNECTOR_DUPLICATE_DETAIL = "Коннектор с таким Client ID уже добавлен"
CONNECTOR_DISABLED_DETAIL = "Коннектор отключён"

NAME_REQUIRED_DETAIL = "Укажите название компании"
CLIENT_ID_REQUIRED_DETAIL = "Укажите Client ID"
CLIENT_SECRET_REQUIRED_DETAIL = "Укажите Client Secret"
NAME_TOO_LONG_DETAIL = "Название компании не длиннее 255 символов"
CLIENT_ID_TOO_LONG_DETAIL = "Client ID не длиннее 255 символов"
CLIENT_SECRET_TOO_LONG_DETAIL = "Client Secret не длиннее 512 символов"
FETCH_LIMIT_INVALID_DETAIL = "Количество откликов за один запуск — от 1 до 500"

NAME_MAX_LENGTH = 255
CLIENT_ID_MAX_LENGTH = 255
CLIENT_SECRET_MAX_LENGTH = 512
FETCH_LIMIT_MIN = 1
FETCH_LIMIT_MAX = 500
DEFAULT_FETCH_LIMIT = 100
ACTIVE_STATUS_REQUIRED_DETAIL = "Укажите статус активности"


class ConnectorValidationError(ValueError):
    """Ошибка проверки полей коннектора: текст уходит клиенту дословно."""


class ConnectorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    fetch_limit: int | None = None
    is_active: StrictBool | None = None


class ConnectorUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    fetch_limit: int | None = None
    is_active: StrictBool | None = None


class ConnectorResponse(BaseModel):
    """Ответ коннектора: секрета в нём нет и быть не может."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    client_id: str
    fetch_limit: int
    is_active: bool
    last_sync_at: datetime | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class ConnectorData:
    name: str
    client_id: str
    client_secret: str
    fetch_limit: int
    is_active: bool


def _name(value: str | None) -> str:
    if value is None or "\x00" in value:
        raise ConnectorValidationError(NAME_REQUIRED_DETAIL)
    name = " ".join(value.split())
    if not name:
        raise ConnectorValidationError(NAME_REQUIRED_DETAIL)
    if len(name) > NAME_MAX_LENGTH:
        raise ConnectorValidationError(NAME_TOO_LONG_DETAIL)
    return name


def _client_id(value: str | None) -> str:
    if value is None:
        raise ConnectorValidationError(CLIENT_ID_REQUIRED_DETAIL)
    client_id = value.strip()
    if not client_id:
        raise ConnectorValidationError(CLIENT_ID_REQUIRED_DETAIL)
    if len(client_id) > CLIENT_ID_MAX_LENGTH:
        raise ConnectorValidationError(CLIENT_ID_TOO_LONG_DETAIL)
    return client_id


def _client_secret(value: str | None) -> str:
    if value is None:
        raise ConnectorValidationError(CLIENT_SECRET_REQUIRED_DETAIL)
    secret = value.strip()
    if not secret:
        raise ConnectorValidationError(CLIENT_SECRET_REQUIRED_DETAIL)
    if len(secret) > CLIENT_SECRET_MAX_LENGTH:
        raise ConnectorValidationError(CLIENT_SECRET_TOO_LONG_DETAIL)
    return secret


def _fetch_limit(value: int | None) -> int:
    if value is None:
        return DEFAULT_FETCH_LIMIT
    if isinstance(value, bool) or not FETCH_LIMIT_MIN <= value <= FETCH_LIMIT_MAX:
        raise ConnectorValidationError(FETCH_LIMIT_INVALID_DETAIL)
    return value


def validate_create(payload: ConnectorCreate) -> ConnectorData:
    return ConnectorData(
        name=_name(payload.name),
        client_id=_client_id(payload.client_id),
        client_secret=_client_secret(payload.client_secret),
        fetch_limit=_fetch_limit(payload.fetch_limit),
        is_active=True if payload.is_active is None else payload.is_active,
    )


def validate_update(payload: ConnectorUpdate) -> dict[str, Any]:
    """Только переданные поля; пустой/отсутствующий секрет не меняет прежний."""
    fields = payload.model_fields_set
    values: dict[str, Any] = {}
    if "name" in fields:
        values["name"] = _name(payload.name)
    if "client_id" in fields:
        values["client_id"] = _client_id(payload.client_id)
    if "client_secret" in fields and payload.client_secret is not None:
        secret = payload.client_secret.strip()
        if secret:
            if len(secret) > CLIENT_SECRET_MAX_LENGTH:
                raise ConnectorValidationError(CLIENT_SECRET_TOO_LONG_DETAIL)
            values["client_secret"] = secret
    if "fetch_limit" in fields:
        if payload.fetch_limit is None:
            raise ConnectorValidationError(FETCH_LIMIT_INVALID_DETAIL)
        values["fetch_limit"] = _fetch_limit(payload.fetch_limit)
    if "is_active" in fields:
        if payload.is_active is None:
            raise ConnectorValidationError(ACTIVE_STATUS_REQUIRED_DETAIL)
        values["is_active"] = payload.is_active
    return values
