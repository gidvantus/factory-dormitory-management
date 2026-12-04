"""Telegram: клиент Bot API, секреты в логе и ручки бота и кабинета.

Сети нет: HTTP-клиент собирается на `httpx.MockTransport` (как в
`tests/test_dadata.py`), поэтому проверяется ровно разбор ответа и обработка
сбоев. Настройки Telegram передаются в модуль явно там, где это возможно; для
ручек они выставляются в окружении и кеш настроек сбрасывается.

Ручки кабинета закрыты правом организации на решение `telegram_notifications`
(issue #61), поэтому пользователь кабинета в тестах заводится помощником
`cabinet_user`: он заводит организацию и выдаёт ей право. Без права все четыре
ручки отвечают 403, и это проверяется отдельным блоком.
"""

import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notifications, telegram
from app.config import Settings, get_settings
from app.models.activation import ActivationToken
from app.models.telegram import TELEGRAM_TEST_KIND, NotificationDelivery, TelegramLink
from app.models.user import User
from app.schemas.telegram import TELEGRAM_NOTIFICATIONS_DISABLED_DETAIL
from app.solutions import SOLUTION_REQUIRED_DETAIL
from app.trial import TRIAL_EXPIRED_DETAIL
from tests.conftest import give_solution, give_tariff, organizations_for, sign_in

# Заведомо ненастоящие значения: реальные токены в тестах не нужны.
BOT_TOKEN = "111111:unit-test-bot-token"
SERVICE_TOKEN = "unit-test-service-token"
BOT_USERNAME = "DormitoryNotifyBot"
CHAT_ID = "987654321"

BOT_HEADERS = {"X-Bot-Token": SERVICE_TOKEN}


def make_settings(
    *,
    bot_token: str = BOT_TOKEN,
    service_token: str = SERVICE_TOKEN,
    bot_username: str = BOT_USERNAME,
    proxy: str = "",
    notifications: bool = True,
) -> Settings:
    """Настройки с явными значениями: окружение машины в тестах не участвует.

    Именованные аргументы, а не словарь с `**`: так значения проверяет mypy, и
    опечатка в имени настройки не превращается в молчаливый дефолт.
    `notifications=True` — прежнее поведение; выключенный флаг передаётся явно.
    """
    return Settings(
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="unit-test-secret-value-0123456789",
        telegram_notifications_enabled=notifications,
        telegram_bot_token=bot_token,
        telegram_bot_username=bot_username,
        telegram_service_token=service_token,
        telegram_api_base_url="https://api.telegram.test",
        telegram_request_timeout_seconds=1.0,
        telegram_proxy_url=proxy,
    )


@pytest.fixture
def telegram_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Настроенный Telegram для ручек. Кеш настроек сбрасывается до и после."""
    monkeypatch.setenv("TELEGRAM_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", BOT_TOKEN)
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", BOT_USERNAME)
    monkeypatch.setenv("TELEGRAM_SERVICE_TOKEN", SERVICE_TOKEN)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


@pytest.fixture
def notifications_disabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Флаг выключен, а Telegram настроен: 503 даёт именно флаг, а не пустой токен."""
    monkeypatch.setenv("TELEGRAM_NOTIFICATIONS_ENABLED", "false")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", BOT_TOKEN)
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", BOT_USERNAME)
    monkeypatch.setenv("TELEGRAM_SERVICE_TOKEN", SERVICE_TOKEN)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def client_with(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def ok_response(result: object) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def cabinet_user(
    client: TestClient,
    db_session: Session,
    *,
    email: str = "worker@example.com",
    is_active: bool = True,
    with_solution: bool = True,
    with_tariff: bool = True,
) -> User:
    """Войти пользователем кабинета: организация и (по умолчанию) право на решение.

    Ручки кабинета Telegram закрыты правом организации на решение
    `telegram_notifications`, а право действует, пока действует тариф (#195):
    поэтому обычный пользователь кабинета получает и право, и тариф, а
    `with_solution=False` оставляет организацию с тарифом без права — тогда отказ
    говорит именно про магазин. `with_tariff=False` при выключенном праве даёт
    организацию без тарифа — для проверки отказа про тариф.
    """
    user = sign_in(client, db_session, email=email, is_active=is_active)
    organization, _ = organizations_for(db_session, user)
    if with_solution:
        give_solution(db_session, organization)
    elif with_tariff:
        give_tariff(db_session, organization)
    return user


# --- Клиент Bot API ---


def test_send_message_without_a_token_does_not_touch_the_network() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return ok_response({})

    with client_with(handler) as client:
        sent = telegram.send_message(
            chat_id=CHAT_ID,
            text="привет",
            client=client,
            settings=make_settings(bot_token=""),
        )

    assert sent is False
    assert calls == []


def test_disabled_notifications_make_no_bot_api_request() -> None:
    """Выключенный флаг: ни `sendMessage`, ни `getUpdates` не трогают сеть."""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return ok_response({})

    off = make_settings(notifications=False)
    with client_with(handler) as client:
        assert (
            telegram.send_message(chat_id=CHAT_ID, text="привет", client=client, settings=off)
            is False
        )
        assert telegram.get_updates(offset=None, client=client, settings=off) == []

    assert calls == []


def test_notifications_are_disabled_by_default() -> None:
    """Умолчание настройки — выключено: уведомления не уходят без явного `true`."""
    assert Settings.model_fields["telegram_notifications_enabled"].default is False


def test_network_failure_is_swallowed_and_leaves_no_secrets_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with (
        caplog.at_level(logging.ERROR, logger="app.telegram"),
        client_with(handler) as client,
    ):
        sent = telegram.send_message(
            chat_id=CHAT_ID,
            text="секретный текст сообщения",
            client=client,
            settings=make_settings(),
        )

    assert sent is False
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert BOT_TOKEN not in logged
    assert SERVICE_TOKEN not in logged
    assert CHAT_ID not in logged
    assert "секретный текст сообщения" not in logged


def test_http_error_status_and_broken_json_are_swallowed(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="app.telegram"):
        with client_with(lambda request: httpx.Response(500, text="boom")) as client:
            assert (
                telegram.send_message(
                    chat_id=CHAT_ID, text="привет", client=client, settings=make_settings()
                )
                is False
            )

        with client_with(lambda request: httpx.Response(200, text="не json")) as client:
            assert (
                telegram.send_message(
                    chat_id=CHAT_ID, text="привет", client=client, settings=make_settings()
                )
                is False
            )

        with client_with(
            lambda request: httpx.Response(200, json={"ok": False, "error_code": 403})
        ) as client:
            assert (
                telegram.send_message(
                    chat_id=CHAT_ID, text="привет", client=client, settings=make_settings()
                )
                is False
            )

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert BOT_TOKEN not in logged
    assert CHAT_ID not in logged


def test_get_updates_returns_parsed_items_and_skips_missing_result() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return ok_response([{"update_id": 5, "message": {"text": "/start"}}])

    with client_with(handler) as client:
        updates = telegram.get_updates(offset=4, client=client, settings=make_settings())

    assert updates == [{"update_id": 5, "message": {"text": "/start"}}]
    assert len(seen) == 1
    request = seen[0]
    assert request.url.path == f"/bot{BOT_TOKEN}/getUpdates"
    assert b'"offset":4' in request.content

    with client_with(lambda request: httpx.Response(500, text="boom")) as client:
        assert telegram.get_updates(offset=None, client=client, settings=make_settings()) == []


# --- Прокси для Bot API (issue #232) ---

PROXY_URL = "http://proxy.test:3128"


def test_client_options_ask_for_the_proxy_only_when_it_is_set() -> None:
    """Пустая настройка — прямое соединение: ключа `proxy` в аргументах нет вовсе."""
    assert telegram.client_options(make_settings()) == {"timeout": 1.0}
    # Пробелы по краям значения обрезаются: их легко оставить в .env.
    assert telegram.client_options(make_settings(proxy=f"  {PROXY_URL}  ")) == {
        "timeout": 1.0,
        "proxy": PROXY_URL,
    }


def test_post_builds_its_own_client_with_the_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Без переданного клиента `_post` создаёт его сам — с прокси, если он задан."""
    built: list[dict[str, object]] = []

    class RecordingClient:
        def __init__(self, **kwargs: object) -> None:
            built.append(kwargs)

        def post(self, url: str, json: object) -> httpx.Response:
            return ok_response({})

        def close(self) -> None:
            return None

    monkeypatch.setattr(telegram.httpx, "Client", RecordingClient)

    assert telegram.send_message(chat_id=CHAT_ID, text="привет", settings=make_settings())
    assert telegram.send_message(
        chat_id=CHAT_ID, text="привет", settings=make_settings(proxy=PROXY_URL)
    )

    assert built == [{"timeout": 1.0}, {"timeout": 1.0, "proxy": PROXY_URL}]


def test_proxy_failure_is_swallowed_and_keeps_the_proxy_out_of_the_log(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Сбой прокси — `False`, а в логе тип ошибки: логин и пароль прокси не печатаются."""
    secret_proxy = "http://proxy-user:proxy-password@proxy.test:3128"
    built: list[dict[str, object]] = []

    class FailingClient:
        def __init__(self, **kwargs: object) -> None:
            built.append(kwargs)

        def post(self, url: str, json: object) -> httpx.Response:
            raise httpx.ProxyError("proxy authentication required")

        def close(self) -> None:
            return None

    monkeypatch.setattr(telegram.httpx, "Client", FailingClient)

    with caplog.at_level(logging.ERROR, logger="app.telegram"):
        sent = telegram.send_message(
            chat_id=CHAT_ID, text="привет", settings=make_settings(proxy=secret_proxy)
        )

    assert sent is False
    assert built == [{"timeout": 1.0, "proxy": secret_proxy}]
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "proxy-user" not in logged
    assert "proxy-password" not in logged
    assert BOT_TOKEN not in logged
    assert CHAT_ID not in logged


def test_render_message_joins_title_and_body_without_markup() -> None:
    delivery = NotificationDelivery(
        user_id=1,
        chat_id=CHAT_ID,
        kind=TELEGRAM_TEST_KIND,
        event_key="telegram_test:1",
        title="Тестовое уведомление",
        body="  Иванов Иван *тест* <b>  ",
        status="pending",
    )
    assert telegram.render_message(delivery) == "Тестовое уведомление\n\nИванов Иван *тест* <b>"

    delivery.title = ""
    assert telegram.render_message(delivery) == "Иванов Иван *тест* <b>"


# --- Ручки бота ---


def test_bot_routes_require_the_service_token(client: TestClient) -> None:
    assert (
        client.post(
            "/api/telegram/chat", json={"code": "x", "chat_id": CHAT_ID, "username": None}
        ).status_code
        == 401
    )
    assert client.get("/api/telegram/feed", params={"chat_id": CHAT_ID}).status_code == 401
    assert client.post("/api/telegram/feed/1/failed", json={"error": "x"}).status_code == 401
    assert (
        client.post(
            "/api/telegram/chat",
            json={"code": "x", "chat_id": CHAT_ID, "username": None},
            headers={"X-Bot-Token": "wrong-service-token"},
        ).status_code
        == 401
    )


def test_connect_is_unavailable_while_the_bot_is_not_configured(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "")
    get_settings.cache_clear()
    cabinet_user(client, db_session)

    response = client.post("/api/telegram/connect")

    assert response.status_code == 503
    assert response.json() == {"detail": "Telegram не настроен"}


def test_connect_link_and_status_share_one_contract(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    user = cabinet_user(client, db_session)

    connect = client.post("/api/telegram/connect")
    assert connect.status_code == 200, connect.text
    payload = connect.json()
    assert payload["code"]
    assert payload["deep_link"] == f"https://t.me/{BOT_USERNAME}?start={payload['code']}"
    assert payload["expires_at"]

    linked = client.post(
        "/api/telegram/chat",
        json={"code": payload["code"], "chat_id": CHAT_ID, "username": "ivan"},
        headers=BOT_HEADERS,
    )
    assert linked.status_code == 200
    assert linked.json() == {"linked": True, "full_name": user.full_name}

    # Тот же код второй раз — 410 без подробностей.
    again = client.post(
        "/api/telegram/chat",
        json={"code": payload["code"], "chat_id": CHAT_ID, "username": None},
        headers=BOT_HEADERS,
    )
    assert again.status_code == 410
    assert again.json() == {"linked": False, "reason": "invalid_code"}

    # Случайная строка — тоже 410.
    assert (
        client.post(
            "/api/telegram/chat",
            json={"code": "случайная-строка", "chat_id": CHAT_ID},
            headers=BOT_HEADERS,
        ).status_code
        == 410
    )

    status = client.get("/api/telegram/status")
    assert status.status_code == 200
    assert status.json() == {
        "connected": True,
        "username": "ivan",
        "bot_username": BOT_USERNAME,
    }
    # Каталога подписок больше нет: ключа `subscriptions` в ответе быть не должно.
    assert "subscriptions" not in status.json()


def test_second_link_of_the_same_user_keeps_a_single_row(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    cabinet_user(client, db_session)

    for _ in range(2):
        code = client.post("/api/telegram/connect").json()["code"]
        assert (
            client.post(
                "/api/telegram/chat",
                json={"code": code, "chat_id": CHAT_ID, "username": "ivan"},
                headers=BOT_HEADERS,
            ).status_code
            == 200
        )

    assert len(list(db_session.scalars(select(TelegramLink)))) == 1


def test_chats_lists_only_live_links(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    """Бот обходит ленты этих чатов — иначе готовые доставки не уходят."""
    assert client.get("/api/telegram/chats").status_code == 401

    cabinet_user(client, db_session)
    assert client.get("/api/telegram/chats", headers=BOT_HEADERS).json() == {"items": []}

    code = client.post("/api/telegram/connect").json()["code"]
    client.post(
        "/api/telegram/chat",
        json={"code": code, "chat_id": CHAT_ID, "username": None},
        headers=BOT_HEADERS,
    )
    assert client.get("/api/telegram/chats", headers=BOT_HEADERS).json() == {"items": [CHAT_ID]}

    client.post("/api/telegram/disconnect")

    assert client.get("/api/telegram/chats", headers=BOT_HEADERS).json() == {"items": []}


def test_unreadable_body_answers_400_as_declared(client: TestClient, telegram_env: None) -> None:
    """400 от Starlette объявлен в схеме, иначе обещание «только 422» расходится с ответом.

    Схема обещает 422 на тело, не подходящее под модель, но тело, которое вообще
    не декодируется в UTF-8, отвергается раньше — до валидации pydantic. Это тот
    же 400, что нашёл `schemathesis status_code_conformance`.
    """
    response = client.post(
        "/api/telegram/chat",
        content=b"\x80",
        headers={**BOT_HEADERS, "Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "There was an error parsing the body"}


def add_delivery(db_session: Session, user: User, *, event_key: str = "telegram_test:1") -> int:
    delivery = NotificationDelivery(
        user_id=user.id,
        chat_id=CHAT_ID,
        kind=TELEGRAM_TEST_KIND,
        event_key=event_key,
        title="Тестовое уведомление",
        body="Иванов Иван",
        status="pending",
    )
    db_session.add(delivery)
    db_session.commit()
    return delivery.id


def test_feed_gives_items_once_and_marks_them_sent(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    # Ручки бота права организации не требуют: у них своя авторизация.
    user = sign_in(client, db_session)
    delivery_id = add_delivery(db_session, user)

    first = client.get("/api/telegram/feed", params={"chat_id": CHAT_ID}, headers=BOT_HEADERS)
    assert first.status_code == 200
    assert first.json() == {
        "items": [{"id": delivery_id, "text": "Тестовое уведомление\n\nИванов Иван"}]
    }

    second = client.get("/api/telegram/feed", params={"chat_id": CHAT_ID}, headers=BOT_HEADERS)
    assert second.json() == {"items": []}

    db_session.expire_all()
    sent = db_session.get(NotificationDelivery, delivery_id)
    assert sent is not None and sent.status == "sent"


def test_failed_marks_the_delivery_and_truncates_the_error(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    user = sign_in(client, db_session)
    delivery_id = add_delivery(db_session, user)

    response = client.post(
        f"/api/telegram/feed/{delivery_id}/failed",
        json={"error": "о" * 400},
        headers=BOT_HEADERS,
    )
    assert response.status_code == 204

    db_session.expire_all()
    delivery = db_session.get(NotificationDelivery, delivery_id)
    assert delivery is not None
    assert delivery.status == "failed"
    assert delivery.error is not None and len(delivery.error) == 255

    missing = client.post(
        "/api/telegram/feed/999999/failed", json={"error": "x"}, headers=BOT_HEADERS
    )
    assert missing.status_code == 404


def test_removed_subscriptions_route_answers_404(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    """Каталог подписок снят вместе с ручкой: маршрута больше нет."""
    cabinet_user(client, db_session)

    response = client.patch(
        "/api/telegram/subscriptions", json={"kind": TELEGRAM_TEST_KIND, "is_enabled": False}
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_disconnect_revokes_the_link(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    cabinet_user(client, db_session)
    code = client.post("/api/telegram/connect").json()["code"]
    client.post(
        "/api/telegram/chat",
        json={"code": code, "chat_id": CHAT_ID, "username": "ivan"},
        headers=BOT_HEADERS,
    )

    response = client.post("/api/telegram/disconnect")

    assert response.status_code == 200
    assert response.json() == {"connected": False}
    assert client.get("/api/telegram/status").json()["connected"] is False
    row = db_session.scalar(select(TelegramLink))
    assert row is not None and row.revoked_at is not None


def test_test_message_requires_a_connected_chat(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    cabinet_user(client, db_session)

    response = client.post("/api/telegram/test-message")

    assert response.status_code == 409
    assert response.json() == {"detail": "Telegram не подключён"}
    assert not list(db_session.scalars(select(NotificationDelivery)))


def test_test_message_reaches_the_feed(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    cabinet_user(client, db_session)
    code = client.post("/api/telegram/connect").json()["code"]
    client.post(
        "/api/telegram/chat",
        json={"code": code, "chat_id": CHAT_ID, "username": None},
        headers=BOT_HEADERS,
    )

    assert client.post("/api/telegram/test-message").json() == {"queued": True}

    items = client.get(
        "/api/telegram/feed", params={"chat_id": CHAT_ID}, headers=BOT_HEADERS
    ).json()["items"]
    assert len(items) == 1
    # Первой строкой идёт человеческий заголовок, а не код вида события.
    assert items[0]["text"].startswith("Тестовое уведомление\n\n")
    assert "telegram_test" not in items[0]["text"]
    assert "Проверка связи" in items[0]["text"]
    assert notifications.pending_for_chat(db_session, CHAT_ID) == []


# --- Гейт решения `telegram_notifications` (issue #61) -------------------------

# Четыре ручки кабинета: без права организации все они отвечают 403, и ни одна не
# делает того, что делает с правом. Метод, путь и тело запроса — как у рабочего
# вызова, иначе отказ пришёл бы от валидатора, а не от гейта.
CABINET_ROUTES = (
    ("GET", "/api/telegram/status", None),
    ("POST", "/api/telegram/connect", None),
    ("POST", "/api/telegram/disconnect", None),
    ("POST", "/api/telegram/test-message", None),
)


def test_every_cabinet_route_requires_the_solution(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    """Организация с тарифом, но без права: все четыре ручки отвечают 403 про магазин."""
    cabinet_user(client, db_session, with_solution=False)

    for method, path, body in CABINET_ROUTES:
        response = client.request(method, path, json=body)
        assert response.status_code == 403, f"{method} {path}: {response.status_code}"
        assert response.json()["detail"] == SOLUTION_REQUIRED_DETAIL, f"{method} {path}"


def test_expired_tariff_closes_every_cabinet_route(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    """Кончился тариф — закрыто всё, и отказ говорит про тариф.

    Право куплено и записано, но своего срока у него больше нет (#195): оно
    действует ровно столько, сколько тариф организации, поэтому истёкший тариф
    закрывает ровно то же, что отсутствующее право.
    """
    user = sign_in(client, db_session)
    organization, _ = organizations_for(db_session, user)
    give_solution(db_session, organization, with_tariff=False)
    give_tariff(db_session, organization, ends_at=datetime.now(UTC) - timedelta(minutes=1))

    for method, path, body in CABINET_ROUTES:
        response = client.request(method, path, json=body)
        assert response.status_code == 403, f"{method} {path}: {response.status_code}"
        assert response.json()["detail"] == TRIAL_EXPIRED_DETAIL, f"{method} {path}"


def test_cabinet_routes_do_nothing_without_the_solution(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    """403 — это отказ, а не «выполнили и не сказали»: следов в базе нет."""
    user = cabinet_user(client, db_session, with_solution=False)
    assert notifications.link_status(db_session, user) == (False, None)

    assert client.post("/api/telegram/connect").status_code == 403

    issued = select(ActivationToken).where(ActivationToken.user_id == user.id)
    assert db_session.scalar(issued) is None
    assert list(db_session.scalars(select(NotificationDelivery))) == []


def test_inactive_cabinet_keeps_the_activation_detail(
    client: TestClient, db_session: Session, telegram_env: None
) -> None:
    """Порядок проверок: неактивированный получает 403 про активацию, не про магазин."""
    cabinet_user(client, db_session, email="inactive@example.com", is_active=False)

    for method, path, body in CABINET_ROUTES:
        response = client.request(method, path, json=body)
        assert response.status_code == 403, f"{method} {path}: {response.status_code}"
        assert response.json()["detail"] == "Активируйте личный кабинет", f"{method} {path}"


# --- Выключенные уведомления (#290) ------------------------------------------


def test_disabled_notifications_close_the_routes_that_touch_bot_api(
    client: TestClient, db_session: Session, notifications_disabled: None
) -> None:
    """Ручки, которые ходят в Bot API или ставят доставку, отвечают 503."""
    user = cabinet_user(client, db_session)
    detail = {"detail": TELEGRAM_NOTIFICATIONS_DISABLED_DETAIL}
    assert TELEGRAM_NOTIFICATIONS_DISABLED_DETAIL == "Уведомления в Telegram отключены"

    connect = client.post("/api/telegram/connect")
    assert (connect.status_code, connect.json()) == (503, detail)
    test_message = client.post("/api/telegram/test-message")
    assert (test_message.status_code, test_message.json()) == (503, detail)

    bot_routes = (
        ("POST", "/api/telegram/chat", {"code": "x", "chat_id": CHAT_ID}),
        ("GET", f"/api/telegram/feed?chat_id={CHAT_ID}", None),
        ("GET", "/api/telegram/chats", None),
        ("POST", "/api/telegram/feed/1/failed", {"error": "x"}),
    )
    for method, path, body in bot_routes:
        response = client.request(method, path, json=body, headers=BOT_HEADERS)
        assert response.status_code == 503, f"{method} {path}: {response.status_code}"
        assert response.json() == detail, f"{method} {path}"

    # 503 — это отказ, а не «выполнили и не сказали»: ни кода привязки, ни доставки.
    codes = select(ActivationToken).where(ActivationToken.user_id == user.id)
    assert db_session.scalar(codes) is None
    assert list(db_session.scalars(select(NotificationDelivery))) == []


def test_disabled_notifications_keep_authorization_first(
    client: TestClient, db_session: Session, notifications_disabled: None
) -> None:
    """Выключенный флаг не подменяет 401 и 403: сначала авторизация, потом 503."""
    assert client.get("/api/telegram/chats").status_code == 401
    cabinet_user(client, db_session, with_solution=False)
    assert client.post("/api/telegram/connect").status_code == 403


def test_status_and_disconnect_work_while_notifications_are_disabled(
    client: TestClient, db_session: Session, notifications_disabled: None
) -> None:
    """Статус и отвязка не ходят в Telegram и не ставят доставок — они открыты."""
    cabinet_user(client, db_session)

    status = client.get("/api/telegram/status")
    assert status.status_code == 200
    assert status.json() == {"connected": False, "username": None, "bot_username": BOT_USERNAME}

    assert client.post("/api/telegram/disconnect").status_code == 200
