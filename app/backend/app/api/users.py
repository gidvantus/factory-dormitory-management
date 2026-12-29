"""Профиль текущего пользователя."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.membership_access import (
    MEMBER_ACCESS_DISABLED_DETAIL,
    ensure_membership_enabled,
    membership_for_user,
)
from app.models.user import User
from app.role_permissions import permissions_for
from app.schemas.user import ErrorResponse, MeResponse, UpdateMeRequest
from app.security import CurrentUser

router = APIRouter(tags=["users"])
DbSession = Annotated[Session, Depends(get_db)]


def _me_response(user: User, db: Session) -> MeResponse:
    membership = membership_for_user(db, user)
    is_deactivated = membership is not None and membership.is_deactivated
    # Деактивированное членство не даёт ни роли, ни прав: отказ отдаёт ручка,
    # а экран по `is_deactivated` показывает «Доступ отключён».
    role = None if membership is None or is_deactivated else membership.role
    organization_id = membership.organization_id if membership is not None else None
    return MeResponse(
        email=user.email,
        full_name=user.full_name,
        created_at=user.created_at,
        is_active=user.is_active,
        is_deactivated=is_deactivated,
        role=role,
        permissions=permissions_for(db, organization_id, role),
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
            "description": MEMBER_ACCESS_DISABLED_DETAIL,
        },
    },
)
def update_me(payload: UpdateMeRequest, user: CurrentUser, db: DbSession) -> MeResponse:
    """Своё ФИО правит любой вошедший пользователь, независимо от роли.

    Email здесь не меняется: это логин, и его смена — отдельный поток с
    подтверждением. Лишнее поле в теле отсекает `extra="forbid"` в схеме.
    Деактивированный сотрудник профиль читает (`GET /api/me`), но менять его не
    может: `403 «Доступ отключён»`.
    """
    ensure_membership_enabled(db, user)
    user.full_name = payload.full_name
    db.commit()
    db.refresh(user)
    return _me_response(user, db)
