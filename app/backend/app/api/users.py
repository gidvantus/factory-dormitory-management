"""Профиль текущего пользователя."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.dormitory_curator import membership_only_own_dormitories
from app.membership_access import (
    MEMBER_ACCESS_DISABLED_DETAIL,
    ensure_membership_enabled,
    membership_for_user,
)
from app.models.user import User
from app.permission_catalog import empty_permissions, has_edit
from app.role_permissions import (
    membership_role_code,
    membership_role_name,
    permissions_for,
)
from app.schemas.user import ErrorResponse, MeResponse, UpdateMeRequest
from app.security import CurrentUser

router = APIRouter(tags=["users"])
DbSession = Annotated[Session, Depends(get_db)]


def _me_response(user: User, db: Session) -> MeResponse:
    membership = membership_for_user(db, user)
    is_deactivated = membership is not None and membership.is_deactivated
    active_membership = membership is not None and not is_deactivated
    role = membership_role_code(db, membership) if active_membership and membership else None
    role_name = membership_role_name(db, membership) if active_membership and membership else None
    only_own = (
        membership_only_own_dormitories(db, membership)
        if active_membership and membership
        else False
    )
    permissions = (
        permissions_for(db, membership)
        if active_membership and membership is not None
        else empty_permissions()
    )
    return MeResponse(
        email=user.email,
        full_name=user.full_name,
        created_at=user.created_at,
        is_active=user.is_active,
        is_deactivated=is_deactivated,
        role=role,
        role_name=role_name,
        only_own_dormitories=only_own,
        permissions=permissions,
    )


@router.get(
    "/me",
    response_model=MeResponse,
    summary="Данные текущего пользователя",
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Нет валидной cookie сессии",
        },
    },
)
def read_me(user: CurrentUser, db: DbSession) -> MeResponse:
    """Профиль, роль и текущие права на разделы, импорт и экспорт.

    Роль собирается отдельным запросом, а не берётся из `User`: строки членства
    в `users` нет. Права определяют доступные разделы меню и действия обмена
    данными. Схема `MeResponse`, а не
    `UserResponse`, чтобы ответы входа, регистрации и активации не изменились.

    Неактивному пользователю ответ тоже `200`: роль у него уже может быть
    (`admin` приглашённого кабинета), а `is_active` говорит, что кабинет ещё не
    активирован.
    """
    return _me_response(user, db)


@router.patch(
    "/me",
    response_model=MeResponse,
    summary="Изменить своё ФИО",
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Нет валидной cookie сессии",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": (
                f"{MEMBER_ACCESS_DISABLED_DETAIL}; Нет права на изменение раздела «Личные данные»"
            ),
        },
    },
)
def update_me(payload: UpdateMeRequest, user: CurrentUser, db: DbSession) -> MeResponse:
    """Своё ФИО меняет участник с правом изменения раздела «Личные данные»."""
    ensure_membership_enabled(db, user)
    membership = membership_for_user(db, user)
    if membership is None or not has_edit(permissions_for(db, membership), "profile"):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Нет права на изменение раздела «Личные данные»"
        )
    user.full_name = payload.full_name
    db.commit()
    db.refresh(user)
    return _me_response(user, db)
