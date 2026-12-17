"""Платформенные баннеры-объявления (#414).

Объявление оператора показывается всем пользователям платформы до закрытия
пользователем или истечения срока. Создавать и снимать с публикации может
пользователь с ролью администратора или владельца организации — гейт
`require_platform_operator`, analogous to `OwnDormitory`, но для платформы:
проверка роли в сессии, а не сервисного токена кабинета оператора.

Чтение (`GET` и отметка прочитанного) — по сессии пользователя (`crm_session`),
письмо — тому же пользователю с проверкой роли.
"""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.organization import require_organization_membership
from app.db import get_db
from app.models.platform_announcement import PlatformAnnouncement, PlatformAnnouncementRead
from app.models.user import User
from app.schemas.platform_announcement import (
    PlatformAnnouncement as PlatformAnnouncementSchema,
)
from app.schemas.platform_announcement import (
    PlatformAnnouncementCreate,
    PlatformAnnouncementUpdate,
)
from app.schemas.user import ErrorResponse
from app.security import CurrentUser

# Текст отказа — часть контракта: фронт показывает `detail` дословно.
ANNOUNCEMENT_NOT_FOUND_DETAIL = "Объявление не найден"
FORBIDDEN_DETAIL = "Недостаточно прав"

router = APIRouter(
    prefix="/platform/announcements",
    tags=["platform"],
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Требуется авторизация",
        },
    },
)

DbSession = Annotated[Session, Depends(get_db)]

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
PageLimit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
PageOffset = Annotated[int, Query(ge=0)]

# Роли, которым разрешено публиковать и снимать объявления платформы.
PLATFORM_OPERATOR_ROLES = frozenset({"admin", "owner"})


def require_platform_operator(user: CurrentUser, db: DbSession) -> User:
    """Пользователь с ролью администратора или владельца в сессии.

    Иначе — `403 «Недостаточно прав»`. Пользователь без организации — `404`
    «Организация не найден» (`require_organization_membership`).
    """
    membership = require_organization_membership(user, db)
    if membership.role not in PLATFORM_OPERATOR_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN_DETAIL)
    return user


def _active_now() -> datetime:
    """Текущий момент для фильтра периода показа."""
    return datetime.now(UTC)


def _unread_condition(user_id: int) -> Any:
    """Объявление не прочитано пользователем: нет строки в `platform_announcement_read`."""
    return ~PlatformAnnouncement.id.in_(
        select(PlatformAnnouncementRead.announcement_id).where(
            PlatformAnnouncementRead.user_id == user_id
        )
    )


def _active_condition(now: datetime) -> list[Any]:
    """Объявление активно и в периоде показа: флаг, начало и конец."""
    return [
        PlatformAnnouncement.is_active.is_(True),
        or_(
            PlatformAnnouncement.published_at.is_(None),
            PlatformAnnouncement.published_at <= now,
        ),
        or_(
            PlatformAnnouncement.expires_at.is_(None),
            PlatformAnnouncement.expires_at > now,
        ),
    ]


@router.get(
    "",
    response_model=list[PlatformAnnouncementSchema],
    summary="Активные непрочитанные объявления платформы",
)
def list_announcements(
    user: CurrentUser,
    db: DbSession,
    limit: PageLimit = DEFAULT_LIMIT,
    offset: PageOffset = 0,
) -> list[PlatformAnnouncementSchema]:
    """Активные объявления, не прочитанные текущим пользователем, свежие сверху.

    Фильтр по `is_active`, `published_at` и `expires_at`: объявление показывается,
    пока флаг включён, наступило время начала и не наступил конец (или конца нет).
    """
    now = _active_now()
    rows = (
        db.execute(
            select(PlatformAnnouncement)
            .where(*_active_condition(now), _unread_condition(user.id))
            .order_by(PlatformAnnouncement.id.desc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return [PlatformAnnouncementSchema.model_validate(row) for row in rows]


@router.post(
    "",
    response_model=PlatformAnnouncementSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Создать объявление платформы",
)
def create_announcement(
    payload: PlatformAnnouncementCreate,
    user: CurrentUser,
    db: DbSession,
    _operator: Annotated[User, Depends(require_platform_operator)],
) -> PlatformAnnouncementSchema:
    """Создать объявление. Автор — текущий пользователь из сессии."""
    announcement = PlatformAnnouncement(
        title=payload.title,
        text=payload.text,
        published_at=payload.published_at,
        expires_at=payload.expires_at,
        is_active=payload.is_active,
        author_id=user.id,
        organization_id=payload.organization_id,
    )
    db.add(announcement)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise
    db.refresh(announcement)
    return PlatformAnnouncementSchema.model_validate(announcement)


@router.patch(
    "/{announcement_id}",
    response_model=PlatformAnnouncementSchema,
    summary="Обновить или снять с публикации объявление",
)
def update_announcement(
    announcement_id: int,
    payload: PlatformAnnouncementUpdate,
    user: CurrentUser,
    db: DbSession,
    _operator: Annotated[User, Depends(require_platform_operator)],
) -> PlatformAnnouncementSchema:
    """Поля меняются только те, что пришли в теле. `is_active = false` — снять с публикации."""
    announcement = db.get(PlatformAnnouncement, announcement_id)
    if announcement is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ANNOUNCEMENT_NOT_FOUND_DETAIL)
    for field in payload.model_fields_set:
        setattr(announcement, field, getattr(payload, field))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise
    db.refresh(announcement)
    return PlatformAnnouncementSchema.model_validate(announcement)


@router.post(
    "/{announcement_id}/read",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Отметить объявление прочитанным",
)
def mark_announcement_read(
    announcement_id: int,
    user: CurrentUser,
    db: DbSession,
) -> None:
    """Зафиксировать прочтение пользователем. Идемпотентно: повторное чтение — без ошибки."""
    announcement = db.get(PlatformAnnouncement, announcement_id)
    if announcement is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ANNOUNCEMENT_NOT_FOUND_DETAIL)
    db.add(PlatformAnnouncementRead(user_id=user.id, announcement_id=announcement_id))
    try:
        db.commit()
    except IntegrityError:
        # Уникальная пара (user_id, announcement_id): уже прочитано — идемпотентно.
        db.rollback()
        return
