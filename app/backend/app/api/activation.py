"""Активация личного кабинета по ссылке из письма.

Токен из письма приходит открытым текстом и сразу превращается в SHA-256:
в базе лежит только хеш. Ссылка одноразовая — успешная активация помечает
токен `used_at`, повторный переход отвечает 410.
"""

import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import push_events
from app.api.organization import INVITATION_TOKEN_KIND, create_organization_for_user
from app.api.recovery import RECOVERY_LIMIT_LOG, identifier_hash, try_consume_request
from app.consent import (
    CONSENT_REQUIRED_DETAIL,
    TERMS_REQUIRED_DETAIL,
    record_consent,
    record_terms_acceptance,
)
from app.db import get_db
from app.mail import send_activation_email_task
from app.membership_access import (
    MEMBER_ACCESS_DISABLED_DETAIL,
    ensure_membership_enabled,
    membership_disabled,
)
from app.models.activation import ActivationToken
from app.models.organization import OrganizationMember
from app.models.user import User, email_condition
from app.schemas.activation import (
    ActivateRequest,
    ActivationInfoResponse,
    ResendActivationRequest,
    ResendActivationResponse,
)
from app.schemas.user import ErrorResponse, UserResponse
from app.security import (
    create_access_token,
    hash_activation_token,
    hash_password,
    issue_activation_token,
    session_cookie,
)
from app.trial import trial_ends_at_for

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["activation"])
DbSession = Annotated[Session, Depends(get_db)]

# Разные тексты 410: экран должен объяснить, что именно не так со ссылкой.
UNKNOWN_TOKEN_DETAIL = "Ссылка активации не найдена"
USED_TOKEN_DETAIL = "Ссылка активации уже использована"
EXPIRED_TOKEN_DETAIL = "Срок действия ссылки активации истёк"

# Ответ повторной отправки одинаков и для существующей почты, и для чужой.
RESEND_DETAIL = "Если такой адрес зарегистрирован, письмо отправлено повторно"

GONE_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_410_GONE: {
        "model": ErrorResponse,
        "description": "Ссылка не найдена, уже использована или просрочена",
    },
}


def _as_utc(value: datetime) -> datetime:
    """SQLite отдаёт naive datetime: считаем его UTC, иначе сравнение падает."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def load_activation_token(db: Session, token: str) -> tuple[ActivationToken, User]:
    """Достать живой токен вместе с его владельцем. Иначе — 410 с причиной."""
    record = db.scalar(
        select(ActivationToken).where(ActivationToken.token_hash == hash_activation_token(token))
    )
    if record is None:
        raise HTTPException(status.HTTP_410_GONE, UNKNOWN_TOKEN_DETAIL)
    if record.used_at is not None:
        raise HTTPException(status.HTTP_410_GONE, USED_TOKEN_DETAIL)
    if _as_utc(record.expires_at) <= datetime.now(UTC):
        raise HTTPException(status.HTTP_410_GONE, EXPIRED_TOKEN_DETAIL)

    user = db.get(User, record.user_id)
    if user is None:
        raise HTTPException(status.HTTP_410_GONE, UNKNOWN_TOKEN_DETAIL)
    return record, user


@router.get(
    "/activate/{token}",
    response_model=ActivationInfoResponse,
    summary="Проверить ссылку активации",
    responses=GONE_RESPONSES,
)
def read_activation(
    token: Annotated[str, Path(min_length=1, max_length=512)],
    db: DbSession,
) -> ActivationInfoResponse:
    record, user = load_activation_token(db, token)
    return ActivationInfoResponse(
        email=user.email,
        full_name=user.full_name,
        expires_at=record.expires_at,
        consent_required=user.consent_at is None,
        terms_required=user.terms_accepted_at is None,
    )


@router.post(
    "/activate",
    response_model=UserResponse,
    summary="Задать пароль по ссылке и открыть кабинет",
    responses={
        **GONE_RESPONSES,
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": MEMBER_ACCESS_DISABLED_DETAIL,
        },
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": (
                "Пароль короче восьми символов, нет согласия на обработку данных "
                "или не приняты правила использования платформой"
            ),
        },
    },
)
def activate(payload: ActivateRequest, response: Response, db: DbSession) -> UserResponse:
    record, user = load_activation_token(db, payload.token)
    # Отключённый доступ закрывает активацию до любых правок пользователя.
    ensure_membership_enabled(db, user)

    # Приглашённый сотрудник регистрацию не проходил — ни согласия, ни принятия
    # правил у него нет, и требует их именно эта ручка. Обе проверки стоят до
    # любых правок пользователя: отказ не должен оставлять аккаунт
    # полуактивированным, а токен остаётся живым, чтобы человек мог отметить
    # чекбоксы и повторить.
    #
    # Проверки независимы и смотрят каждая в свою колонку: нет согласия — требуем
    # согласие, нет правил — требуем правила, нет обоих — сначала согласие, как
    # было и до появления правил.
    if user.consent_at is None and not payload.consent:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, CONSENT_REQUIRED_DETAIL)
    if user.terms_accepted_at is None and not payload.terms_accepted:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, TERMS_REQUIRED_DETAIL)

    # Уже записанное (регистрация или прошлая активация) не трогаем: момент и
    # редакция документа фиксируются один раз.
    if user.consent_at is None:
        record_consent(db, user)
    if user.terms_accepted_at is None:
        record_terms_acceptance(db, user)

    user.password_hash = hash_password(payload.password)
    user.is_active = True
    # Активация — начало пробного периода: месяц отсчитывается отсюда, а не от
    # регистрации. Повторная активация невозможна (токен одноразовый), поэтому
    # перезапись даты безопасна: второй раз она не произойдёт.
    user.trial_ends_at = trial_ends_at_for()
    now = datetime.now(UTC)
    record.used_at = now
    # Повторная отправка приглашения могла оставить несколько живых ссылок:
    # активация по любой из них гасит остальные `invitation`, чтобы старая
    # ссылка тоже отвечала 410. Другие виды токенов не трогаем.
    db.execute(
        update(ActivationToken)
        .where(
            ActivationToken.user_id == user.id,
            ActivationToken.kind == INVITATION_TOKEN_KIND,
            ActivationToken.id != record.id,
            ActivationToken.used_at.is_(None),
        )
        .values(used_at=now)
    )

    # Момент «появления» аккаунта: пользователь впервые входит в кабинет, значит
    # ему нужна своя организация. Приглашённый — исключение: строка членства у
    # него уже есть, он входит в организацию приглашающего, и второй организации
    # ему заводить нельзя. Проверка на отсутствие членства делает повторную
    # активацию безопасной: второй организации не появится ни у кого.
    # Смотрим строки членства, а не `users.active_organization_id`: приглашённый
    # получает членство ещё до активации, а ссылка в `users` без строки членства
    # не должна считаться «уже в организации».
    membership = db.scalar(select(OrganizationMember).where(OrganizationMember.user_id == user.id))
    if membership is None:
        create_organization_for_user(db, user)
    invited_organization_id = membership.organization_id if membership is not None else None

    db.commit()
    db.refresh(user)

    if invited_organization_id is not None:
        # Приглашённый (членство было до активации) принял приглашение:
        # уведомляем владельца и администраторов организации после коммита.
        occurrence = f"accepted:{user.id}"
        push_events.safe_queue_event_for_organization(
            db,
            invited_organization_id,
            push_events.OWNER_MEMBER_ACCEPTED_OR_ROLE_CHANGED,
            occurrence,
            body="Сотрудник принял приглашение",
        )
        push_events.safe_queue_event_for_organization(
            db,
            invited_organization_id,
            push_events.ADMIN_MEMBER_ACCEPTED,
            occurrence,
            body="Новый сотрудник принял приглашение",
        )

    response.set_cookie(value=create_access_token(str(user.id)), **session_cookie())
    return UserResponse.model_validate(user)


@router.post(
    "/activate/resend",
    response_model=ResendActivationResponse,
    summary="Отправить письмо активации ещё раз",
    responses={
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": "Тело запроса не разбирается как JSON",
        },
    },
)
def resend_activation(
    payload: ResendActivationRequest,
    background_tasks: BackgroundTasks,
    db: DbSession,
) -> ResendActivationResponse:
    """Ответ всегда 200: по коду нельзя узнать, зарегистрирована ли почта."""
    user = db.scalar(select(User).where(email_condition(payload.email)))

    if user is not None and not user.is_active and not membership_disabled(db, user):
        # Общий с лимитом восстановления счётчик: чередованием двух ручек его не обойти.
        if not try_consume_request(db, payload.email):
            logger.info("%s: %s", RECOVERY_LIMIT_LOG, identifier_hash(payload.email))
            return ResendActivationResponse(detail=RESEND_DETAIL)

        # Прежние ссылки гасим, чтобы у письма всегда была ровно одна живая.
        db.execute(
            update(ActivationToken)
            .where(ActivationToken.user_id == user.id, ActivationToken.used_at.is_(None))
            .values(used_at=datetime.now(UTC))
        )
        token = issue_activation_token(db, user.id, kind="activation")
        db.commit()
        background_tasks.add_task(
            send_activation_email_task,
            to=user.email,
            full_name=user.full_name,
            token=token,
        )

    return ResendActivationResponse(detail=RESEND_DETAIL)
