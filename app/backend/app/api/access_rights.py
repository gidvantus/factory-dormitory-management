"""Права должностей организации: настраивает только владелец своей организации."""

from typing import Annotated, cast

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.organization import (
    ORGANIZATION_NOT_FOUND_DETAIL,
    OwnerMembership,
)
from app.db import get_db
from app.models.role_permission import ACCESS_ROLES, RolePermission
from app.role_permissions import permissions_for
from app.schemas.role_permission import (
    AccessRole,
    RolePermissionResponse,
    UpdateRolePermissionRequest,
)
from app.schemas.user import ErrorResponse

ORGANIZATION_ACCESS_FORBIDDEN_DETAIL = "Недостаточно прав"

router = APIRouter(
    prefix="/organization/access-rights",
    tags=["access-rights"],
    responses={
        401: {"model": ErrorResponse, "description": "Требуется авторизация"},
        403: {"model": ErrorResponse, "description": ORGANIZATION_ACCESS_FORBIDDEN_DETAIL},
        404: {"model": ErrorResponse, "description": ORGANIZATION_NOT_FOUND_DETAIL},
    },
)
DbSession = Annotated[Session, Depends(get_db)]


@router.get(
    "",
    response_model=list[RolePermissionResponse],
    summary="Права должностей организации",
)
def read_organization_access_rights(
    membership: OwnerMembership, db: DbSession
) -> list[RolePermissionResponse]:
    return [
        RolePermissionResponse(
            role=cast(AccessRole, role),
            **permissions_for(db, membership.organization_id, role).model_dump(),
        )
        for role in ACCESS_ROLES
    ]


@router.patch(
    "/{role}",
    response_model=RolePermissionResponse,
    summary="Изменить права должности в своей организации",
)
def update_organization_access_rights(
    role: AccessRole,
    payload: UpdateRolePermissionRequest,
    membership: OwnerMembership,
    db: DbSession,
) -> RolePermissionResponse:
    # Имя не `row`: в `app/api` оно закреплено за строкой таблицы каталога, и
    # инвентарь путей записи считает его точкой записи строки каталога.
    permission = db.get(RolePermission, (membership.organization_id, role))
    if permission is None:
        permission = RolePermission(organization_id=membership.organization_id, role=role)
        db.add(permission)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(permission, field, value)
    db.commit()
    db.refresh(permission)
    return RolePermissionResponse.model_validate(permission)
