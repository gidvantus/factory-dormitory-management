"""Шлюз раздела CRM: единственный вход браузера в отдельный `crm-api`.

Основной `api` проверяет сессию, организацию, подписку и права раздела, а затем
проксирует `/api/crm/{path}` в отдельный сервис. Внутрь уходят только
`X-CRM-Service-Token` и подписанный `X-CRM-Context`: cookie Домового не
пересылается, `Set-Cookie` CRM клиенту не возвращается. Организация и автор
карточки берутся в CRM только из подписанного контекста.

Отказы CRM (`400`, `403`, `404`, `409`, `422`, `503`) передаются дословно
вместе со статусом. Собственные отказы шлюза: `503`, если не заданы секреты
контура; `502`, если CRM недоступен или не принял служебный контекст. `401` от
CRM наружу как пользовательский не выходит — иначе поломка контура разлогинила
бы клиента.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.access import SUBSCRIBED_USER_RESPONSES, SubscribedUser
from app.api.organization import Membership
from app.config import get_settings
from app.db import get_db
from app.models.organization import OrganizationMember
from app.models.role_permission import OrganizationRole
from app.models.user import User
from app.role_permissions import (
    membership_role_code,
    permissions_for,
    resolve_membership_role,
)
from app.schemas.crm import CrmDirectoryEmployee, CrmDirectoryRole
from app.schemas.user import ErrorResponse

CRM_SERVICE_TOKEN_HEADER = "X-CRM-Service-Token"
CRM_CONTEXT_HEADER = "X-CRM-Context"
CRM_CONTEXT_ISSUER = "domovoy"
CRM_CONTEXT_AUDIENCE = "crm"
CRM_CONTEXT_ALGORITHM = "HS256"

SERVICE_TOKEN_MISSING_DETAIL = "CRM-сервис не настроен: не задан CRM_SERVICE_TOKEN"
CONTEXT_SECRET_MISSING_DETAIL = "CRM-сервис не настроен: не задан CRM_CONTEXT_SECRET"
CRM_UNAVAILABLE_DETAIL = "CRM-сервис недоступен"
CRM_REJECTED_CONTEXT_DETAIL = "CRM-сервис не принял служебный контекст"
DIRECTORY_FORBIDDEN_DETAIL = "Доступ к разделу «CRM» отключён для вашей должности"
ROLE_NOT_FOUND_DETAIL = "Роль не найдена"
CRM_PERMISSION_KEYS = ("crm_individual", "crm_legal_entity")

PROXY_METHODS = ["GET", "POST", "PATCH", "PUT", "DELETE"]

# Отказы данных CRM, которые клиент видит дословно вместе с телом.
PASS_THROUGH_STATUSES = frozenset(
    {
        status.HTTP_400_BAD_REQUEST,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_404_NOT_FOUND,
        status.HTTP_409_CONFLICT,
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        status.HTTP_503_SERVICE_UNAVAILABLE,
    }
)

GATEWAY_RESPONSES: dict[int | str, dict[str, Any]] = {
    **SUBSCRIBED_USER_RESPONSES,
    status.HTTP_401_UNAUTHORIZED: {
        "model": ErrorResponse,
        "description": "Требуется авторизация",
    },
    status.HTTP_403_FORBIDDEN: {
        "model": ErrorResponse,
        "description": "Доступ к разделу или виду CRM отключён для вашей должности",
    },
    status.HTTP_502_BAD_GATEWAY: {
        "model": ErrorResponse,
        "description": f"{CRM_UNAVAILABLE_DETAIL} или {CRM_REJECTED_CONTEXT_DETAIL}",
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": ErrorResponse,
        "description": (
            f"{SERVICE_TOKEN_MISSING_DETAIL} или {CONTEXT_SECRET_MISSING_DETAIL}, "
            "либо контрактный отказ CRM"
        ),
    },
}

DbSession = Annotated[Session, Depends(get_db)]


def crm_http_client() -> Iterator[httpx.Client]:
    """HTTP-клиент crm-api: создаётся на запрос, а не на импорт модуля.

    Глобальный клиент держал бы соединения между тестами и не давал бы подменить
    транспорт: тесты шлюза герметичны и в сеть не ходят.
    """
    settings = get_settings()
    with httpx.Client(
        base_url=settings.crm_api_base_url,
        timeout=settings.crm_timeout_seconds,
    ) as client:
        yield client


CrmHttpClient = Annotated[httpx.Client, Depends(crm_http_client)]


def _context_token(
    request: Request,
    user: SubscribedUser,
    membership: Membership,
    db: Session,
) -> str:
    """Собрать `X-CRM-Context`: подписанный JWT с правами должности."""
    settings = get_settings()
    if not settings.crm_service_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=SERVICE_TOKEN_MISSING_DETAIL,
        )
    if not settings.crm_context_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=CONTEXT_SECRET_MISSING_DETAIL,
        )
    now = datetime.now(UTC)
    role = resolve_membership_role(db, membership)
    payload: dict[str, Any] = {
        "iss": CRM_CONTEXT_ISSUER,
        "aud": CRM_CONTEXT_AUDIENCE,
        "sub": str(user.id),
        "author": user.full_name,
        "org_id": membership.organization_id,
        "role": membership_role_code(db, membership),
        "role_id": role.id if role is not None else None,
        "permissions": permissions_for(db, membership),
        "impersonated": bool(getattr(request.state, "impersonated_session", False)),
        "iat": now,
        "exp": now + timedelta(seconds=settings.crm_context_ttl_seconds),
    }
    return jwt.encode(payload, settings.crm_context_secret, algorithm=CRM_CONTEXT_ALGORITHM)


router = APIRouter(prefix="/crm", tags=["crm"], responses=GATEWAY_RESPONSES)


def _require_directory_access(db: Session, membership: Membership) -> None:
    permissions = permissions_for(db, membership)
    if not any(permissions.get(key) in ("view", "edit") for key in CRM_PERMISSION_KEYS):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=DIRECTORY_FORBIDDEN_DETAIL,
        )


@router.get("/directory/roles", response_model=list[CrmDirectoryRole])
def directory_roles(
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> list[CrmDirectoryRole]:
    """Роли организации для выбора роли ответственных в настройках CRM."""
    _require_directory_access(db, membership)
    roles = db.scalars(
        select(OrganizationRole)
        .where(OrganizationRole.organization_id == membership.organization_id)
        .order_by(OrganizationRole.id)
    )
    return [CrmDirectoryRole(id=role.id, name=role.name) for role in roles]


@router.get("/directory/employees", response_model=list[CrmDirectoryEmployee])
def directory_employees(
    role_id: Annotated[int, Query(ge=1)],
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> list[CrmDirectoryEmployee]:
    """Активные сотрудники выбранной роли своей организации."""
    _require_directory_access(db, membership)
    role = db.scalar(
        select(OrganizationRole).where(
            OrganizationRole.id == role_id,
            OrganizationRole.organization_id == membership.organization_id,
        )
    )
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ROLE_NOT_FOUND_DETAIL)
    rows = db.execute(
        select(OrganizationMember, User)
        .join(User, User.id == OrganizationMember.user_id)
        .where(
            OrganizationMember.organization_id == membership.organization_id,
            OrganizationMember.deactivated_at.is_(None),
            User.is_active.is_(True),
        )
    ).all()
    employees: list[CrmDirectoryEmployee] = []
    for member, user in rows:
        member_role = resolve_membership_role(db, member)
        if member_role is None or member_role.id != role_id:
            continue
        employees.append(
            CrmDirectoryEmployee(id=user.id, full_name=user.full_name, email=user.email)
        )
    employees.sort(key=lambda item: (item.full_name, item.id))
    return employees


@router.api_route("/{path:path}", methods=PROXY_METHODS)
async def proxy_crm(
    path: str,
    request: Request,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    client: CrmHttpClient,
) -> Response:
    """Проксировать запрос раздела CRM в отдельный сервис.

    Тело читается байтами без разбора и передаётся как есть: `organization_id`
    и `user_id` из тела не имеют значения, их не принимает схема CRM, а
    организация и автор берутся из подписанного контекста.
    """
    settings = get_settings()
    context_token = _context_token(request, user, membership, db)
    body = await request.body()

    headers: dict[str, str] = {
        CRM_SERVICE_TOKEN_HEADER: settings.crm_service_token,
        CRM_CONTEXT_HEADER: context_token,
    }
    content_type = request.headers.get("content-type")
    if content_type:
        headers["content-type"] = content_type

    target = request.url.path
    if request.url.query:
        target = f"{target}?{request.url.query}"

    try:
        upstream = await run_in_threadpool(
            client.request,
            request.method,
            target,
            content=body,
            headers=headers,
        )
    except httpx.HTTPError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=CRM_UNAVAILABLE_DETAIL,
        ) from None

    if upstream.status_code == status.HTTP_401_UNAUTHORIZED:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=CRM_REJECTED_CONTEXT_DETAIL,
        )
    if upstream.status_code in PASS_THROUGH_STATUSES or 200 <= upstream.status_code < 300:
        response_headers: dict[str, str] = {}
        upstream_content_type = upstream.headers.get("content-type")
        if upstream_content_type:
            response_headers["content-type"] = upstream_content_type
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers=response_headers,
        )
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=CRM_UNAVAILABLE_DETAIL,
    )
