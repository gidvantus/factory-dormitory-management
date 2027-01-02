"""Шлюз `/api/crm/*`: проксирование, подписанный контекст, отказы и аудит."""

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.crm_gateway import (
    CONTEXT_SECRET_MISSING_DETAIL,
    CRM_CONTEXT_HEADER,
    CRM_REJECTED_CONTEXT_DETAIL,
    CRM_SERVICE_TOKEN_HEADER,
    CRM_UNAVAILABLE_DETAIL,
    SERVICE_TOKEN_MISSING_DETAIL,
    crm_http_client,
)
from app.config import get_settings
from app.main import app
from app.models.audit import AuditEvent
from app.models.organization import OrganizationMember
from app.role_permissions import permissions_for
from tests.conftest import (
    TEST_CRM_CONTEXT_SECRET,
    TEST_CRM_SERVICE_TOKEN,
    login,
    sign_in,
)

API = "/api/crm/cards"
ACCESS_RIGHTS = "/api/organization/roles"
FORBIDDEN_DETAIL = "Доступ к разделу «CRM» отключён для вашей должности"
NOT_FOUND_DETAIL = "Карточка не найдена"
INDIVIDUAL_FORBIDDEN_DETAIL = "Доступ к карточкам физических лиц отключён для вашей должности"


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class CrmApi:
    """Подставной crm-api: запоминает запросы и отвечает заданным."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.handler: Callable[[httpx.Request], httpx.Response] = lambda request: httpx.Response(
            200, json=[]
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


@pytest.fixture
def crm_api(client: TestClient) -> Iterator[CrmApi]:
    """Подменить HTTP-транспорт crm-api; очередь запросов к нему отдаётся тесту."""
    api = CrmApi()

    def _client() -> Iterator[httpx.Client]:
        with httpx.Client(
            transport=httpx.MockTransport(api.handle),
            base_url="http://crm-api.test",
        ) as http_client:
            yield http_client

    app.dependency_overrides[crm_http_client] = _client
    try:
        yield api
    finally:
        app.dependency_overrides.pop(crm_http_client, None)


def set_role(db_session: Session, user_id: int, role: str) -> None:
    from tests.conftest import set_member_role

    member = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == user_id)
    )
    assert member is not None
    set_member_role(db_session, member, role)


def patch_role_permissions(client: TestClient, role_name: str, permissions: dict[str, str]) -> None:
    roles = client.get(ACCESS_RIGHTS).json()["roles"]
    role = next(item for item in roles if item["name"] == role_name)
    response = client.patch(f"{ACCESS_RIGHTS}/{role['id']}", json={"permissions": permissions})
    assert response.status_code == 200, response.text


def decode_context(request: httpx.Request) -> dict[str, Any]:
    """Разобрать `X-CRM-Context` так же, как его проверяет crm-api."""
    token = request.headers[CRM_CONTEXT_HEADER]
    decoded: dict[str, Any] = jwt.decode(
        token,
        TEST_CRM_CONTEXT_SECRET,
        algorithms=["HS256"],
        issuer="domovoy",
        audience="crm",
    )
    return decoded


def membership_of(db_session: Session, user_id: int) -> OrganizationMember:
    member = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == user_id)
    )
    assert member is not None
    return member


def test_get_proxies_path_query_and_signed_context(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    user = sign_in(client, db_session)
    member = membership_of(db_session, user.id)
    crm_api.handler = lambda request: httpx.Response(200, json=[])

    response = client.get(f"{API}?kind=individual&archived=false")

    assert response.status_code == 200, response.text
    assert response.json() == []
    assert len(crm_api.requests) == 1
    upstream = crm_api.requests[0]
    assert upstream.method == "GET"
    assert upstream.url.path == API
    assert upstream.url.params.get("kind") == "individual"
    assert upstream.url.params.get("archived") == "false"
    assert upstream.headers[CRM_SERVICE_TOKEN_HEADER] == TEST_CRM_SERVICE_TOKEN
    assert "cookie" not in upstream.headers

    context = decode_context(upstream)
    assert context["iss"] == "domovoy"
    assert context["aud"] == "crm"
    assert context["sub"] == str(user.id)
    assert context["author"] == user.full_name
    assert context["org_id"] == member.organization_id
    assert context["role"] == member.role
    assert context["role_id"] == member.role_id
    assert context["permissions"] == permissions_for(db_session, member)
    assert context["impersonated"] is False
    assert context["exp"] - context["iat"] == get_settings().crm_context_ttl_seconds


def test_get_card_by_id_proxies_the_same_path(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    sign_in(client, db_session)
    crm_api.handler = lambda request: httpx.Response(
        200,
        json={
            "id": 5,
            "kind": "individual",
            "name": "Иван",
            "phone": "+79990000000",
            "email": None,
            "inn": None,
            "is_archived": False,
            "created_at": "2026-12-24T10:00:00Z",
        },
    )

    response = client.get(f"{API}/5")

    assert response.status_code == 200, response.text
    assert response.json()["id"] == 5
    assert crm_api.requests[0].method == "GET"
    assert crm_api.requests[0].url.path == f"{API}/5"


def test_post_forwards_body_content_type_and_audit_masks_fields(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    sign_in(client, db_session)
    payload = {
        "kind": "individual",
        "name": "Иванов Иван",
        "phone": "+7 (921) 555-18-42",
        "email": "ivanov@example.com",
        "custom_values": {"client": "Личные сведения клиента"},
    }
    crm_api.handler = lambda request: httpx.Response(
        201,
        json={
            "id": 1,
            "kind": "individual",
            "name": "Иванов Иван",
            "phone": "+7 (921) 555-18-42",
            "email": "ivanov@example.com",
            "inn": None,
            "is_archived": False,
            "created_at": "2026-12-24T10:00:00Z",
        },
    )

    response = client.post(API, json=payload)

    assert response.status_code == 201, response.text
    upstream = crm_api.requests[0]
    assert upstream.method == "POST"
    assert upstream.url.path == API
    assert upstream.headers["content-type"] == "application/json"
    assert decode_context(upstream)["sub"].isdigit()
    assert json.loads(upstream.content) == payload

    db_session.expire_all()
    event = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.method == "POST", AuditEvent.path.like("/api/crm%"))
        .order_by(AuditEvent.id.desc())
        .limit(1)
    ).first()
    assert event is not None
    assert event.path.startswith("/api/crm")
    body = event.request_body
    assert isinstance(body, dict)
    assert body["name"]["_masked"] == "И*** И***"
    assert body["phone"]["_masked"] == "+7***42"
    assert body["email"]["_masked"] == "i***@example.com"
    assert "Иванов Иван" not in str(body)
    assert "ivanov@example.com" not in str(body)
    assert "Личные сведения клиента" not in str(body)


def test_post_connectors_audit_hides_client_secret(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    sign_in(client, db_session)
    crm_api.handler = lambda request: httpx.Response(
        201,
        json={
            "id": 1,
            "name": "ООО «Ромашка»",
            "client_id": "client-1",
            "fetch_limit": 100,
            "is_active": True,
            "last_sync_at": None,
            "last_error": None,
            "created_at": "2026-12-30T10:00:00Z",
            "updated_at": "2026-12-30T10:00:00Z",
        },
    )
    secret = "super-secret-connector-value"
    payload = {
        "name": "ООО «Ромашка»",
        "client_id": "client-1",
        "client_secret": secret,
    }
    response = client.post("/api/crm/connectors", json=payload)
    assert response.status_code == 201, response.text
    assert json.loads(crm_api.requests[0].content) == payload

    db_session.expire_all()
    event = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.method == "POST", AuditEvent.path.like("/api/crm%"))
        .order_by(AuditEvent.id.desc())
        .limit(1)
    ).first()
    assert event is not None
    body = event.request_body
    assert isinstance(body, dict)
    assert body["client_secret"] == "***"
    assert secret not in str(body)


def test_crm_message_not_copied_to_audit(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    sign_in(client, db_session)
    crm_api.handler = lambda request: httpx.Response(201, json={})
    payload = {"text": "Перезвонить Иванову в пятницу"}
    response = client.post(f"{API}/1/messages", json=payload)
    assert response.status_code == 201
    assert json.loads(crm_api.requests[0].content) == payload
    event = db_session.scalar(
        select(AuditEvent).where(AuditEvent.method == "POST", AuditEvent.path.like("/api/crm%"))
    )
    assert event and event.request_body and payload["text"] not in str(event.request_body)


def test_patch_forwards_body_and_audit_masks_fields(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    sign_in(client, db_session)
    payload = {
        "name": "Петров Пётр",
        "phone": "+7 (921) 555-00-11",
        "email": "petrov@example.com",
        "is_archived": True,
    }
    crm_api.handler = lambda request: httpx.Response(
        200,
        json={
            "id": 1,
            "kind": "individual",
            "name": "Петров Пётр",
            "phone": "+7 (921) 555-00-11",
            "email": "petrov@example.com",
            "inn": None,
            "is_archived": True,
            "created_at": "2026-12-24T10:00:00Z",
        },
    )

    response = client.patch(f"{API}/1", json=payload)

    assert response.status_code == 200, response.text
    upstream = crm_api.requests[0]
    assert upstream.method == "PATCH"
    assert upstream.url.path == f"{API}/1"
    assert json.loads(upstream.content) == payload

    db_session.expire_all()
    event = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.method == "PATCH", AuditEvent.path.like("/api/crm%"))
        .order_by(AuditEvent.id.desc())
        .limit(1)
    ).first()
    assert event is not None
    assert event.path.startswith("/api/crm")
    body = event.request_body
    assert isinstance(body, dict)
    assert body["name"]["_masked"] == "П*** П***"
    assert body["phone"]["_masked"] == "+7***11"
    assert body["email"]["_masked"] == "p***@example.com"
    assert "Петров Пётр" not in str(body)
    assert "+7 (921) 555-00-11" not in str(body)
    assert "petrov@example.com" not in str(body)


def test_anonymous_request_returns_401_and_does_not_call_crm(
    client: TestClient, crm_api: CrmApi
) -> None:
    response = client.get(API)

    assert response.status_code == 401, response.text
    assert response.json() == {"detail": "Требуется авторизация"}
    assert crm_api.requests == []


def test_both_rights_disabled_returns_403_without_crm_call(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    user = sign_in(client, db_session)
    patch_role_permissions(
        client, "Менеджер", {"crm_individual": "none", "crm_legal_entity": "none"}
    )
    set_role(db_session, user.id, "manager")

    listed = client.get(API)
    assert listed.status_code == 403, listed.text
    assert listed.json() == {"detail": FORBIDDEN_DETAIL}

    created = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 403, created.text
    assert created.json() == {"detail": FORBIDDEN_DETAIL}
    assert crm_api.requests == []


def test_one_enabled_right_passes_actual_flags_in_context_and_keeps_kind(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    user = sign_in(client, db_session)
    patch_role_permissions(
        client, "Менеджер", {"crm_individual": "edit", "crm_legal_entity": "none"}
    )
    set_role(db_session, user.id, "manager")

    response = client.get(API)
    assert response.status_code == 200, response.text
    context = decode_context(crm_api.requests[0])
    assert context["permissions"]["crm_individual"] == "edit"
    assert context["permissions"]["crm_legal_entity"] == "none"

    body = {"kind": "legal_entity", "name": "ООО «Ромашка»", "inn": "7707083893"}
    created = client.post(API, json=body)
    assert created.status_code == 200, created.text
    assert json.loads(crm_api.requests[1].content) == body


@pytest.mark.parametrize(
    "status_code,body",
    [
        (403, {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}),
        (404, {"detail": NOT_FOUND_DETAIL}),
        (422, {"detail": "Укажите ФИО или наименование"}),
        (422, {"detail": [{"loc": ["body", "kind"], "msg": "Field required"}]}),
        (409, {"detail": "Конфликт"}),
        (400, {"detail": "Битое тело"}),
    ],
)
def test_crm_errors_pass_through_verbatim(
    client: TestClient,
    db_session: Session,
    crm_api: CrmApi,
    status_code: int,
    body: dict[str, object],
) -> None:
    sign_in(client, db_session)
    crm_api.handler = lambda request: httpx.Response(status_code, json=body)

    response = client.post(API, json={"kind": "individual", "name": "Иван"})

    assert response.status_code == status_code, response.text
    assert response.json() == body


def test_crm_503_contract_passes_through_verbatim(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    sign_in(client, db_session)
    detail = "Шифрование ключей интеграций не настроено: не задан CRM_CONNECTORS_SECRET_KEY"
    crm_api.handler = lambda request: httpx.Response(503, json={"detail": detail})

    response = client.post(
        "/api/crm/connectors",
        json={"name": "ООО «Ромашка»", "client_id": "client-1", "client_secret": "secret"},
    )

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize(
    "handler,expected_detail",
    [
        (
            lambda request: httpx.Response(500, json={"detail": "boom"}),
            CRM_UNAVAILABLE_DETAIL,
        ),
        (
            lambda request: (_ for _ in ()).throw(httpx.ConnectError("нет сети")),
            CRM_UNAVAILABLE_DETAIL,
        ),
        (
            lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("таймаут")),
            CRM_UNAVAILABLE_DETAIL,
        ),
        (
            lambda request: httpx.Response(401, json={"detail": "Требуется служебный контекст"}),
            CRM_REJECTED_CONTEXT_DETAIL,
        ),
    ],
)
def test_crm_failures_map_to_502(
    client: TestClient,
    db_session: Session,
    crm_api: CrmApi,
    handler: Callable[[httpx.Request], httpx.Response],
    expected_detail: str,
) -> None:
    sign_in(client, db_session)
    crm_api.handler = handler

    response = client.get(API)

    assert response.status_code == 502, response.text
    assert response.json() == {"detail": expected_detail}


def test_missing_service_token_returns_503_with_exact_detail(
    client: TestClient,
    db_session: Session,
    crm_api: CrmApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CRM_SERVICE_TOKEN", "")
    get_settings.cache_clear()
    sign_in(client, db_session)

    response = client.get(API)

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": SERVICE_TOKEN_MISSING_DETAIL}
    assert SERVICE_TOKEN_MISSING_DETAIL == "CRM-сервис не настроен: не задан CRM_SERVICE_TOKEN"
    assert crm_api.requests == []


def test_missing_context_secret_returns_503_with_exact_detail(
    client: TestClient,
    db_session: Session,
    crm_api: CrmApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CRM_CONTEXT_SECRET", "")
    get_settings.cache_clear()
    sign_in(client, db_session)

    response = client.get(API)

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": CONTEXT_SECRET_MISSING_DETAIL}
    assert CONTEXT_SECRET_MISSING_DETAIL == ("CRM-сервис не настроен: не задан CRM_CONTEXT_SECRET")
    assert crm_api.requests == []


def test_session_cookie_does_not_leak_and_set_cookie_is_dropped(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    sign_in(client, db_session)
    assert "crm_session" in client.cookies

    crm_api.handler = lambda request: httpx.Response(
        200,
        json=[],
        headers={"Set-Cookie": "crm_api_session=evil; Path=/"},
    )

    response = client.get(API)

    assert response.status_code == 200, response.text
    upstream = crm_api.requests[0]
    assert "cookie" not in upstream.headers
    assert "set-cookie" not in {key.lower() for key in response.headers}
    assert "crm_api_session" not in client.cookies
    assert client.get("/api/me").status_code == 200


def test_body_cannot_override_organization_context(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    user = sign_in(client, db_session)
    member = membership_of(db_session, user.id)
    payload = {
        "kind": "individual",
        "name": "Иван",
        "phone": "+79990000000",
        "organization_id": member.organization_id + 999,
        "user_id": 999,
    }
    crm_api.handler = lambda request: httpx.Response(422, json={"detail": "Лишние поля запрещены"})

    response = client.post(API, json=payload)

    assert response.status_code == 422, response.text
    upstream = crm_api.requests[0]
    assert json.loads(upstream.content) == payload
    context = decode_context(upstream)
    assert context["org_id"] == member.organization_id
    assert context["org_id"] != payload["organization_id"]
    assert context["sub"] == str(user.id)


def test_login_cookie_alone_is_not_forwarded(
    client: TestClient, db_session: Session, crm_api: CrmApi
) -> None:
    user = sign_in(client, db_session)
    assert login(client, user.email).status_code == 200

    assert client.get(API).status_code == 200
    assert "cookie" not in crm_api.requests[0].headers
