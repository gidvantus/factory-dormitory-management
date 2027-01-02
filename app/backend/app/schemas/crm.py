"""Ответы справочника CRM для выбора ответственного сотрудника."""

from pydantic import BaseModel


class CrmDirectoryRole(BaseModel):
    """Роль организации в справочнике CRM."""

    id: int
    name: str


class CrmDirectoryEmployee(BaseModel):
    """Активный сотрудник организации в справочнике CRM."""

    id: int
    full_name: str
    email: str
