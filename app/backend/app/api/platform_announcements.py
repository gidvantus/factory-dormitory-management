"""Платформенные баннеры-объявления (#414).

Объявление оператора показывается всем пользователям платформы до закрытия
пользователем или истечения срока. Прочтение фиксируется строкой на
пользователя в `platform_announcement_read`.

Два входа в один модуль:

* кабинет пользователя (cookie `crm_session`): `GET /api/platform/announcements`
  — активные непрочитанные объявления текущего пользователя;
  `POST /api/platform/announcements/{id}/read` — закрыть объявление;
* кабинет оператора (сервисный токен `X-Operator-Token`): `GET /all` — весь
  реестр для страницы `/announcements`; `POST` и `PATCH /{id}` — публикация и
  снятие с публикации. Те же write-ручки открыты пользователю кабинета с ролью
  `owner`/`admin` (гейт `require_platform_operator` — аналог `OwnDormitory` для
  платформы: проверка роли в сессии). Это позволяет опубликовать объявление и
  из кабинета клиента, и из кабинета оператора.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit
from app.api.organization import require_organization_membership
from app.db import get_db
from app.membership_access import ensure_membership_enabled
from app.models.platform_announcement import PlatformAnnouncement, PlatformAnnouncementRead
from app.models.user import User
from app.schemas.platform_announcement import (
    PERIOD_INVALID_MESSAGE,
    PlatformAnnouncementCreate,
    PlatformAnnouncementPage,
    PlatformAnnouncementUpdate,
    period_is_valid,
)
from app.schemas.platform_announcement import (
    PlatformAnnouncement as PlatformAnnouncementSchema,
)
from app.schemas.user import ErrorResponse
from app.security import (
    ACTIVATION_REQUIRED_DETAIL,
    INVALID_OPERATOR_TOKEN_DETAIL,
    OPERATOR_TOKEN_HEADER,
    ActiveUser,
    OperatorService,
    operator_service_token_matches,
    session_user,
    unauthorized,
)

# Текст отказа — часть контракта: фронт показывает `detail` дословно.
ANNOUNCEMENT_NOT_FOUND_DETAIL = "Объявление не найдено"
FORBIDDEN_DETAIL = "Недостаточно прав"

# Роли кабинета, которым разрешено публиковать и снимать объявления.
PLATFORM_OPERATOR_ROLES = frozenset({"admin", "owner"})

PAGE_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_401_UNAUTHORIZED: {
        "model": ErrorResponse,
        "description": "Требуется авторизация",
    },
    status.HTTP_403_FORBIDDEN: {
        "model": ErrorResponse,
        "description": ACTIVATION_REQUIRED_DETAIL,
    },
}

OPERATOR_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_401_UNAUTHORIZED: {
        "model": ErrorResponse,
        "description": INVALID_OPERATOR_TOKEN_DETAIL,
    },
}

WRITE_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_401_UNAUTHORIZED: {
        "model": ErrorResponse,
        "description": "Требуется авторизация",
    },
    status.HTTP_403_FORBIDDEN: {
        "model": ErrorResponse,
        "description": f"{FORBIDDEN_DETAIL} или {ACTIVATION_REQUIRED_DETAIL}",
    },
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": (f"Пустой заголовок или текст, {PERIOD_INVALID_MESSAGE} или лишнее поле"),
    },
}

UPDATE_RESPONSES: dict[int | str, dict[str, object]] = {
    **WRITE_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": ANNOUNCEMENT_NOT_FOUND_DETAIL,
    },
}

READ_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_401_UNAUTHORIZED: {
        "model": ErrorResponse,
        "description": "Требуется авторизация",
    },
    status.HTTP_403_FORBIDDEN: {
        "model": ErrorResponse,
        "description": ACTIVATION_REQUIRED_DETAIL,
    },
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": ANNOUNCEMENT_NOT_FOUND_DETAIL,
    },
}

router = APIRouter(
    prefix="/platform/announcements",
    tags=["platform"],
    responses=PAGE_RESPONSES,
)

DbSession = Annotated[Session, Depends(get_db)]

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
PageLimit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
PageOffset = Annotated[int, Query(ge=0)]


@dataclass(frozen=True)
class AnnouncementAuthor:
    """Автор публикации: пользователь кабинета или оператор платформы."""

    # `None` — объявление создано из кабинета оператора (сервисный токен).
    user_id: int | None


def require_platform_operator(request: Request, db: DbSession) -> AnnouncementAuthor:
    """Публикация и снятие: кабинет оператора или роль `owner`/`admin` в сессии.

    Сначала проверяется сервисный токен: кабинет оператора приносит его в
    `X-Operator-Token`, и своего пользователя в основном API у него нет.
    Без заголовка работает сессия кабинета: нужна роль владельца или
    администратора организации. Участнику без роли — `403 «Недостаточно прав»`,
    неактивному — `403`, без сессии и токена — `401`.
    """
    if request.headers.get(OPERATOR_TOKEN_HEADER, ""):
        if not operator_service_token_matches(request):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=INVALID_OPERATOR_TOKEN_DETAIL,
            )
        return AnnouncementAuthor(user_id=None)

    found = session_user(request, db)
    if found is None:
        raise unauthorized()
    user, impersonated = found
    request.state.impersonated_session = impersonated
    audit.record_actor(
        user.id,
        user.active_organization_id,
        user.full_name,
        impersonated=impersonated,
    )
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ACTIVATION_REQUIRED_DETAIL)
    membership = require_organization_membership(user, db)
    from app.permission_catalog import has_edit
    from app.role_permissions import permissions_for

    if not has_edit(permissions_for(db, membership), "organization"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN_DETAIL)
    return AnnouncementAuthor(user_id=user.id)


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


def _audience_condition(user: User) -> Any:
    """Объявление для всех (`organization_id IS NULL`) или для организации пользователя."""
    if user.active_organization_id is None:
        return PlatformAnnouncement.organization_id.is_(None)
    return or_(
        PlatformAnnouncement.organization_id.is_(None),
        PlatformAnnouncement.organization_id == user.active_organization_id,
    )


@router.get(
    "",
    response_model=list[PlatformAnnouncementSchema],
    summary="Активные непрочитанные объявления платформы",
)
def list_announcements(
    user: ActiveUser,
    db: DbSession,
    limit: PageLimit = DEFAULT_LIMIT,
    offset: PageOffset = 0,
) -> list[PlatformAnnouncementSchema]:
    """Активные объявления, не прочитанные текущим пользователем, свежие сверху.

    Фильтр по `is_active`, `published_at`, `expires_at` и аудитории: объявление
    показывается, пока флаг включён, наступило время начала, не наступил конец
    (или конца нет) и оно адресовано всем или организации пользователя.
    """
    ensure_membership_enabled(db, user)
    now = _active_now()
    rows = (
        db.execute(
            select(PlatformAnnouncement)
            .where(
                *_active_condition(now),
                _audience_condition(user),
                _unread_condition(user.id),
            )
            .order_by(PlatformAnnouncement.id.desc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return [PlatformAnnouncementSchema.model_validate(row) for row in rows]


@router.get(
    "/all",
    response_model=PlatformAnnouncementPage,
    summary="Реестр всех объявлений платформы",
    responses={
        **OPERATOR_RESPONSES,
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": "`limit` вне 1..100 или `offset` меньше нуля",
        },
    },
)
def list_all_announcements(
    db: DbSession,
    _operator: OperatorService,
    limit: PageLimit = DEFAULT_LIMIT,
    offset: PageOffset = 0,
) -> PlatformAnnouncementPage:
    """Страница реестра для кабинета оператора: все строки, включая снятые и истёкшие.

    Доступ — только по сервисному токену оператора. Порядок свежие сверху;
    `total` считается отдельным запросом и от страницы не зависит.
    """
    total = db.scalar(select(func.count()).select_from(PlatformAnnouncement)) or 0
    rows = db.scalars(
        select(PlatformAnnouncement)
        .order_by(PlatformAnnouncement.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return PlatformAnnouncementPage(
        items=[PlatformAnnouncementSchema.model_validate(row) for row in rows],
        total=total,
    )


@router.post(
    "",
    response_model=PlatformAnnouncementSchema,
    summary="Создать объявление платформы",
    responses=WRITE_RESPONSES,
)
def create_announcement(
    payload: PlatformAnnouncementCreate,
    db: DbSession,
    author: Annotated[AnnouncementAuthor, Depends(require_platform_operator)],
) -> PlatformAnnouncementSchema:
    """Создать объявление.

    Автор из кабинета — текущий пользователь сессии; из кабинета оператора —
    `None` (сервисный контур). `200`, а не `201`: прокси оператора считает
    успехом только `200`/`204` (`operator/backend/app/main_api.py`).
    """
    announcement = PlatformAnnouncement(
        title=payload.title,
        text=payload.text,
        published_at=payload.published_at,
        expires_at=payload.expires_at,
        is_active=payload.is_active,
        author_id=author.user_id,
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
    responses=UPDATE_RESPONSES,
)
def update_announcement(
    announcement_id: int,
    payload: PlatformAnnouncementUpdate,
    db: DbSession,
    _author: Annotated[AnnouncementAuthor, Depends(require_platform_operator)],
) -> PlatformAnnouncementSchema:
    """Поля меняются только те, что пришли в теле. `is_active = false` — снять с публикации."""
    announcement = db.get(PlatformAnnouncement, announcement_id)
    if announcement is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ANNOUNCEMENT_NOT_FOUND_DETAIL)

    fields = payload.model_fields_set
    if "published_at" in fields or "expires_at" in fields:
        published_at = (
            payload.published_at if "published_at" in fields else announcement.published_at
        )
        expires_at = payload.expires_at if "expires_at" in fields else announcement.expires_at
        if not period_is_valid(published_at, expires_at):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, PERIOD_INVALID_MESSAGE)

    for field in fields:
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
    responses=READ_RESPONSES,
)
def mark_announcement_read(
    announcement_id: int,
    user: ActiveUser,
    db: DbSession,
) -> None:
    """Зафиксировать прочтение пользователем. Идемпотентно: повторное чтение — без ошибки."""
    ensure_membership_enabled(db, user)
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
