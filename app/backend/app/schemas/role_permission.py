"""Контракт ролей организации, каталога прав и уровней «Просмотр / Изменение»."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.permission_catalog import PermissionLevel

ExchangePermissions = dict[str, PermissionLevel]
PermissionLevelValue = Literal["none", "view", "edit"]


class CatalogItemResponse(BaseModel):
    key: str
    group: str
    view_label: str | None
    edit_label: str
    levels: list[Literal["view", "edit"]]
    parent: str | None


class RoleResponse(BaseModel):
    id: int
    name: str
    description: str | None
    is_owner: bool
    only_own_dormitories: bool
    permissions: dict[str, PermissionLevelValue]


class RoleListResponse(BaseModel):
    catalog: list[CatalogItemResponse]
    roles: list[RoleResponse]


class RoleOptionResponse(BaseModel):
    id: int
    name: str
    description: str | None


class CreateRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    only_own_dormitories: bool = False
    permissions: dict[str, str]


class UpdateRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    only_own_dormitories: bool | None = None
    permissions: dict[str, str] | None = None
