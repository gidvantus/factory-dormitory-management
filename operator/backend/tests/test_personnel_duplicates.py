"""Дубли персонала операторки: прокси в основной API и перевод отказов (#423)."""

import json
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main_api import (
    MAIN_API_REJECTED_TOKEN_DETAIL,
    MAIN_API_UNAVAILABLE_DETAIL,
    OPERATOR_SERVICE_TOKEN_MISSING_DETAIL,
    OPERATOR_TOKEN_HEADER,
)
from app.security import UNAUTHORIZED_DETAIL
from tests.conftest import SERVICE_TOKEN, MainApi, login, respond

API = "/api"
DUPLICATES = f"{API}/personnel-duplicates"
MERGE = f"{DUPLICATES}/merge"

CARD = {
    "id": "11111111-1111-1111-1111-111111111111",
    "full_name": "Петров Сергей",
    "personnel_number": "0147",
    "alias_numbers": ["0147А"],
    "phone": "+7 900 000-00-01",
    "identity_status": "confirmed",
    "is_archived": False,
    "sources": {
        "residents": 2,
        "inflow": 1,
        "outflow": 0,
        "archive": 0,
        "custom": 0,
        "payments": 2,
    },
    "created_at": "2026-12-18T10:00:00Z",
}
GROUP = {
    "key": "1:0147",
    "value": "0147",
    "organization_id": 1,
    "cards": [CARD],
}
PAGE = {"by_number": [GROUP], "by_name": []}
MERGED = {
    "ok": True,
    "kept_id": CARD["id"],
    "removed_ids": ["22222222-2222-2222-2222-222222222222"],
    "moved": {
        "residents": 2,
        "inflow": 1,
        "outflow": 0,
        "archive": 0,
        "custom": 0,
        "payments": 2,
        "events": 3,
        "aliases": 2,
        "notes": 0,
        "plans": 0,
        "arrivals": 0,
    },
}


def test_without_session_both_routes_are_unauthorized(client: TestClient) -> None:
    responses = [
        client.get(DUPLICATES),
        client.post(MERGE, json={"keep_id": "a", "remove_ids": ["b"]}),
    ]

    assert [response.status_code for response in responses] == [401, 401]
    for response in responses:
        assert response.json() == {"detail": UNAUTHORIZED_DETAIL}


def test_list_is_proxied_with_the_service_token(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = lambda request: httpx.Response(200, json=PAGE)
    login(client)

    response = client.get(DUPLICATES)

    assert response.status_code == 200, response.text
    assert response.json() == PAGE
    request = main_api.requests[-1]
    assert request.method == "GET"
    assert request.url.path == "/api/platform/personnel/duplicates"
    assert request.headers[OPERATOR_TOKEN_HEADER] == SERVICE_TOKEN
    assert dict(request.url.params) == {}


def test_merge_forwards_keep_and_remove_ids(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = lambda request: httpx.Response(200, json=MERGED)
    login(client)
    payload = {
        "keep_id": CARD["id"],
        "remove_ids": ["22222222-2222-2222-2222-222222222222"],
    }

    response = client.post(MERGE, json=payload)

    assert response.status_code == 200, response.text
    assert response.json() == MERGED
    request = main_api.requests[-1]
    assert request.method == "POST"
    assert request.url.path == "/api/platform/personnel/duplicates/merge"
    assert request.headers[OPERATOR_TOKEN_HEADER] == SERVICE_TOKEN
    assert json.loads(request.content) == payload


@pytest.mark.parametrize(
    ("status_code", "detail"),
    [
        (404, "Карточка сотрудника не найдена"),
        (409, "Состав дублей изменился. Обновите страницу"),
        (422, "Выберите карточку для сохранения и карточки для объединения"),
    ],
)
def test_merge_refusals_are_passed_through(
    client: TestClient,
    main_api: MainApi,
    status_code: int,
    detail: str,
) -> None:
    main_api.handler = respond(detail, status_code)
    login(client)

    response = client.post(
        MERGE,
        json={"keep_id": CARD["id"], "remove_ids": ["22222222-2222-2222-2222-222222222222"]},
    )

    assert response.status_code == status_code
    assert response.json() == {"detail": detail}


def test_list_rejected_token_is_a_bad_gateway_without_logout(
    client: TestClient, main_api: MainApi
) -> None:
    main_api.handler = respond("Неверный сервисный токен", 401)
    login(client)

    response = client.get(DUPLICATES)

    assert response.status_code == 502
    assert response.json() == {"detail": MAIN_API_REJECTED_TOKEN_DETAIL}
    assert client.get(f"{API}/auth/me").status_code == 200


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(500, json={"detail": "boom"}),
        lambda request: httpx.Response(503),
    ],
)
def test_server_errors_are_a_bad_gateway(
    client: TestClient,
    main_api: MainApi,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    main_api.handler = handler
    login(client)

    response = client.get(DUPLICATES)

    assert response.status_code == 502
    assert response.json() == {"detail": MAIN_API_UNAVAILABLE_DETAIL}


def test_network_failure_is_a_bad_gateway(client: TestClient, main_api: MainApi) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("нет сети", request=request)

    main_api.handler = boom
    login(client)

    response = client.post(MERGE, json={"keep_id": "a", "remove_ids": ["b"]})

    assert response.status_code == 502
    assert response.json() == {"detail": MAIN_API_UNAVAILABLE_DETAIL}


def test_empty_token_answers_503_without_touching_the_network(
    client: TestClient, empty_token: MainApi
) -> None:
    login(client)

    responses = [
        client.get(DUPLICATES),
        client.post(MERGE, json={"keep_id": "a", "remove_ids": ["b"]}),
    ]

    assert [response.status_code for response in responses] == [503, 503]
    for response in responses:
        assert response.json() == {"detail": OPERATOR_SERVICE_TOKEN_MISSING_DETAIL}
    assert empty_token.requests == []
