"""Браузерные пуши: клиент Web Push, очередь доставки и ручки кабинета.

Сети нет: `pywebpush.webpush` подменяется в тестах клиента, а в ручках —
`app.push.send_push`. Настройки ручек выставляются в окружении, кеш настроек
сбрасывается до и после теста.
"""

import json
import logging
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
import requests
from fastapi.testclient import TestClient
from pywebpush import WebPushException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notifications_push
from app import push as push_module
from app.config import Settings, get_settings
from app.models.organization import OrganizationMember
from app.models.push import PUSH_TEST_KIND, PushEventSetting, PushSubscription
from app.models.telegram import NotificationDelivery, TelegramLink
from app.models.user import User
from app.push import DEFAULT_PUSH_NOTIFICATION_PREFIX
from app.schemas.push import (
    PUSH_NOT_CONFIGURED_DETAIL,
    PUSH_NOT_SUBSCRIBED_DETAIL,
    PUSH_NOTIFICATIONS_DISABLED_DETAIL,
)
from app.solutions import SOLUTION_REQUIRED_DETAIL
from tests.conftest import (
    create_user,
    give_solution,
    give_tariff,
    login,
    organizations_for,
    sign_in,
)

ENDPOINT = "https://push.example.test/send/abc"
P256DH = "p256dh-key"
AUTH = "auth-key"
VAPID_PUBLIC = "unit-test-public-key"
VAPID_PRIVATE = "unit-test-private-key"
VAPID_SUBJECT = "mailto:push@example.test"
TEST_TITLE = "Тестовое уведомление"
TEST_BODY = "Проверка связи: браузерные пуши из кабинета приходят."

SUBSCRIBE_BODY = {"endpoint": ENDPOINT, "p256dh": P256DH, "auth": AUTH}


def make_settings(
    *,
    enabled: bool = True,
    public_key: str = VAPID_PUBLIC,
    private_key: str = VAPID_PRIVATE,
    prefix: str = DEFAULT_PUSH_NOTIFICATION_PREFIX,
) -> Settings:
    """Настройки пушей с явными значениями: окружение машины не участвует."""
    return Settings(
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="unit-test-secret-value-0123456789",
        push_notifications_enabled=enabled,
        vapid_public_key=public_key,
        vapid_private_key=private_key,
        vapid_subject=VAPID_SUBJECT,
        push_notification_prefix=prefix,
    )


@pytest.fixture
def push_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Включённые и настроенные пуши для ручек кабинета."""
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setenv("VAPID_PUBLIC_KEY", VAPID_PUBLIC)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", VAPID_PRIVATE)
    monkeypatch.setenv("VAPID_SUBJECT", VAPID_SUBJECT)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


@pytest.fixture
def push_disabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Выключенные пуши, но ключи на месте: проверяем именно флаг."""
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "false")
    monkeypatch.setenv("VAPID_PUBLIC_KEY", VAPID_PUBLIC)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", VAPID_PRIVATE)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def cabinet_user(
    client: TestClient,
    db_session: Session,
    *,
    email: str = "worker@example.com",
    with_solution: bool = True,
    with_tariff: bool = True,
) -> User:
    """Пользователь кабинета с правом на решение `push_notifications`."""
    user = sign_in(client, db_session, email=email)
    organization, _ = organizations_for(db_session, user)
    if with_solution:
        give_solution(db_session, organization)
    elif with_tariff:
        give_tariff(db_session, organization)
    return user


def api_routes() -> tuple[tuple[str, str, dict[str, str] | None], ...]:
    return (
        ("GET", "/api/push/status", None),
        ("POST", "/api/push/subscribe", SUBSCRIBE_BODY),
        ("POST", "/api/push/unsubscribe", None),
        ("POST", "/api/push/test-message", None),
    )


def settings_routes(employee_id: int = 1) -> tuple[tuple[str, str, dict[str, object] | None], ...]:
    return (
        ("GET", "/api/push/employees", None),
        ("GET", "/api/push/events", None),
        ("GET", f"/api/push/settings?employee_id={employee_id}", None),
        (
            "PUT",
            f"/api/push/settings/{employee_id}/owner_invoice_issued_or_paid",
            {"is_enabled": True, "notify_time": "09:00"},
        ),
    )


def add_employee(
    db_session: Session,
    organization_id: int,
    *,
    email: str,
    full_name: str,
    role: str,
    is_active: bool = True,
) -> User:
    user = create_user(db_session, email=email, full_name=full_name, is_active=is_active)
    db_session.add(OrganizationMember(organization_id=organization_id, user_id=user.id, role=role))
    user.active_organization_id = organization_id
    db_session.commit()
    db_session.refresh(user)
    return user


# --- Клиент Web Push -------------------------------------------------------


def test_send_push_is_skipped_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

    sent = push_module.send_push(
        endpoint=ENDPOINT,
        p256dh_key=P256DH,
        auth_key=AUTH,
        title="Заголовок",
        body="Текст",
        settings=make_settings(enabled=False),
    )

    assert sent is False
    assert calls == []


def test_send_push_passes_vapid_claims_and_json_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

    sent = push_module.send_push(
        endpoint=ENDPOINT,
        p256dh_key=P256DH,
        auth_key=AUTH,
        title=TEST_TITLE,
        body=TEST_BODY,
        settings=make_settings(),
    )

    assert sent is True
    assert len(calls) == 1
    call = calls[0]
    assert call["subscription_info"] == {
        "endpoint": ENDPOINT,
        "keys": {"p256dh": P256DH, "auth": AUTH},
    }
    assert call["vapid_private_key"] == VAPID_PRIVATE
    assert call["vapid_claims"] == {"sub": VAPID_SUBJECT}
    assert call["ttl"] == push_module.PUSH_TTL_SECONDS
    # Короткое `body` доставки в пуш не попадает: тело — название события с точкой.
    assert json.loads(str(call["data"])) == {
        "title": DEFAULT_PUSH_NOTIFICATION_PREFIX,
        "body": f"{TEST_TITLE}.",
    }


def test_send_push_formats_event_payload_for_owner_invoice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

    sent = push_module.send_push(
        endpoint=ENDPOINT,
        p256dh_key=P256DH,
        auth_key=AUTH,
        title="Счёт организации выставлен или оплачен",
        body="Счёт выставлен или оплачен",
        settings=make_settings(),
    )

    assert sent is True
    assert json.loads(str(calls[0]["data"])) == {
        "title": DEFAULT_PUSH_NOTIFICATION_PREFIX,
        "body": "Счёт организации выставлен или оплачен.",
    }


def test_send_push_uses_prefix_from_settings_and_trims_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

    sent = push_module.send_push(
        endpoint=ENDPOINT,
        p256dh_key=P256DH,
        auth_key=AUTH,
        title="Все отчёты готовы",
        body="Все отчёты за сегодня подтверждены",
        settings=make_settings(prefix="  Новости Домового  "),
    )

    assert sent is True
    assert json.loads(str(calls[0]["data"])) == {
        "title": "Новости Домового",
        "body": "Все отчёты готовы.",
    }


@pytest.mark.parametrize("prefix", ["", "   ", "\t\n"])
def test_send_push_blank_prefix_falls_back_to_default(
    monkeypatch: pytest.MonkeyPatch,
    prefix: str,
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

    sent = push_module.send_push(
        endpoint=ENDPOINT,
        p256dh_key=P256DH,
        auth_key=AUTH,
        title=TEST_TITLE,
        body=TEST_BODY,
        settings=make_settings(prefix=prefix),
    )

    assert sent is True
    payload = json.loads(str(calls[0]["data"]))
    assert payload["title"] == DEFAULT_PUSH_NOTIFICATION_PREFIX


def test_send_push_reads_prefix_from_environment(
    monkeypatch: pytest.MonkeyPatch,
    push_env: None,
) -> None:
    monkeypatch.setenv("PUSH_NOTIFICATION_PREFIX", "Уведомления Домового")
    get_settings.cache_clear()
    try:
        calls: list[dict[str, object]] = []
        monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

        sent = push_module.send_push(
            endpoint=ENDPOINT,
            p256dh_key=P256DH,
            auth_key=AUTH,
            title=TEST_TITLE,
            body=TEST_BODY,
            settings=get_settings(),
        )

        assert sent is True
        assert json.loads(str(calls[0]["data"]))["title"] == "Уведомления Домового"
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("env_prefix", ["", "   "])
def test_send_push_blank_environment_prefix_falls_back_to_default(
    monkeypatch: pytest.MonkeyPatch,
    push_env: None,
    env_prefix: str,
) -> None:
    monkeypatch.setenv("PUSH_NOTIFICATION_PREFIX", env_prefix)
    get_settings.cache_clear()
    try:
        calls: list[dict[str, object]] = []
        monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

        sent = push_module.send_push(
            endpoint=ENDPOINT,
            p256dh_key=P256DH,
            auth_key=AUTH,
            title=TEST_TITLE,
            body=TEST_BODY,
            settings=get_settings(),
        )

        assert sent is True
        assert json.loads(str(calls[0]["data"]))["title"] == DEFAULT_PUSH_NOTIFICATION_PREFIX
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "title",
    [
        "Счёт организации выставлен или оплачен.",
        "Все отчёты готовы!",
        "План заездов на сегодня и завтра?",
        "Пробный период закончился…",
    ],
)
def test_send_push_keeps_existing_terminal_punctuation(
    monkeypatch: pytest.MonkeyPatch,
    title: str,
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

    sent = push_module.send_push(
        endpoint=ENDPOINT,
        p256dh_key=P256DH,
        auth_key=AUTH,
        title=title,
        body="Пояснение",
        settings=make_settings(),
    )

    assert sent is True
    assert json.loads(str(calls[0]["data"]))["body"] == title


def test_send_push_swallows_service_rejection_and_keeps_secrets_out_of_log(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def reject(**kwargs: object) -> None:
        raise WebPushException("boom", response=SimpleNamespace(status_code=410))

    monkeypatch.setattr(push_module, "webpush", reject)

    with caplog.at_level(logging.ERROR, logger="app.push"):
        sent = push_module.send_push(
            endpoint=ENDPOINT,
            p256dh_key=P256DH,
            auth_key=AUTH,
            title="Заголовок",
            body="Текст",
            settings=make_settings(),
        )

    assert sent is False
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert ENDPOINT not in logged
    assert VAPID_PRIVATE not in logged
    assert "код 410" in logged


def test_send_push_swallows_network_error_without_leaking_endpoint(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def unavailable(**kwargs: object) -> None:
        raise requests.ConnectionError(f"failed for {ENDPOINT}")

    monkeypatch.setattr(push_module, "webpush", unavailable)

    with caplog.at_level(logging.ERROR, logger="app.push"):
        sent = push_module.send_push(
            endpoint=ENDPOINT,
            p256dh_key=P256DH,
            auth_key=AUTH,
            title="Заголовок",
            body="Текст",
            settings=make_settings(),
        )

    assert sent is False
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert ENDPOINT not in logged
    assert "ConnectionError" in logged


# --- Подписка и очередь ----------------------------------------------------


def test_subscribe_keeps_one_row_and_reactivates_it(db_session: Session) -> None:
    user = create_user(db_session)

    first = notifications_push.subscribe_push(
        db_session, user, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH
    )
    db_session.commit()
    assert first.is_active is True
    assert notifications_push.push_subscription(db_session, user) is not None

    notifications_push.unsubscribe_push(db_session, user)
    db_session.commit()
    assert notifications_push.push_subscription(db_session, user) is None
    stored = db_session.scalar(select(PushSubscription))
    assert stored is not None and stored.is_active is False

    second = notifications_push.subscribe_push(
        db_session,
        user,
        endpoint="https://push.example.test/send/new",
        p256dh="new-p256dh",
        auth="new-auth",
    )
    db_session.commit()

    rows = list(db_session.scalars(select(PushSubscription)))
    assert len(rows) == 1
    assert second.id == first.id
    assert rows[0].endpoint == "https://push.example.test/send/new"
    assert rows[0].p256dh_key == "new-p256dh"
    assert rows[0].auth_key == "new-auth"
    assert rows[0].is_active is True


def test_unsubscribe_without_subscription_is_a_no_op(db_session: Session) -> None:
    user = create_user(db_session)

    notifications_push.unsubscribe_push(db_session, user)
    db_session.commit()

    assert not list(db_session.scalars(select(PushSubscription)))


def test_queue_test_push_requires_enabled_flag_and_active_subscription(
    db_session: Session,
    push_env: None,
) -> None:
    user = create_user(db_session)
    assert notifications_push.queue_test_push(db_session, user) is None
    assert not list(db_session.scalars(select(NotificationDelivery)))

    notifications_push.subscribe_push(db_session, user, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH)
    db_session.commit()
    first_queued = notifications_push.queue_test_push(db_session, user)
    second_queued = notifications_push.queue_test_push(db_session, user)
    assert first_queued is not None
    assert second_queued is not None
    assert first_queued.id != second_queued.id
    db_session.commit()

    deliveries = list(db_session.scalars(select(NotificationDelivery)))
    assert len(deliveries) == 2
    assert len({row.event_key for row in deliveries}) == 2
    first = deliveries[0]
    assert first.kind == PUSH_TEST_KIND
    assert first.event_key.startswith(f"{PUSH_TEST_KIND}:")
    assert first.chat_id is None
    assert first.push_subscription_id is not None
    assert first.title == TEST_TITLE
    assert first.body == TEST_BODY
    assert first.status == "pending"


def test_pending_for_user_returns_only_pending_push_deliveries(
    db_session: Session,
) -> None:
    user = create_user(db_session)
    other = create_user(db_session, email="other@example.com")
    subscription = notifications_push.subscribe_push(
        db_session, user, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH
    )
    other_subscription = notifications_push.subscribe_push(
        db_session, other, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH
    )
    db_session.commit()

    push_pending = NotificationDelivery(
        user_id=user.id,
        chat_id=None,
        push_subscription_id=subscription.id,
        kind=PUSH_TEST_KIND,
        event_key="push_test:1",
        title=TEST_TITLE,
        body=TEST_BODY,
        status="pending",
    )
    push_sent = NotificationDelivery(
        user_id=user.id,
        chat_id=None,
        push_subscription_id=subscription.id,
        kind=PUSH_TEST_KIND,
        event_key="push_test:2",
        title=TEST_TITLE,
        body=TEST_BODY,
        status="sent",
    )
    telegram_pending = NotificationDelivery(
        user_id=user.id,
        chat_id="100500",
        push_subscription_id=None,
        kind="telegram_test",
        event_key="telegram_test:1",
        title="Telegram",
        body="Текст",
        status="pending",
    )
    other_pending = NotificationDelivery(
        user_id=other.id,
        chat_id=None,
        push_subscription_id=other_subscription.id,
        kind=PUSH_TEST_KIND,
        event_key="push_test:3",
        title=TEST_TITLE,
        body=TEST_BODY,
        status="pending",
    )
    db_session.add_all([push_pending, push_sent, telegram_pending, other_pending])
    db_session.commit()

    pending = notifications_push.pending_for_user(db_session, user.id)
    assert [row.id for row in pending] == [push_pending.id]


def test_send_pending_pushes_marks_each_delivery_sent_or_failed(
    db_session: Session,
    push_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = create_user(db_session)
    inactive_user = create_user(db_session, email="inactive@example.com")
    subscription = notifications_push.subscribe_push(
        db_session, user, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH
    )
    inactive_subscription = notifications_push.subscribe_push(
        db_session, inactive_user, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH
    )
    notifications_push.unsubscribe_push(db_session, inactive_user)
    db_session.commit()

    first = NotificationDelivery(
        user_id=user.id,
        chat_id=None,
        push_subscription_id=subscription.id,
        kind=PUSH_TEST_KIND,
        event_key="push_test:1",
        title="Первый",
        body="Текст 1",
        status="pending",
    )
    second = NotificationDelivery(
        user_id=user.id,
        chat_id=None,
        push_subscription_id=subscription.id,
        kind=PUSH_TEST_KIND,
        event_key="push_test:2",
        title="Второй",
        body="Текст 2",
        status="pending",
    )
    inactive = NotificationDelivery(
        user_id=inactive_user.id,
        chat_id=None,
        push_subscription_id=inactive_subscription.id,
        kind=PUSH_TEST_KIND,
        event_key="push_test:3",
        title="Неактивный",
        body="Текст 3",
        status="pending",
    )
    db_session.add_all([first, second, inactive])
    db_session.commit()

    calls: list[dict[str, object]] = []

    def fake_send_push(**kwargs: object) -> bool:
        calls.append(kwargs)
        return True

    monkeypatch.setattr(notifications_push.push_client, "send_push", fake_send_push)

    sent, failed = notifications_push.send_pending_pushes(db_session)

    assert (sent, failed) == (2, 1)
    assert [call["title"] for call in calls] == ["Первый", "Второй"]
    assert calls[0] == {
        "endpoint": ENDPOINT,
        "p256dh_key": P256DH,
        "auth_key": AUTH,
        "title": "Первый",
        "body": "Текст 1",
        "settings": get_settings(),
    }
    db_session.expire_all()
    first_row = db_session.get(NotificationDelivery, first.id)
    second_row = db_session.get(NotificationDelivery, second.id)
    inactive_row = db_session.get(NotificationDelivery, inactive.id)
    assert first_row is not None and first_row.status == "sent"
    assert first_row.sent_at is not None
    assert second_row is not None and second_row.status == "sent"
    assert inactive_row is not None
    assert inactive_row.status == "failed"
    assert inactive_row.error == "subscription_inactive"


def test_send_pending_pushes_marks_service_failure_and_honors_disabled(
    db_session: Session,
    push_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = create_user(db_session)
    subscription = notifications_push.subscribe_push(
        db_session, user, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH
    )
    db_session.commit()
    delivery = NotificationDelivery(
        user_id=user.id,
        chat_id=None,
        push_subscription_id=subscription.id,
        kind=PUSH_TEST_KIND,
        event_key="push_test:1",
        title=TEST_TITLE,
        body=TEST_BODY,
        status="pending",
    )
    db_session.add(delivery)
    db_session.commit()

    monkeypatch.setattr(notifications_push.push_client, "send_push", lambda **kwargs: False)
    sent, failed = notifications_push.send_pending_pushes(db_session)
    assert (sent, failed) == (0, 1)
    db_session.refresh(delivery)
    assert delivery.status == "failed"
    assert delivery.error == "push_service_failed"

    # Выключенный флаг не должен даже пытаться слать: строка остаётся pending.
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "false")
    get_settings.cache_clear()
    try:
        second = NotificationDelivery(
            user_id=user.id,
            chat_id=None,
            push_subscription_id=subscription.id,
            kind=PUSH_TEST_KIND,
            event_key="push_test:2",
            title=TEST_TITLE,
            body=TEST_BODY,
            status="pending",
        )
        db_session.add(second)
        db_session.commit()
        assert notifications_push.send_pending_pushes(db_session) == (0, 0)
        db_session.refresh(second)
        assert second.status == "pending"
    finally:
        get_settings.cache_clear()


# --- Ручки кабинета --------------------------------------------------------


def test_every_route_requires_authentication(client: TestClient) -> None:
    for method, path, body in api_routes():
        response = client.request(method, path, json=body)
        assert response.status_code == 401, f"{method} {path}: {response.status_code}"


def test_every_route_requires_the_solution(
    client: TestClient,
    db_session: Session,
    push_env: None,
) -> None:
    cabinet_user(client, db_session, with_solution=False)

    for method, path, body in api_routes():
        response = client.request(method, path, json=body)
        assert response.status_code == 403, f"{method} {path}: {response.status_code}"
        assert response.json()["detail"] == SOLUTION_REQUIRED_DETAIL


def test_disabled_flag_closes_subscribe_and_test_message(
    client: TestClient,
    db_session: Session,
    push_disabled: None,
) -> None:
    cabinet_user(client, db_session)
    detail = {"detail": PUSH_NOTIFICATIONS_DISABLED_DETAIL}

    status = client.get("/api/push/status")
    assert status.status_code == 200
    assert status.json() == {"subscribed": False}

    subscribe = client.post("/api/push/subscribe", json=SUBSCRIBE_BODY)
    assert (subscribe.status_code, subscribe.json()) == (503, detail)
    test_message = client.post("/api/push/test-message")
    assert (test_message.status_code, test_message.json()) == (503, detail)

    unsubscribe = client.post("/api/push/unsubscribe")
    assert unsubscribe.status_code == 200
    assert unsubscribe.json() == {"subscribed": False}
    assert not list(db_session.scalars(select(PushSubscription)))
    assert not list(db_session.scalars(select(NotificationDelivery)))


def test_disabled_flag_keeps_authorization_first(
    client: TestClient,
    db_session: Session,
    push_disabled: None,
) -> None:
    assert client.get("/api/push/status").status_code == 401
    cabinet_user(client, db_session, with_solution=False)
    assert client.post("/api/push/subscribe", json=SUBSCRIBE_BODY).status_code == 403


def test_enabled_without_vapid_keys_answers_not_configured(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setenv("VAPID_PUBLIC_KEY", "")
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "")
    get_settings.cache_clear()
    try:
        cabinet_user(client, db_session)
        detail = {"detail": PUSH_NOT_CONFIGURED_DETAIL}
        subscribe = client.post("/api/push/subscribe", json=SUBSCRIBE_BODY)
        assert (subscribe.status_code, subscribe.json()) == (503, detail)
        test_message = client.post("/api/push/test-message")
        assert (test_message.status_code, test_message.json()) == (503, detail)
        assert not list(db_session.scalars(select(PushSubscription)))
    finally:
        get_settings.cache_clear()


def test_subscribe_status_unsubscribe_and_test_message_flow(
    client: TestClient,
    db_session: Session,
    push_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = cabinet_user(client, db_session)
    calls: list[dict[str, object]] = []

    def fake_send_push(**kwargs: object) -> bool:
        calls.append(kwargs)
        return True

    monkeypatch.setattr(push_module, "send_push", fake_send_push)

    assert client.get("/api/push/status").json() == {"subscribed": False}

    subscribed = client.post("/api/push/subscribe", json=SUBSCRIBE_BODY)
    assert subscribed.status_code == 200
    assert subscribed.json() == {"subscribed": True}
    subscription = db_session.scalar(select(PushSubscription))
    assert subscription is not None
    assert subscription.user_id == user.id
    assert subscription.endpoint == ENDPOINT
    assert subscription.p256dh_key == P256DH
    assert subscription.auth_key == AUTH
    assert subscription.is_active is True

    assert client.get("/api/push/status").json() == {"subscribed": True}

    # Повторная подписка обновляет ту же строку, а не заводит вторую.
    updated = client.post(
        "/api/push/subscribe",
        json={"endpoint": "https://push.example.test/send/new", "p256dh": "new", "auth": "new"},
    )
    assert updated.status_code == 200
    db_session.expire_all()
    rows = list(db_session.scalars(select(PushSubscription)))
    assert len(rows) == 1
    assert rows[0].endpoint == "https://push.example.test/send/new"

    test_message = client.post("/api/push/test-message")
    assert test_message.status_code == 200
    assert test_message.json() == {"queued": True}
    assert len(calls) == 1
    assert calls[0]["endpoint"] == "https://push.example.test/send/new"
    assert calls[0]["p256dh_key"] == "new"
    assert calls[0]["auth_key"] == "new"
    assert calls[0]["title"] == TEST_TITLE
    assert calls[0]["body"] == TEST_BODY

    db_session.expire_all()
    delivery = db_session.scalar(select(NotificationDelivery))
    assert delivery is not None
    assert delivery.kind == PUSH_TEST_KIND
    assert delivery.status == "sent"
    assert delivery.chat_id is None
    assert delivery.push_subscription_id == rows[0].id
    assert delivery.title == TEST_TITLE
    assert delivery.body == TEST_BODY

    unsubscribed = client.post("/api/push/unsubscribe")
    assert unsubscribed.status_code == 200
    assert unsubscribed.json() == {"subscribed": False}
    assert client.get("/api/push/status").json() == {"subscribed": False}
    db_session.expire_all()
    row = db_session.scalar(select(PushSubscription))
    assert row is not None and row.is_active is False

    no_subscription = client.post("/api/push/test-message")
    assert no_subscription.status_code == 409
    assert no_subscription.json() == {"detail": PUSH_NOT_SUBSCRIBED_DETAIL}


def test_test_message_push_payload_has_prefix_and_event_title(
    client: TestClient,
    db_session: Session,
    push_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PUSH_NOTIFICATION_PREFIX", DEFAULT_PUSH_NOTIFICATION_PREFIX)
    get_settings.cache_clear()
    cabinet_user(client, db_session)
    assert client.post("/api/push/subscribe", json=SUBSCRIBE_BODY).status_code == 200
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(push_module, "webpush", lambda **kwargs: calls.append(kwargs))

    response = client.post("/api/push/test-message")

    assert response.status_code == 200
    assert response.json() == {"queued": True}
    assert len(calls) == 1
    assert json.loads(str(calls[0]["data"])) == {
        "title": DEFAULT_PUSH_NOTIFICATION_PREFIX,
        "body": f"{TEST_TITLE}.",
    }
    # Короткое тело доставки в пуш не попадает.
    assert TEST_BODY not in str(calls[0]["data"])


def test_test_message_reports_failed_delivery(
    client: TestClient,
    db_session: Session,
    push_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cabinet_user(client, db_session)
    assert client.post("/api/push/subscribe", json=SUBSCRIBE_BODY).status_code == 200
    monkeypatch.setattr(push_module, "send_push", lambda **kwargs: False)

    response = client.post("/api/push/test-message")

    assert response.status_code == 200
    assert response.json() == {"queued": False}
    db_session.expire_all()
    delivery = db_session.scalar(select(NotificationDelivery))
    assert delivery is not None
    assert delivery.status == "failed"
    assert delivery.error == "push_service_failed"
    # Telegram-механика не задействована: строка без chat_id и правила.
    assert delivery.chat_id is None
    assert delivery.rule_id is None


@pytest.mark.parametrize(
    "payload",
    [
        {"endpoint": "http://api:8000/api/health", "p256dh": "x", "auth": "y"},
        {"endpoint": "https:///no-host", "p256dh": "x", "auth": "y"},
        {"endpoint": "not-a-url", "p256dh": "x", "auth": "y"},
        {"endpoint": "https://user:pass@push.example.test/send/1", "p256dh": "x", "auth": "y"},
        {"endpoint": ENDPOINT, "p256dh": "k" * 513, "auth": AUTH},
        {"endpoint": ENDPOINT, "p256dh": P256DH, "auth": "k" * 513},
    ],
)
def test_subscribe_rejects_non_https_endpoint_and_oversized_keys(
    client: TestClient,
    db_session: Session,
    push_env: None,
    payload: dict[str, str],
) -> None:
    cabinet_user(client, db_session)

    response = client.post("/api/push/subscribe", json=payload)

    assert response.status_code == 422
    assert not list(db_session.scalars(select(PushSubscription)))


def test_test_message_sends_only_the_newly_queued_delivery(
    client: TestClient,
    db_session: Session,
    push_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = cabinet_user(client, db_session)
    subscription = notifications_push.subscribe_push(
        db_session, user, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH
    )
    stuck = NotificationDelivery(
        user_id=user.id,
        chat_id=None,
        push_subscription_id=subscription.id,
        kind=PUSH_TEST_KIND,
        event_key="push_test:stuck",
        title="Зависший",
        body="Старая доставка",
        status="pending",
    )
    db_session.add(stuck)
    db_session.commit()

    calls: list[dict[str, object]] = []
    monkeypatch.setattr(push_module, "send_push", lambda **kwargs: calls.append(kwargs) or True)

    response = client.post("/api/push/test-message")

    assert response.status_code == 200
    assert response.json() == {"queued": True}
    assert [call["body"] for call in calls] == [TEST_BODY]
    db_session.expire_all()
    stuck_row = db_session.get(NotificationDelivery, stuck.id)
    assert stuck_row is not None and stuck_row.status == "pending"


def test_telegram_delivery_keeps_chat_id_required_for_telegram_links(
    db_session: Session,
) -> None:
    """Telegram-ссылка и доставка с chat_id работают как раньше."""
    user = create_user(db_session)
    link = TelegramLink(user_id=user.id, chat_id="100500", username="ivan")
    db_session.add(link)
    db_session.commit()
    assert link.chat_id == "100500"


# --- Настройка push-событий сотрудников ------------------------------------


def test_settings_routes_require_authentication_and_solution(client: TestClient) -> None:
    for method, path, body in settings_routes():
        response = client.request(method, path, json=body)
        assert response.status_code == 401, f"{method} {path}: {response.status_code}"


def test_settings_routes_require_the_solution(client: TestClient, db_session: Session) -> None:
    cabinet_user(client, db_session, with_solution=False)
    for method, path, body in settings_routes():
        response = client.request(method, path, json=body)
        assert response.status_code == 403, f"{method} {path}: {response.status_code}"
        assert response.json()["detail"] == SOLUTION_REQUIRED_DETAIL


@pytest.mark.parametrize("role", ["admin", "manager", "commandant", "member"])
def test_settings_routes_reject_non_owner(
    client: TestClient, db_session: Session, role: str
) -> None:
    user = create_user(db_session, email=f"{role}-actor@example.com")
    organization, _ = organizations_for(db_session, user, role=role)
    give_solution(db_session, organization)
    assert login(client, user.email).status_code == 200

    for method, path, body in settings_routes():
        response = client.request(method, path, json=body)
        assert response.status_code == 403, f"{method} {path}: {response.status_code}"
        assert response.json() == {"detail": "Недостаточно прав"}


def test_employees_events_and_per_role_settings_contract(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    organization, _ = organizations_for(db_session, owner)
    give_solution(db_session, organization)
    admin = add_employee(
        db_session,
        organization.id,
        email="admin@example.com",
        full_name="Админов Админ Админович",
        role="admin",
    )
    manager = add_employee(
        db_session,
        organization.id,
        email="manager@example.com",
        full_name="Менеджеров Менеджер Менеджерович",
        role="manager",
    )
    commandant = add_employee(
        db_session,
        organization.id,
        email="com@example.com",
        full_name="Комендантов Комендант Комендантович",
        role="commandant",
    )
    legacy = add_employee(
        db_session,
        organization.id,
        email="legacy@example.com",
        full_name="Наследиев Наследие Наследиевич",
        role="member",
    )
    inactive = add_employee(
        db_session,
        organization.id,
        email="inactive@example.com",
        full_name="Неактивов Неактив Неактивович",
        role="manager",
        is_active=False,
    )
    notifications_push.subscribe_push(
        db_session, manager, endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH
    )
    db_session.commit()

    employees = client.get("/api/push/employees")
    assert employees.status_code == 200, employees.text
    rows = employees.json()
    assert {row["user_id"] for row in rows} == {
        owner.id,
        admin.id,
        manager.id,
        commandant.id,
        legacy.id,
    }
    assert inactive.id not in {row["user_id"] for row in rows}
    assert [row["full_name"] for row in rows] == sorted(row["full_name"] for row in rows)
    assert set(rows[0]) == {"user_id", "full_name", "email", "role", "is_subscribed"}
    by_id = {row["user_id"]: row for row in rows}
    assert by_id[owner.id]["role"] == "owner"
    assert by_id[owner.id]["is_subscribed"] is False
    assert by_id[manager.id]["is_subscribed"] is True
    assert by_id[legacy.id]["role"] == "member"

    events = client.get("/api/push/events")
    assert events.status_code == 200, events.text
    catalog = events.json()
    assert [item["code"] for item in catalog] == [
        "owner_subscription_expiring",
        "owner_invoice_issued_or_paid",
        "owner_member_accepted_or_role_changed",
        "admin_member_accepted",
        "admin_manager_reports_ready",
        "manager_commandant_arrival_plan",
        "commandant_appointed",
        "commandant_inflow_from_other_dormitory",
    ]
    for item in catalog:
        assert set(item) == {"code", "title", "description", "roles"}
        assert item["title"] and item["description"]

    expected_codes = {
        owner.id: [
            "owner_subscription_expiring",
            "owner_invoice_issued_or_paid",
            "owner_member_accepted_or_role_changed",
        ],
        admin.id: ["admin_member_accepted", "admin_manager_reports_ready"],
        manager.id: ["admin_manager_reports_ready", "manager_commandant_arrival_plan"],
        legacy.id: ["admin_manager_reports_ready", "manager_commandant_arrival_plan"],
        commandant.id: [
            "manager_commandant_arrival_plan",
            "commandant_appointed",
            "commandant_inflow_from_other_dormitory",
        ],
    }
    for employee_id, codes in expected_codes.items():
        response = client.get("/api/push/settings", params={"employee_id": employee_id})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["employee_id"] == employee_id
        assert [item["event_code"] for item in body["events"]] == codes
        assert set(body) == {"employee_id", "full_name", "role", "is_subscribed", "events"}
        for item in body["events"]:
            assert set(item) == {
                "event_code",
                "title",
                "description",
                "is_enabled",
                "notify_time",
            }
            assert item["is_enabled"] is False
            assert item["notify_time"] == "09:00"
        if employee_id == manager.id:
            assert body["is_subscribed"] is True
            assert body["role"] == "manager"


def test_put_push_setting_validation_order_and_upsert(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    organization, _ = organizations_for(db_session, owner)
    give_solution(db_session, organization)
    manager = add_employee(
        db_session,
        organization.id,
        email="manager@example.com",
        full_name="Менеджеров Менеджер",
        role="manager",
    )
    inactive = add_employee(
        db_session,
        organization.id,
        email="inactive@example.com",
        full_name="Неактивов Неактив",
        role="manager",
        is_active=False,
    )
    stranger = create_user(db_session, email="stranger@example.com")
    organizations_for(db_session, stranger)

    # Сотрудник не найден / неактивен / чужая организация — 404.
    for employee_id in (999999, inactive.id, stranger.id):
        response = client.put(
            f"/api/push/settings/{employee_id}/admin_manager_reports_ready",
            json={"is_enabled": True, "notify_time": "09:00"},
        )
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": "Сотрудник не найден"}

    base = f"/api/push/settings/{manager.id}"
    # Неизвестное событие проверяется раньше времени и роли.
    unknown = client.put(
        f"{base}/unknown_event",
        json={"is_enabled": True, "notify_time": "25:99"},
    )
    assert (unknown.status_code, unknown.json()) == (422, {"detail": "Событие не найдено"})
    # Недоступное роли событие проверяется раньше времени.
    wrong_role = client.put(
        f"{base}/commandant_appointed",
        json={"is_enabled": True, "notify_time": "25:99"},
    )
    assert (wrong_role.status_code, wrong_role.json()) == (
        422,
        {"detail": "Это событие недоступно для роли сотрудника"},
    )
    # Неверное время — после сотрудника, события и роли.
    for bad_time in ("25:99", "9:00", "24:00", ""):
        invalid = client.put(
            f"{base}/admin_manager_reports_ready",
            json={"is_enabled": True, "notify_time": bad_time},
        )
        assert (invalid.status_code, invalid.json()) == (
            422,
            {"detail": "Укажите время в формате ЧЧ:ММ"},
        )

    saved = client.put(
        f"{base}/admin_manager_reports_ready",
        json={"is_enabled": True, "notify_time": "08:30"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {
        "event_code": "admin_manager_reports_ready",
        "is_enabled": True,
        "notify_time": "08:30",
    }
    settings = client.get("/api/push/settings", params={"employee_id": manager.id}).json()
    reports = next(
        item for item in settings["events"] if item["event_code"] == "admin_manager_reports_ready"
    )
    assert reports["is_enabled"] is True
    assert reports["notify_time"] == "08:30"
    # Событие роли `member` (как менеджер) доступно и legacy-сотруднику.
    legacy = add_employee(
        db_session,
        organization.id,
        email="legacy@example.com",
        full_name="Наследиев Наследие",
        role="member",
    )
    legacy_saved = client.put(
        f"/api/push/settings/{legacy.id}/admin_manager_reports_ready",
        json={"is_enabled": True, "notify_time": "10:00"},
    )
    assert legacy_saved.status_code == 200, legacy_saved.text

    updated = client.put(
        f"{base}/admin_manager_reports_ready",
        json={"is_enabled": False, "notify_time": "07:15"},
    )
    assert updated.json() == {
        "event_code": "admin_manager_reports_ready",
        "is_enabled": False,
        "notify_time": "07:15",
    }
    rows = list(
        db_session.scalars(
            select(PushEventSetting).where(
                PushEventSetting.user_id == manager.id,
                PushEventSetting.event_code == "admin_manager_reports_ready",
            )
        )
    )
    assert len(rows) == 1
    assert rows[0].is_enabled is False
    assert rows[0].notify_time == "07:15"

    # Оба поля обязательны, лишние запрещены.
    assert (
        client.put(f"{base}/admin_manager_reports_ready", json={"is_enabled": True}).status_code
        == 422
    )
    assert (
        client.put(
            f"{base}/admin_manager_reports_ready",
            json={"is_enabled": True, "notify_time": "09:00", "extra": 1},
        ).status_code
        == 422
    )
