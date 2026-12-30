"""Роли организации и каталог прав: владелец настраивает роли своей организации."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.organization import (
    ORGANIZATION_NOT_FOUND_DETAIL,
    Membership,
    OwnerMembership,
)
from app.db import get_db
from app.models.organization import OrganizationMember
from app.models.role_permission import OrganizationRole
from app.permission_catalog import (
    CATALOG,
    PermissionLevel,
    has_edit,
    validate_permissions,
)
from app.role_permissions import (
    ORGANIZATION_ACCESS_FORBIDDEN_DETAIL,
    ROLE_ASSIGNED_DETAIL,
    ROLE_NAME_DUPLICATE_DETAIL,
    ROLE_NAME_REQUIRED_DETAIL,
    ROLE_NOT_FOUND_DETAIL,
    ROLE_OWNER_IMMUTABLE_DETAIL,
    permissions_for,
    role_levels,
    save_role_levels,
)
from app.schemas.role_permission import (
    CatalogItemResponse,
    CreateRoleRequest,
    RoleListResponse,
    RoleOptionResponse,
    RoleResponse,
    UpdateRoleRequest,
)
from app.schemas.user import ErrorResponse

router = APIRouter(
    prefix="/organization",
    tags=["access-rights"],
    responses={
        401: {"model": ErrorResponse, "description": "Требуется авторизация"},
        403: {"model": ErrorResponse, "description": ORGANIZATION_ACCESS_FORBIDDEN_DETAIL},
        404: {"model": ErrorResponse, "description": ORGANIZATION_NOT_FOUND_DETAIL},
    },
)
DbSession = Annotated[Session, Depends(get_db)]
RoleId = Annotated[int, Path(ge=1)]


def _catalog_response() -> list[CatalogItemResponse]:
    return [
        CatalogItemResponse(
            key=item.key,
            group=item.group,
            view_label=item.view_label,
            edit_label=item.edit_label,
            levels=list(item.levels),
            parent=item.parent,
        )
        for item in CATALOG
    ]


def _role_response(db: Session, role: OrganizationRole) -> RoleResponse:
    return RoleResponse(
        id=role.id,
        name=role.name,
        description=role.description,
        is_owner=role.is_owner,
        only_own_dormitories=role.only_own_dormitories,
        permissions=role_levels(db, role),
    )


def _normalize_name(raw: str) -> str:
    name = raw.strip()
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, ROLE_NAME_REQUIRED_DETAIL)
    if len(name) > 100:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Название роли не длиннее 100 символов",
        )
    return name


def _normalize_description(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if len(text) > 500:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Описание роли не длиннее 500 символов",
        )
    return text


def _validated_permissions(values: dict[str, str]) -> dict[str, PermissionLevel]:
    try:
        return validate_permissions(values)
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from None


def _ensure_unique_name(
    db: Session,
    organization_id: int,
    name: str,
    *,
    exclude_id: int | None = None,
) -> None:
    # Сравнение в Python: `lower()` SQLite не знает кириллицу, а имена ролей
    # русские. Уникальный индекс в базе остаётся страховкой от гонки.
    rows = db.execute(
        select(OrganizationRole.id, OrganizationRole.name).where(
            OrganizationRole.organization_id == organization_id
        )
    ).all()
    wanted = name.casefold()
    if any(row.id != exclude_id and row.name.casefold() == wanted for row in rows):
        raise HTTPException(status.HTTP_409_CONFLICT, ROLE_NAME_DUPLICATE_DETAIL)


def _load_role(db: Session, organization_id: int, role_id: int) -> OrganizationRole:
    role = db.scalar(
        select(OrganizationRole).where(
            OrganizationRole.id == role_id,
            OrganizationRole.organization_id == organization_id,
        )
    )
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ROLE_NOT_FOUND_DETAIL)
    return role


def _commit_role(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, ROLE_NAME_DUPLICATE_DETAIL) from None


@router.get(
    "/roles",
    response_model=RoleListResponse,
    summary="Каталог прав и роли организации",
)
def list_roles(membership: OwnerMembership, db: DbSession) -> RoleListResponse:
    roles = list(
        db.scalars(
            select(OrganizationRole)
            .where(OrganizationRole.organization_id == membership.organization_id)
            .order_by(OrganizationRole.id)
        )
    )
    return RoleListResponse(
        catalog=_catalog_response(),
        roles=[_role_response(db, role) for role in roles],
    )


@router.post(
    "/roles",
    response_model=RoleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Создать роль организации",
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Тело запроса не разбирается как JSON",
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": ROLE_NAME_DUPLICATE_DETAIL,
        },
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": "Неверное название роли или неизвестное право",
        },
    },
)
def create_role(
    payload: CreateRoleRequest, membership: OwnerMembership, db: DbSession
) -> RoleResponse:
    name = _normalize_name(payload.name)
    description = _normalize_description(payload.description)
    _ensure_unique_name(db, membership.organization_id, name)
    levels = _validated_permissions(payload.permissions)
    role = OrganizationRole(
        organization_id=membership.organization_id,
        name=name,
        description=description,
        code=None,
        is_owner=False,
        only_own_dormitories=payload.only_own_dormitories,
    )
    db.add(role)
    db.flush()
    save_role_levels(db, role, levels)
    _commit_role(db)
    db.refresh(role)
    return _role_response(db, role)


@router.patch(
    "/roles/{role_id}",
    response_model=RoleResponse,
    summary="Изменить роль организации",
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Тело запроса не разбирается как JSON",
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": ROLE_NAME_DUPLICATE_DETAIL,
        },
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": "Неверное название роли или неизвестное право",
        },
    },
)
def update_role(
    role_id: RoleId,
    payload: UpdateRoleRequest,
    membership: OwnerMembership,
    db: DbSession,
) -> RoleResponse:
    role = _load_role(db, membership.organization_id, role_id)
    if role.is_owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ROLE_OWNER_IMMUTABLE_DETAIL)

    if payload.name is not None:
        name = _normalize_name(payload.name)
        _ensure_unique_name(db, membership.organization_id, name, exclude_id=role.id)
        role.name = name
    if "description" in payload.model_fields_set:
        role.description = _normalize_description(payload.description)
    if payload.only_own_dormitories is not None:
        role.only_own_dormitories = payload.only_own_dormitories
    if payload.permissions is not None:
        levels = _validated_permissions(payload.permissions)
        save_role_levels(db, role, levels)
    _commit_role(db)
    db.refresh(role)
    return _role_response(db, role)


@router.delete(
    "/roles/{role_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить роль организации",
    responses={
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": ROLE_ASSIGNED_DETAIL,
        },
    },
)
def delete_role(role_id: RoleId, membership: OwnerMembership, db: DbSession) -> None:
    role = _load_role(db, membership.organization_id, role_id)
    if role.is_owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ROLE_OWNER_IMMUTABLE_DETAIL)
    assigned_conditions = [OrganizationMember.role_id == role.id]
    if role.code is not None:
        assigned_conditions.append(
            (OrganizationMember.role_id.is_(None)) & (OrganizationMember.role == role.code)
        )
    assigned = db.scalar(
        select(func.count())
        .select_from(OrganizationMember)
        .where(
            OrganizationMember.organization_id == membership.organization_id,
            or_(*assigned_conditions),
        )
    )
    if assigned:
        raise HTTPException(status.HTTP_409_CONFLICT, ROLE_ASSIGNED_DETAIL)
    db.delete(role)
    db.commit()


@router.get(
    "/role-options",
    response_model=list[RoleOptionResponse],
    summary="Роли для приглашения и смены роли",
)
def role_options(membership: Membership, db: DbSession) -> list[RoleOptionResponse]:
    permissions = permissions_for(db, membership)
    if not has_edit(permissions, "members"):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Нет права на изменение раздела «Сотрудники»"
        )
    roles = db.scalars(
        select(OrganizationRole)
        .where(
            OrganizationRole.organization_id == membership.organization_id,
            OrganizationRole.is_owner.is_(False),
        )
        .order_by(OrganizationRole.id)
    )
    return [
        RoleOptionResponse(id=role.id, name=role.name, description=role.description)
        for role in roles
    ]
