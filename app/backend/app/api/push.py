"""Браузерные пуши: ручки кабинета.

Одна аудитория — авторизация по cookie сессии и **праву организации на решение
`telegram_notifications`** (`app/solutions.py::require_solution`).

Право проверяется после активации кабинета, а не вместо неё, и у отказа три
причины в контрактном порядке: неактивированный пользователь получает 403
про письмо активации; активированный без действующего тарифа организации —
403 «Пробный период закончился»; активированный с тарифом, но без права на
решение — 403 про магазин улучшений.

Предметная логика живёт в `app/notifications_push.py`, разговор с пуш-
сервисом браузера — в `app/push.py`. Здесь только HTTP: коды ответов и
преобразование строк очереди в заголовок и тело пуша.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app import notifications_push
from app import push as push_client
from app.config import get_settings
from app.db import get_db
from app.models.push import PushSubscription
from app.models.user import User
from app.schemas.push import (
    PUSH_NOT_CONFIGURED_DETAIL,
    PUSH_NOT_SUBSCRIBED_DETAIL,
    PUSH_NOTIFICATIONS_DISABLED_DETAIL,
    PushStatusResponse,
    PushSubscriptionRequest,
    PushSubscriptionResponse,
    PushTestResponse,
)
from app.schemas.user import ErrorResponse
from app.solutions import (
    SOLUTION_REQUIRED_RESPONSES,
    TELEGRAM_NOTIFICATIONS,
    require_solution,
)

router = APIRouter(
    prefix="/push",
    tags=["push"],
    responses={
        401: {"model": ErrorResponse, "description": "Требуется cookie сессии"},
    },
)

DbSession = Annotated[Session, Depends(get_db)]

# Пользователь кабинета с действующим правом на уведомления. Ручки платной
# функции стоят на этой зависимости, а не на `ActiveUser`: без права ни
# настроек, ни тестового пуша быть не должно.
SolutionUser = Annotated[User, Depends(require_solution(TELEGRAM_NOTIFICATIONS))]


def require_push_enabled() -> None:
    """503, пока пуши выключены флагом окружения.

    Вызывается в теле ручки, то есть после зависимостей авторизации: отказ
    «выключено» не должен подменять 401 или 403 — порядок проверок часть
    контракта.
    """
    if not get_settings().push_notifications_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, PUSH_NOTIFICATIONS_DISABLED_DETAIL)


def require_push_configured() -> None:
    """503, если пуши включены, но ключи VAPID не заданы.

    Без пары ключей подписка и отправка заведомо не работают; отвечаем сразу
    понятной причиной, а не ошибкой внешнего пуш-сервиса.
    """
    settings = get_settings()
    if not settings.vapid_public_key.strip() or not settings.vapid_private_key.strip():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, PUSH_NOT_CONFIGURED_DETAIL)


NOT_CONFIGURED_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": ErrorResponse,
        "description": PUSH_NOT_CONFIGURED_DETAIL,
    },
}

NOT_SUBSCRIBED_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": PUSH_NOT_SUBSCRIBED_DETAIL,
    },
}


@router.get(
    "/status",
    response_model=PushStatusResponse,
    summary="Состояние подписки на браузерные пуши",
    responses={**SOLUTION_REQUIRED_RESPONSES},
)
def read_status(user: SolutionUser, db: DbSession) -> PushStatusResponse:
    """Подписан ли пользователь на браузерные пуши — для карточки кабинета."""
    sub = notifications_push.push_subscription(db, user)
    return PushStatusResponse(subscribed=sub is not None)


@router.post(
    "/subscribe",
    response_model=PushSubscriptionResponse,
    summary="Подписаться на браузерные пуши",
    responses={
        **SOLUTION_REQUIRED_RESPONSES,
        **NOT_CONFIGURED_RESPONSES,
    },
)
def subscribe(
    user: SolutionUser,
    db: DbSession,
    payload: PushSubscriptionRequest,
) -> PushSubscriptionResponse:
    """Сохранить подписку пользователя на браузерные пуши.

    Фронт присылает `endpoint`, `p256dh` и `auth`, полученные из
    `PushManager.subscribe`. Повторная подписка обновляет ту же строку.
    """
    require_push_enabled()
    require_push_configured()
    notifications_push.subscribe_push(
        db,
        user,
        endpoint=payload.endpoint,
        p256dh=payload.p256dh,
        auth=payload.auth,
    )
    db.commit()
    return PushSubscriptionResponse(subscribed=True)


@router.post(
    "/unsubscribe",
    response_model=PushSubscriptionResponse,
    summary="Отписаться от браузерных пушей",
    responses={**SOLUTION_REQUIRED_RESPONSES},
)
def unsubscribe(user: SolutionUser, db: DbSession) -> PushSubscriptionResponse:
    """Отписка помечает подписку неактивной: пуши человеку больше не уходят."""
    notifications_push.unsubscribe_push(db, user)
    db.commit()
    return PushSubscriptionResponse(subscribed=False)


@router.post(
    "/test-message",
    response_model=PushTestResponse,
    summary="Прислать тестовое пуш-уведомление",
    responses={
        **SOLUTION_REQUIRED_RESPONSES,
        **NOT_SUBSCRIBED_RESPONSES,
        **NOT_CONFIGURED_RESPONSES,
    },
)
def send_test_push(user: SolutionUser, db: DbSession) -> PushTestResponse:
    """Проверить цепочку: подписка → очередь → пуш-сервис браузера."""
    require_push_enabled()
    require_push_configured()
    if not notifications_push.queue_test_push(db, user):
        raise HTTPException(status.HTTP_409_CONFLICT, PUSH_NOT_SUBSCRIBED_DETAIL)
    db.commit()

    # Сразу пробуем доставить: пользователь ждёт ответа и хочет видеть, ушёл
    # пуш или нет. Доставляем только что поставили порцию pending для этого
    # пользователя.
    deliveries = notifications_push.pending_for_user(db, user.id)
    sent = 0
    failed = 0
    for row in deliveries:
        sub = db.get(PushSubscription, row.push_subscription_id)
        if sub is None or not sub.is_active:
            notifications_push.mark_failed(db, row.id, "subscription_inactive")
            failed += 1
            continue
        ok = push_client.send_push(
            endpoint=sub.endpoint,
            p256dh_key=sub.p256dh_key,
            auth_key=sub.auth_key,
            title=row.title,
            body=row.body,
        )
        if ok:
            notifications_push.mark_sent(db, [row.id])
            sent += 1
        else:
            notifications_push.mark_failed(db, row.id, "push_service_failed")
            failed += 1
    db.commit()
    return PushTestResponse(queued=sent > 0)
