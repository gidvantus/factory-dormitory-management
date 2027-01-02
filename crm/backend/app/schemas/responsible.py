"""Контракт настройки роли ответственных сотрудников CRM."""

from pydantic import BaseModel, ConfigDict, StrictInt

ROLE_REQUIRED_MESSAGE = "Выберите роль из списка"


class ResponsibleRolePayload(BaseModel):
    """Тело сохранения роли ответственных: поле обязательно, лишние запрещены."""

    model_config = ConfigDict(extra="forbid")

    role_id: StrictInt | None


class ResponsibleRoleResponse(BaseModel):
    """Текущая выбранная роль ответственных организации."""

    role_id: int | None
