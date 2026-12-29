"""Профиль, права разделов и обмен данными используют настройки должности организации."""

from typing import Annotated

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.access import SUBSCRIBED_USER_RESPONSES, DbSession, SubscribedUser
from app.api.organization import Membership
from app.models.role_permission import (
    ACCESS_ROLES,
    DEFAULT_ROLE_PERMISSIONS,
    RolePermission,
    seed_role_permissions,
)
from app.models.user import User
from app.schemas.role_permission import ExchangePermissions
from app.schemas.user import ErrorResponse

__all__ = [
    "DEFAULT_ROLE_PERMISSIONS",
    "EXCHANGE_USER_RESPONSES",
    "EXPORT_FORBIDDEN_DETAIL",
    "IMPORT_FORBIDDEN_DETAIL",
    "ExportUser",
    "ImportUser",
    "permissions_for",
    "require_export_user",
    "require_import_user",
    "seed_role_permissions",
]

IMPORT_FORBIDDEN_DETAIL = "Нет права на импорт данных"
EXPORT_FORBIDDEN_DETAIL = "Нет права на экспорт данных"

EXCHANGE_USER_RESPONSES = {
    **SUBSCRIBED_USER_RESPONSES,
    403: {
        "model": ErrorResponse,
        "description": (
            f"{SUBSCRIBED_USER_RESPONSES[403]['description']}; "
            f"{IMPORT_FORBIDDEN_DETAIL}; {EXPORT_FORBIDDEN_DETAIL}"
        ),
    },
}


def permissions_for(
    db: Session, organization_id: int | None, role: str | None
) -> ExchangePermissions:
    if role == "owner":
        return ExchangePermissions(**dict.fromkeys(ExchangePermissions.model_fields, True))
    # Старые приглашения выдавали `member`; на них действуют права менеджера.
    if role == "member":
        role = "manager"
    if role not in ACCESS_ROLES or organization_id is None:
        return ExchangePermissions(**dict.fromkeys(ExchangePermissions.model_fields, False))
    row = db.get(RolePermission, (organization_id, role))
    return ExchangePermissions(
        **{
            field: getattr(row, field) if row else True
            for field in ExchangePermissions.model_fields
        }
    )


def require_import_user(user: SubscribedUser, membership: Membership, db: DbSession) -> User:
    if not permissions_for(db, membership.organization_id, membership.role).import_enabled:
        raise HTTPException(403, IMPORT_FORBIDDEN_DETAIL)
    return user


def require_export_user(user: SubscribedUser, membership: Membership, db: DbSession) -> User:
    if not permissions_for(db, membership.organization_id, membership.role).export_enabled:
        raise HTTPException(403, EXPORT_FORBIDDEN_DETAIL)
    return user


ImportUser = Annotated[User, Depends(require_import_user)]
ExportUser = Annotated[User, Depends(require_export_user)]
