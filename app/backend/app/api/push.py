"""Браузерные пуши: ручки кабинета.

Одна аудитория — авторизация по cookie сессии и **праву организации на решение
`push_notifications`** (`app/solutions.py::require_solution`).

Право проверяется после активации кабинета, а не вместо неё, и у отказа три
причины в контрактном порядке: неактивированный пользователь получает 403
про письмо активации; активированный без действующего тарифа организации —
403 «Пробный период закончился»; активированный с тарифом, но без права на
решение — 403 про магазин улучшений.

Предметная логика живёт в `app/notifications_push.py`, разговор с пуш-
сервисом браузера — в `app/push.py`. Здесь только HTTP: коды ответов и
преобразование строк очереди в заголовок и тело пуша.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notifications_push, push_events
from app import push as push_client
from app.config import get_settings
from app.db import get_db
from app.models.organization import OrganizationMember
from app.models.push import PushEventSetting, PushSubscription
from app.models.user import User
from app.schemas.push import (
    PUSH_NOT_CONFIGURED_DETAIL,
    PUSH_NOT_SUBSCRIBED_DETAIL,
    PUSH_NOTIFICATIONS_DISABLED_DETAIL,
    PushEmployeeResponse,
    PushEmployeeSettingsResponse,
    PushEventResponse,
    PushEventSettingResponse,
    PushEventSettingUpdateRequest,
    PushEventSettingUpdateResponse,
    PushStatusResponse,
    PushSubscriptionRequest,
    PushSubscriptionResponse,
    PushTestResponse,
)
from app.schemas.user import ErrorResponse
from app.solutions import (
    PUSH_NOTIFICATIONS,
    SOLUTION_REQUIRED_RESPONSES,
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
SolutionUser = Annotated[User, Depends(require_solution(PUSH_NOTIFICATIONS))]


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


def require_owner_solution_user(user: SolutionUser, db: DbSession) -> User:
    """Владелец организации с правом `push_notifications`.

    Порядок отказов: активация → тариф → право решения (`SolutionUser`) →
    роль владельца. Не-владелец получает 403 с текстом `Недостаточно прав`.
    """
    member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == user.active_organization_id,
            OrganizationMember.user_id == user.id,
            OrganizationMember.deactivated_at.is_(None),
        )
    )
    from app.role_permissions import is_owner_membership

    if member is None or not is_owner_membership(db, member):
        raise HTTPException(status.HTTP_403_FORBIDDEN, push_events.OWNER_REQUIRED_DETAIL)
    return user


OwnerSolutionUser = Annotated[User, Depends(require_owner_solution_user)]

OWNER_REQUIRED_RESPONSES: dict[int | str, dict[str, Any]] = {
    **SOLUTION_REQUIRED_RESPONSES,
    status.HTTP_403_FORBIDDEN: {
        "model": ErrorResponse,
        "description": (
            f"{SOLUTION_REQUIRED_RESPONSES[status.HTTP_403_FORBIDDEN]['description']}; "
            f"{push_events.OWNER_REQUIRED_DETAIL} — роль не владелец"
        ),
    },
}

SETTINGS_RESPONSES: dict[int | str, dict[str, Any]] = {
    **OWNER_REQUIRED_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": push_events.EMPLOYEE_NOT_FOUND_DETAIL,
    },
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": (
            f"{push_events.EVENT_NOT_FOUND_DETAIL}; "
            f"{push_events.EVENT_ROLE_MISMATCH_DETAIL}; "
            f"{push_events.INVALID_TIME_DETAIL}"
        ),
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
    delivery = notifications_push.queue_test_push(db, user)
    if delivery is None:
        raise HTTPException(status.HTTP_409_CONFLICT, PUSH_NOT_SUBSCRIBED_DETAIL)

    # Сразу пробуем доставить: пользователь ждёт ответа и хочет видеть, ушёл
    # пуш или нет. Доставляем только что поставленную тестовую доставку —
    # зависшие pending-строки пользователя эта кнопка не трогает.
    sub = db.get(PushSubscription, delivery.push_subscription_id)
    sent = False
    if sub is None or not sub.is_active:
        notifications_push.mark_failed(db, delivery.id, "subscription_inactive")
    elif push_client.send_push(
        endpoint=sub.endpoint,
        p256dh_key=sub.p256dh_key,
        auth_key=sub.auth_key,
        title=delivery.title,
        body=delivery.body,
    ):
        notifications_push.mark_sent(db, [delivery.id])
        sent = True
    else:
        notifications_push.mark_failed(db, delivery.id, "push_service_failed")
    db.commit()
    return PushTestResponse(queued=sent)


# --- Настройка push-событий сотрудников (только владелец) --------------------


def _organization_id(user: User) -> int:
    # `SolutionUser` уже отверг пользователя без организации и тарифа.
    assert user.active_organization_id is not None
    return user.active_organization_id


@router.get(
    "/employees",
    response_model=list[PushEmployeeResponse],
    summary="Активные сотрудники организации для настройки пушей",
    responses={**OWNER_REQUIRED_RESPONSES},
)
def read_push_employees(user: OwnerSolutionUser, db: DbSession) -> list[PushEmployeeResponse]:
    """Активные участники организации владельца, включая его самого."""
    return [
        PushEmployeeResponse(
            user_id=employee.id,
            full_name=employee.full_name,
            email=employee.email,
            role=role,
            is_subscribed=push_events.is_subscribed(db, employee.id),
        )
        for employee, role in push_events.organization_employees(db, _organization_id(user))
    ]


@router.get(
    "/events",
    response_model=list[PushEventResponse],
    summary="Каталог push-событий",
    responses={**OWNER_REQUIRED_RESPONSES},
)
def read_push_events(_user: OwnerSolutionUser) -> list[PushEventResponse]:
    """Фиксированный каталог событий в порядке постановки."""
    return [
        PushEventResponse(
            code=event.code,
            title=event.title,
            description=event.description,
            roles=list(event.roles),
        )
        for event in push_events.EVENTS
    ]


@router.get(
    "/settings",
    response_model=PushEmployeeSettingsResponse,
    summary="Настройки push-событий сотрудника",
    responses={**SETTINGS_RESPONSES},
)
def read_push_settings(
    user: OwnerSolutionUser,
    db: DbSession,
    employee_id: int,
) -> PushEmployeeSettingsResponse:
    """События роли сотрудника с его настройками; незаполненная пара — выкл., 09:00."""
    employee = push_events.active_employee(db, _organization_id(user), employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, push_events.EMPLOYEE_NOT_FOUND_DETAIL)
    employee_user, role = employee
    stored = {
        row.event_code: row
        for row in db.scalars(
            select(PushEventSetting).where(PushEventSetting.user_id == employee_user.id)
        )
    }
    events = []
    for event in push_events.events_for_role(role):
        row = stored.get(event.code)
        events.append(
            PushEventSettingResponse(
                event_code=event.code,
                title=event.title,
                description=event.description,
                is_enabled=bool(row.is_enabled) if row is not None else False,
                notify_time=(
                    row.notify_time
                    if row is not None and push_events.valid_notify_time(row.notify_time)
                    else push_events.DEFAULT_NOTIFY_TIME
                ),
            )
        )
    return PushEmployeeSettingsResponse(
        employee_id=employee_user.id,
        full_name=employee_user.full_name,
        role=role,
        is_subscribed=push_events.is_subscribed(db, employee_user.id),
        events=events,
    )


@router.put(
    "/settings/{employee_id}/{event_code}",
    response_model=PushEventSettingUpdateResponse,
    summary="Изменить настройку push-события сотрудника",
    responses={**SETTINGS_RESPONSES},
)
def update_push_setting(
    user: OwnerSolutionUser,
    db: DbSession,
    employee_id: int,
    event_code: str,
    payload: PushEventSettingUpdateRequest,
) -> PushEventSettingUpdateResponse:
    """Upsert строки настройки. Порядок отказов — часть контракта."""
    employee = push_events.active_employee(db, _organization_id(user), employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, push_events.EMPLOYEE_NOT_FOUND_DETAIL)
    employee_user, role = employee

    event = push_events.event_by_code(event_code)
    if event is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, push_events.EVENT_NOT_FOUND_DETAIL
        )
    if not push_events.event_for_role(event, role):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, push_events.EVENT_ROLE_MISMATCH_DETAIL
        )
    if not push_events.valid_notify_time(payload.notify_time):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, push_events.INVALID_TIME_DETAIL)

    row = db.scalar(
        select(PushEventSetting).where(
            PushEventSetting.user_id == employee_user.id,
            PushEventSetting.event_code == event_code,
        )
    )
    if row is None:
        row = PushEventSetting(
            user_id=employee_user.id,
            event_code=event_code,
            is_enabled=payload.is_enabled,
            notify_time=payload.notify_time,
        )
        db.add(row)
    else:
        row.is_enabled = payload.is_enabled
        row.notify_time = payload.notify_time
    db.commit()
    return PushEventSettingUpdateResponse(
        event_code=event_code,
        is_enabled=payload.is_enabled,
        notify_time=payload.notify_time,
    )
