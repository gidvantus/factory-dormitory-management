"""Проверка служебного контекста CRM.

Сервис не знает о сессиях Домового: cookie `crm_session` к нему не приходит и
не читается. Он доверяет только двум заголовкам от основного API:
`X-CRM-Service-Token` (сверяется с секретом в постоянном времени) и
`X-CRM-Context` (JWT с подписанным контекстом пользователя и организации).

Любой отказ — один и тот же внутренний `401 {"detail": "Требуется служебный
контекст"}`: наружу его превращает шлюз основного API, а клиенту отличить
причины отказа незачем.
"""

from dataclasses import dataclass
from secrets import compare_digest
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status

from app.config import get_settings

SERVICE_TOKEN_HEADER = "X-CRM-Service-Token"
CONTEXT_HEADER = "X-CRM-Context"
CONTEXT_REQUIRED_DETAIL = "Требуется служебный контекст"

# Claims, без которых контекст не годится. `exp`, `iss`, `aud` проверяет сам
# `jwt.decode` — они тоже перечислены в `require`, чтобы отсутствие любого из
# них считалось отказом, а не проходило молча.
REQUIRED_CLAIMS = (
    "exp",
    "iss",
    "aud",
    "sub",
    "org_id",
    "role",
    "role_id",
    "permissions",
    "impersonated",
)

KIND_PERMISSION_KEYS = ("crm_individual", "crm_legal_entity")
PERMISSION_LEVELS = frozenset({"none", "view", "edit"})


@dataclass(frozen=True)
class CrmContext:
    """Подписанный контекст пользователя из шлюза основного API."""

    user_id: int
    organization_id: int
    role: str
    role_id: int | None
    permissions: dict[str, str]
    impersonated: bool
    author: str


def _secret_matches(provided: str, expected: str) -> bool:
    """Сверить заголовок с секретом в постоянном времени и без исключений.

    Сравниваются байты UTF-8: `compare_digest` для `str` с не-ASCII бросает
    `TypeError`, а заголовок с таким байтом — просто неверный токен, а не `500`.
    """
    return compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def _invalid_context() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=CONTEXT_REQUIRED_DETAIL,
    )


def decode_context(token: str) -> CrmContext | None:
    """Разобрать и проверить JWT контекста. Любая проблема — `None`."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.crm_context_secret,
            algorithms=[settings.crm_context_algorithm],
            issuer=settings.crm_context_issuer,
            audience=settings.crm_context_audience,
            # PyJWT считает claim со значением `null` отсутствующим, а `role_id`
            # по контракту бывает `null`; его наличие проверяем ниже сами.
            options={"require": [claim for claim in REQUIRED_CLAIMS if claim != "role_id"]},
        )
    except jwt.PyJWTError:
        return None
    if "role_id" not in payload:
        return None

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject.isdigit():
        return None
    organization_id = payload.get("org_id")
    if not isinstance(organization_id, int) or isinstance(organization_id, bool):
        return None
    role = payload.get("role")
    if not isinstance(role, str):
        return None
    role_id = payload.get("role_id")
    if role_id is not None and (
        not isinstance(role_id, int) or isinstance(role_id, bool) or role_id < 1
    ):
        return None
    permissions = payload.get("permissions")
    if not isinstance(permissions, dict):
        return None
    checked: dict[str, str] = {}
    for key, value in permissions.items():
        if not isinstance(key, str) or not isinstance(value, str) or value not in PERMISSION_LEVELS:
            return None
        checked[key] = value
    if any(key not in checked for key in KIND_PERMISSION_KEYS):
        return None
    impersonated = payload.get("impersonated")
    if not isinstance(impersonated, bool):
        return None
    author = payload.get("author", "")
    if not isinstance(author, str) or len(author) > 255 or "\x00" in author:
        return None

    return CrmContext(
        user_id=int(subject),
        organization_id=organization_id,
        role=role,
        role_id=role_id,
        permissions=checked,
        impersonated=impersonated,
        author=author.strip() or f"Сотрудник №{subject}",
    )


def require_crm_context(request: Request) -> CrmContext:
    """Зависимость роутов CRM: служебный токен и подписанный контекст."""
    settings = get_settings()
    provided_token = request.headers.get(SERVICE_TOKEN_HEADER, "")
    if not provided_token or not _secret_matches(provided_token, settings.crm_service_token):
        raise _invalid_context()
    raw_context = request.headers.get(CONTEXT_HEADER, "")
    if not raw_context:
        raise _invalid_context()
    context = decode_context(raw_context)
    if context is None:
        raise _invalid_context()
    return context


CrmContextDep = Annotated[CrmContext, Depends(require_crm_context)]
