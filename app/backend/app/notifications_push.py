"""Браузерные пуши: подписка и очередь доставки.

Здесь вся предметная логика пушей, без FastAPI и без HTTP — по образцу
`app/notifications.py`. Наружу модуль отдаёт готовые строки
`notification_deliveries`; как именно они уйдут в браузер, решает `app/push.py`.

Разделение намеренное: очередь и персональные правила — это состояние CRM, и
проверять их можно без сети. Отправка в пуш-сервис происходит отдельно,
из `app/push.py`.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app import push as push_client
from app.config import get_settings
from app.models.push import PUSH_TEST_KIND, PushSubscription, push_kind_title
from app.models.telegram import (
    DELIVERY_FAILED,
    DELIVERY_PENDING,
    DELIVERY_SENT,
    NotificationDelivery,
)
from app.models.user import User

# Сколько доставок отдаётся на обработку за один заход по умолчанию.
DEFAULT_FEED_LIMIT = 20

# Потолок длины текста ошибки: колонка `error` — `varchar(255)`.
MAX_ERROR_LENGTH = 255


def subscribe_push(
    db: Session,
    user: User,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
) -> PushSubscription:
    """Записать или обновить подписку пользователя на браузерные пуши.

    У пользователя не больше одной строки: повторная подписка обновляет ключи
    той же и отмечает её активной. Коммитит вызывающий.
    """
    sub = db.scalar(select(PushSubscription).where(PushSubscription.user_id == user.id))
    if sub is None:
        sub = PushSubscription(
            user_id=user.id,
            endpoint=endpoint,
            p256dh_key=p256dh,
            auth_key=auth,
            is_active=True,
        )
        db.add(sub)
    else:
        sub.endpoint = endpoint
        sub.p256dh_key = p256dh
        sub.auth_key = auth
        sub.is_active = True
    db.flush()
    return sub


def unsubscribe_push(db: Session, user: User) -> None:
    """Отписать пользователя от браузерных пушей.

    Строка не удаляется: помечается неактивной, чтобы история доставок осталась.
    Коммитит вызывающий.
    """
    sub = db.scalar(select(PushSubscription).where(PushSubscription.user_id == user.id))
    if sub is None or not sub.is_active:
        return
    sub.is_active = False
    db.flush()


def push_subscription(db: Session, user: User) -> PushSubscription | None:
    """Активная подписка пользователя на браузерные пуши."""
    return db.scalar(
        select(PushSubscription).where(
            PushSubscription.user_id == user.id,
            PushSubscription.is_active.is_(True),
        )
    )


def queue_test_push(db: Session, user: User) -> NotificationDelivery | None:
    """Поставить текущему пользователю тестовое пуш-сообщение.

    Это способ проверить цепочку «кабинет → подписка → пуш-сервис браузера»
    без настоящего события. Ключ с `uuid4` не уникален по смыслу, но повтор
    тестового сообщения не должен упираться в `UNIQUE (user_id, event_key)`.
    Пишет строку в сессию и делает `flush`, чтобы у неё был `id`; коммитит
    вызывающий.

    `None` — подписка не активна: доставлять некуда, либо пуши выключены
    флагом `PUSH_NOTIFICATIONS_ENABLED`.
    """
    if not get_settings().push_notifications_enabled:
        return None
    sub = push_subscription(db, user)
    if sub is None:
        return None

    event_key = f"{PUSH_TEST_KIND}:{uuid4()}"
    delivery = NotificationDelivery(
        user_id=user.id,
        chat_id=None,
        push_subscription_id=sub.id,
        kind=PUSH_TEST_KIND,
        event_key=event_key,
        title=push_kind_title(PUSH_TEST_KIND),
        body="Проверка связи: браузерные пуши из кабинета приходят.",
        status=DELIVERY_PENDING,
    )
    db.add(delivery)
    db.flush()
    return delivery


def pending_for_user(
    db: Session, user_id: int, limit: int = DEFAULT_FEED_LIMIT
) -> list[NotificationDelivery]:
    """Готовые к отправке доставки пользователя, самые старые первыми."""
    return list(
        db.scalars(
            select(NotificationDelivery)
            .where(
                NotificationDelivery.user_id == user_id,
                NotificationDelivery.status == DELIVERY_PENDING,
                NotificationDelivery.push_subscription_id.is_not(None),
            )
            .order_by(NotificationDelivery.id)
            .limit(limit)
        )
    )


def mark_sent(db: Session, ids: list[int]) -> None:
    """Пометить доставки отправленными. Коммитит вызывающий."""
    if not ids:
        return
    db.execute(
        update(NotificationDelivery)
        .where(NotificationDelivery.id.in_(ids))
        .values(status=DELIVERY_SENT, sent_at=func.now())
    )


def mark_failed(db: Session, delivery_id: int, error: str) -> None:
    """Пометить доставку неудачной, обрезав текст ошибки до длины колонки.

    Коммитит вызывающий: в цикле отправки частичный коммит сломал бы пометки
    остальных доставок порции.
    """
    db.execute(
        update(NotificationDelivery)
        .where(NotificationDelivery.id == delivery_id)
        .values(status=DELIVERY_FAILED, error=error[:MAX_ERROR_LENGTH])
    )


def send_pending_pushes(
    db: Session,
    *,
    limit: int = DEFAULT_FEED_LIMIT,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Отправить все pending-пуши пользователей, время которых пришло.

    Берёт порцию pending-доставок с привязанной подпиской и без будущего
    `scheduled_at`, шлёт каждую через `app/push.send_push` и помечает `sent`
    или `failed`. Возвращает `(отправлено, неудачно)`. Коммитит внутри себя.
    """
    settings = get_settings()
    if not settings.push_notifications_enabled:
        return 0, 0

    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)

    sent = 0
    failed = 0
    sent_ids: list[int] = []

    for row in db.scalars(
        select(NotificationDelivery)
        .where(
            NotificationDelivery.status == DELIVERY_PENDING,
            NotificationDelivery.push_subscription_id.is_not(None),
            or_(
                NotificationDelivery.scheduled_at.is_(None),
                NotificationDelivery.scheduled_at <= moment,
            ),
        )
        .order_by(NotificationDelivery.id)
        .limit(limit)
    ):
        sub = db.get(PushSubscription, row.push_subscription_id)
        if sub is None or not sub.is_active:
            mark_failed(db, row.id, "subscription_inactive")
            failed += 1
            continue

        ok = push_client.send_push(
            endpoint=sub.endpoint,
            p256dh_key=sub.p256dh_key,
            auth_key=sub.auth_key,
            title=row.title,
            body=row.body,
            settings=settings,
        )
        if ok:
            sent_ids.append(row.id)
            sent += 1
        else:
            mark_failed(db, row.id, "push_service_failed")
            failed += 1

    mark_sent(db, sent_ids)
    db.commit()
    return sent, failed
