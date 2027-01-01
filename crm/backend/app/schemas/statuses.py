"""Контракт статусов и воронок CRM: тела запросов, ответы и проверка значений."""

from pydantic import BaseModel, ConfigDict

from app.schemas.crm import CrmCardValidationError

STATUS_NAME_MAX_LENGTH = 80
FUNNEL_NAME_MAX_LENGTH = 100

STATUS_NAME_REQUIRED_MESSAGE = "Укажите название статуса"
STATUS_NAME_TOO_LONG_MESSAGE = "Название статуса не длиннее 80 символов"
FUNNEL_NAME_REQUIRED_MESSAGE = "Укажите название воронки"
FUNNEL_NAME_TOO_LONG_MESSAGE = "Название воронки не длиннее 100 символов"
FUNNEL_EMPTY_MESSAGE = "Выберите хотя бы один статус для воронки"
FUNNEL_DUPLICATE_MESSAGE = "Статусы воронки должны быть уникальными"
FUNNEL_STATUSES_MESSAGE = "Выберите статусы из списка"
CARD_STATUS_MESSAGE = "Выберите статус из списка"


class StatusPayload(BaseModel):
    """Тело создания и переименования статуса."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None


class StatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class FunnelCreate(BaseModel):
    """Тело создания воронки: порядок массива — порядок этапов."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    status_ids: list[int] | None = None


class FunnelUpdate(BaseModel):
    """Тело частичной правки воронки: меняются только переданные поля."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    status_ids: list[int] | None = None


class FunnelResponse(BaseModel):
    id: int
    name: str
    status_ids: list[int]


def name_key(value: str) -> str:
    """Ключ сравнения имён без учёта регистра и лишних пробелов."""
    return " ".join(value.split()).casefold()


def _normalize_name(value: str | None, empty: str, too_long: str, limit: int) -> str:
    if value is None or "\x00" in value:
        raise CrmCardValidationError(empty)
    name = " ".join(value.split())
    if not name:
        raise CrmCardValidationError(empty)
    if len(name) > limit:
        raise CrmCardValidationError(too_long)
    return name


def normalize_status_name(value: str | None) -> str:
    return _normalize_name(
        value,
        STATUS_NAME_REQUIRED_MESSAGE,
        STATUS_NAME_TOO_LONG_MESSAGE,
        STATUS_NAME_MAX_LENGTH,
    )


def normalize_funnel_name(value: str | None) -> str:
    return _normalize_name(
        value,
        FUNNEL_NAME_REQUIRED_MESSAGE,
        FUNNEL_NAME_TOO_LONG_MESSAGE,
        FUNNEL_NAME_MAX_LENGTH,
    )


def validate_funnel_status_ids(status_ids: list[int] | None, known_ids: set[int]) -> list[int]:
    """Проверить состав воронки: непусто, без дублей и только статусы организации."""
    if not status_ids:
        raise CrmCardValidationError(FUNNEL_EMPTY_MESSAGE)
    if len(set(status_ids)) != len(status_ids):
        raise CrmCardValidationError(FUNNEL_DUPLICATE_MESSAGE)
    if any(status_id not in known_ids for status_id in status_ids):
        raise CrmCardValidationError(FUNNEL_STATUSES_MESSAGE)
    return status_ids
