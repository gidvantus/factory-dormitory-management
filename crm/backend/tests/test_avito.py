"""Клиент Avito Job: токен, пагинация, ошибки и бюджет времени."""

from datetime import date
from time import monotonic
from typing import Any

import httpx
import pytest

from app import avito

REAL_CLIENT = httpx.Client


def install_transport(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[httpx.Request]:
    requests: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    transport = httpx.MockTransport(wrapped)

    def client_factory(*args: Any, **kwargs: Any) -> httpx.Client:
        return REAL_CLIENT(
            transport=transport,
            base_url=kwargs.get("base_url"),
            timeout=kwargs.get("timeout"),
        )

    monkeypatch.setattr(avito.httpx, "Client", client_factory)
    return requests


def test_token_requested_once_and_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "tok"})
        assert request.headers["Authorization"] == "Bearer tok"
        if request.url.path == avito.GET_IDS_PATH:
            return httpx.Response(200, json={"applies": [{"id": "a1"}]})
        return httpx.Response(200, json={"applies": [{"id": "a1"}]})

    requests = install_transport(monkeypatch, handler)
    client = avito.AvitoClient("client", "secret", base_url="https://avito.test")

    assert client.get_ids(date(2026, 1, 2)) == [{"id": "a1"}]
    assert client.get_by_ids(["a1"]) == [{"id": "a1"}]

    token_requests = [r for r in requests if r.url.path == "/token"]
    assert len(token_requests) == 1
    token = token_requests[0]
    assert token.method == "POST"
    assert token.headers["Content-Type"] == "application/x-www-form-urlencoded"
    body = token.content.decode("utf-8")
    assert "grant_type=client_credentials" in body
    assert "client_id=client" in body
    assert "client_secret=secret" in body

    ids_request = next(r for r in requests if r.url.path == avito.GET_IDS_PATH)
    assert ids_request.url.params["updatedAtFrom"] == "2026-01-02"
    assert "cursor" not in ids_request.url.params
    by_ids = next(r for r in requests if r.url.path == avito.GET_BY_IDS_PATH)
    assert by_ids.content == b'{"ids":["a1"]}'


def test_cursor_passed(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = install_transport(
        monkeypatch,
        lambda request: (
            httpx.Response(200, json={"access_token": "tok"})
            if request.url.path == "/token"
            else httpx.Response(200, json={"applies": []})
        ),
    )
    client = avito.AvitoClient("client", "secret", base_url="https://avito.test")
    client.get_ids("2026-01-02", cursor="prev")
    ids_request = next(r for r in requests if r.url.path == avito.GET_IDS_PATH)
    assert ids_request.url.params["cursor"] == "prev"


@pytest.mark.parametrize(
    ("status", "error_type", "detail"),
    [
        (400, avito.AvitoError, avito.TOKEN_DETAIL),
        (401, avito.AvitoError, avito.TOKEN_DETAIL),
        (403, avito.AvitoError, avito.TOKEN_DETAIL),
        (429, avito.AvitoRateLimitError, avito.RATE_LIMIT_DETAIL),
        (500, avito.AvitoError, avito.AVITO_ERROR_DETAIL),
    ],
)
def test_token_status_errors(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    error_type: type[Exception],
    detail: str,
) -> None:
    install_transport(monkeypatch, lambda request: httpx.Response(status, json={}))
    client = avito.AvitoClient("client", "bad", base_url="https://avito.test")
    with pytest.raises(error_type) as error:
        client.get_ids("2026-01-02")
    assert error.value.detail == detail


def test_api_429_and_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "tok"})
        return httpx.Response(429, json={})

    install_transport(monkeypatch, handler)
    client = avito.AvitoClient("client", "secret", base_url="https://avito.test")
    with pytest.raises(avito.AvitoRateLimitError) as error:
        client.get_ids("2026-01-02")
    assert error.value.detail == avito.RATE_LIMIT_DETAIL

    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    install_transport(monkeypatch, fail)
    client = avito.AvitoClient("client", "secret", base_url="https://avito.test")
    with pytest.raises(avito.AvitoError) as network:
        client.get_ids("2026-01-02")
    assert network.value.detail == avito.NETWORK_DETAIL


def test_deadline_timeout_message(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    install_transport(monkeypatch, slow)
    client = avito.AvitoClient(
        "client",
        "secret",
        base_url="https://avito.test",
        deadline=monotonic() + 5,
    )
    with pytest.raises(avito.AvitoTimeoutError) as error:
        client.get_ids("2026-01-02")
    assert error.value.detail == avito.TIMEOUT_DETAIL

    expired = avito.AvitoClient(
        "client", "secret", base_url="https://avito.test", deadline=monotonic() - 1
    )
    with pytest.raises(avito.AvitoTimeoutError) as error:
        expired.get_ids("2026-01-02")
    assert error.value.detail == avito.TIMEOUT_DETAIL


def test_bad_payload_returns_avito_error(monkeypatch: pytest.MonkeyPatch) -> None:
    install_transport(
        monkeypatch,
        lambda request: (
            httpx.Response(200, json={"access_token": "tok"})
            if request.url.path == "/token"
            else httpx.Response(200, json={"unexpected": []})
        ),
    )
    client = avito.AvitoClient("client", "secret", base_url="https://avito.test")
    with pytest.raises(avito.AvitoError) as error:
        client.get_ids("2026-01-02")
    assert error.value.detail == avito.AVITO_ERROR_DETAIL
