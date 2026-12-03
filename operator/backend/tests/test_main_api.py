"""Общий слой кабинета: клиент на запрос и разбор `detail` отказа.

Слой тонкий, но именно он задаёт адрес и таймаут основного API и решает, что
вернётся клиенту из тела отказа. Тесты держат оба контракта.
"""

from collections.abc import Iterator

import httpx
import pytest

from app import main_api


def test_client_takes_the_address_and_timeout_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSettings:
        main_api_base_url = "http://main-api.test:8123"
        main_api_timeout_seconds = 2.5

    monkeypatch.setattr(main_api, "get_settings", lambda: FakeSettings())

    dependency: Iterator[httpx.Client] = main_api.main_api_client()
    client = next(dependency)

    assert str(client.base_url).rstrip("/") == "http://main-api.test:8123"
    assert client.timeout == httpx.Timeout(2.5)

    with pytest.raises(StopIteration):
        next(dependency)
    # Контекстный менеджер закрыл клиент на выходе из зависимости.
    assert client.is_closed


def test_error_detail_returns_none_on_a_non_json_body() -> None:
    response = httpx.Response(
        502, text="<html>bad gateway</html>", headers={"content-type": "text/html"}
    )

    assert main_api.error_detail(response) is None


def test_error_detail_returns_none_when_the_body_is_not_an_object() -> None:
    response = httpx.Response(422, json=["не объект"])

    assert main_api.error_detail(response) is None


def test_error_detail_returns_the_detail_verbatim() -> None:
    response = httpx.Response(422, json={"detail": [{"msg": "обязательное поле"}]})

    assert main_api.error_detail(response) == [{"msg": "обязательное поле"}]
