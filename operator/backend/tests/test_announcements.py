"""Объявления в кабинете оператора: прокси в основной API и перевод отказов.

Сети нет: HTTP-клиент строится на `httpx.MockTransport` (см. `tests/conftest.py`),
поэтому проверяется ровно то, что кабинет отправляет наверх и что возвращает
вниз. Тексты отказов данных приходят из основного API и обязаны дойти дословно.
"""

import json
from typing import Any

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
ANNOUNCEMENTS = f"{API}/announcements"
MAIN_API_ANNOUNCEMENTS = "/api/platform/announcements"
MAIN_API_ANNOUNCEMENTS_ALL = f"{MAIN_API_ANNOUNCEMENTS}/all"

ANNOUNCEMENT = {
    "id": 3,
    "title": "Плановое собрание",
    "text": "В субботу в 10:00 в холле первого этажа.",
    "published_at": None,
    "expires_at": None,
    "is_active": True,
    "author_id": 1,
    "organization_id": None,
    "created_at": "2026-12-17T10:00:00Z",
    "updated_at": "2026-12-17T10:00:00Z",
}
PAGE: dict[str, Any] = {"items": [ANNOUNCEMENT], "total": 1}


# --- Сессия кабинета --------------------------------------------------------


def test_without_session_every_route_is_unauthorized(client: TestClient) -> None:
    """Сессия кабинета обязательна — сервисный токен её не заменяет."""
    responses = [
        client.get(ANNOUNCEMENTS),
        client.post(ANNOUNCEMENTS, json={"title": "Текст", "text": "Текст"}),
        client.patch(f"{ANNOUNCEMENTS}/3", json={"is_active": False}),
    ]
    assert [response.status_code for response in responses] == [401] * 3
    for response in responses:
        assert response.json() == {"detail": UNAUTHORIZED_DETAIL}


# --- Список -----------------------------------------------------------------


def test_list_is_proxied(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = lambda request: httpx.Response(200, json=PAGE)
    login(client)

    response = client.get(ANNOUNCEMENTS, params={"limit": 10, "offset": 20})

    assert response.status_code == 200, response.text
    assert response.json() == PAGE
    request = main_api.requests[-1]
    assert request.method == "GET"
    # Оператор видит весь реестр (включая снятые и истёкшие), поэтому идёт в `/all`.
    assert request.url.path == MAIN_API_ANNOUNCEMENTS_ALL
    assert request.url.params["limit"] == "10"
    assert request.url.params["offset"] == "20"
    # Кабинет доказывает основному API, что он кабинет, только этим заголовком.
    assert request.headers[OPERATOR_TOKEN_HEADER] == SERVICE_TOKEN


# --- Создание ---------------------------------------------------------------


def test_create_forwards_the_body(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = lambda request: httpx.Response(200, json=ANNOUNCEMENT)
    login(client)

    response = client.post(ANNOUNCEMENTS, json={"title": "Текст", "text": "Текст"})

    assert response.status_code == 200, response.text
    assert response.json() == ANNOUNCEMENT
    request = main_api.requests[-1]
    assert request.method == "POST"
    assert request.url.path == MAIN_API_ANNOUNCEMENTS
    assert json.loads(request.content) == {"title": "Текст", "text": "Текст"}
    assert OPERATOR_TOKEN_HEADER in request.headers


# --- Правка -----------------------------------------------------------------


def test_patch_forwards_only_the_fields_it_was_given(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = lambda request: httpx.Response(200, json=ANNOUNCEMENT)
    login(client)

    response = client.patch(f"{ANNOUNCEMENTS}/3", json={"is_active": False})

    assert response.status_code == 200, response.text
    assert response.json() == ANNOUNCEMENT
    request = main_api.requests[-1]
    assert request.method == "PATCH"
    assert request.url.path == f"{MAIN_API_ANNOUNCEMENTS}/3"
    # Отсутствующие поля наверх не уходят.
    assert json.loads(request.content) == {"is_active": False}


# --- Перевод отказов основного API ------------------------------------------


def test_data_refusals_are_passed_through(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = respond("Объявление не найдено", 404)
    login(client)

    response = client.patch(f"{ANNOUNCEMENTS}/3", json={"is_active": False})

    assert response.status_code == 404
    assert response.json() == {"detail": "Объявление не найдено"}


def test_validation_refusals_are_passed_through(client: TestClient, main_api: MainApi) -> None:
    """Текст `422` основного API (ошибки полей) доходит до фронтенда дословно."""
    errors = [{"loc": ["body", "title"], "msg": "Value error, Укажите заголовок"}]
    main_api.handler = respond(errors, 422)
    login(client)

    response = client.post(ANNOUNCEMENTS, json={"title": "", "text": "Текст"})

    assert response.status_code == 422
    assert response.json() == {"detail": errors}


def test_rejected_token_is_a_bad_gateway(client: TestClient, main_api: MainApi) -> None:
    """401 основного API — это 502, а не разлогин оператора."""
    main_api.handler = respond("Неверный сервисный токен", 401)
    login(client)

    response = client.get(ANNOUNCEMENTS)

    assert response.status_code == 502
    assert response.json() == {"detail": MAIN_API_REJECTED_TOKEN_DETAIL}
    assert client.get(f"{API}/auth/me").status_code == 200


def test_server_errors_are_a_bad_gateway(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = lambda request: httpx.Response(500, json={"detail": "boom"})
    login(client)

    response = client.get(ANNOUNCEMENTS)

    assert response.status_code == 502
    assert response.json() == {"detail": MAIN_API_UNAVAILABLE_DETAIL}


# --- Настройка кабинета -----------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("get", ANNOUNCEMENTS, None),
        ("post", ANNOUNCEMENTS, {"title": "Текст", "text": "Текст"}),
        ("patch", f"{ANNOUNCEMENTS}/3", {"is_active": False}),
    ],
)
def test_empty_token_answers_503_without_touching_the_network(
    client: TestClient, empty_token: MainApi, method: str, path: str, payload: dict[str, Any]
) -> None:
    """Пустой секрет — настройка кабинета, а не отказ данных: 503 и сети нет."""
    login(client)

    response = client.request(method, path, json=payload)

    assert response.status_code == 503
    assert response.json() == {"detail": OPERATOR_SERVICE_TOKEN_MISSING_DETAIL}
    assert empty_token.requests == []
