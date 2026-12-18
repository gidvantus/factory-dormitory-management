"""Платформенные ручки дублей персонала: сервисный токен и контракт (#423)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.personnel import Employee
from app.personnel_merge import (
    CARD_NOT_FOUND_DETAIL,
    CHOOSE_CARDS_DETAIL,
    DUPLICATES_CHANGED_DETAIL,
)
from app.security import INVALID_OPERATOR_TOKEN_DETAIL
from tests.conftest import sign_in

PLATFORM = "/api/platform/personnel"
SERVICE_TOKEN = "unit-test-operator-service-token"
OPERATOR_HEADERS = {"X-Operator-Token": SERVICE_TOKEN}
WRONG_HEADERS = {"X-Operator-Token": "not-the-token"}


@pytest.fixture
def operator_token(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("OPERATOR_SERVICE_TOKEN", SERVICE_TOKEN)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


@pytest.fixture
def empty_operator_token(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("OPERATOR_SERVICE_TOKEN", "")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def duplicate_pair(
    client: TestClient, db_session: Session, number: str = "0147"
) -> tuple[str, str]:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    first = Employee(
        organization_id=user.active_organization_id,
        full_name="Петров Сергей",
        personnel_number=number,
        identity_status="confirmed",
    )
    second = Employee(
        organization_id=user.active_organization_id,
        full_name="Петров Сергей",
        personnel_number=number,
        identity_status="confirmed",
    )
    db_session.add_all([first, second])
    db_session.commit()
    return first.id, second.id


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", f"{PLATFORM}/duplicates"),
        ("post", f"{PLATFORM}/duplicates/merge"),
    ],
)
def test_every_route_is_closed_without_the_service_token(
    client: TestClient, operator_token: None, method: str, path: str
) -> None:
    """Cookie основного кабинета сервисный токен не заменяет."""
    payload = {"keep_id": "a", "remove_ids": ["b"]} if method == "post" else None
    response = client.request(method, path, json=payload)

    assert response.status_code == 401
    assert response.json() == {"detail": INVALID_OPERATOR_TOKEN_DETAIL}


@pytest.mark.parametrize(
    ("headers", "fixture_name"),
    [
        ({}, "operator_token"),
        (WRONG_HEADERS, "operator_token"),
        (OPERATOR_HEADERS, "empty_operator_token"),
    ],
)
def test_missing_wrong_and_empty_token_are_identical_refusals(
    client: TestClient,
    request: pytest.FixtureRequest,
    headers: dict[str, str],
    fixture_name: str,
) -> None:
    request.getfixturevalue(fixture_name)

    response = client.get(f"{PLATFORM}/duplicates", headers=headers)

    assert response.status_code == 401
    assert response.json() == {"detail": INVALID_OPERATOR_TOKEN_DETAIL}


def test_list_returns_the_documented_contract_fields(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    first, second = duplicate_pair(client, db_session)

    response = client.get(f"{PLATFORM}/duplicates", headers=OPERATOR_HEADERS)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"by_number", "by_name"}
    assert len(body["by_number"]) == 1
    group = body["by_number"][0]
    assert set(group) == {"key", "value", "organization_id", "cards"}
    assert group["value"] == "0147"
    assert {card["id"] for card in group["cards"]} == {first, second}
    for card in group["cards"]:
        assert set(card) == {
            "id",
            "full_name",
            "personnel_number",
            "alias_numbers",
            "phone",
            "identity_status",
            "is_archived",
            "sources",
            "created_at",
        }
        assert set(card["sources"]) == {
            "residents",
            "inflow",
            "outflow",
            "archive",
            "custom",
            "payments",
        }
    assert len(body["by_name"]) == 1


def test_merge_returns_the_documented_contract_fields(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    first, second = duplicate_pair(client, db_session)

    response = client.post(
        f"{PLATFORM}/duplicates/merge",
        headers=OPERATOR_HEADERS,
        json={"keep_id": first, "remove_ids": [second]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"ok", "kept_id", "removed_ids", "moved"}
    assert body["ok"] is True
    assert body["kept_id"] == first
    assert body["removed_ids"] == [second]
    assert set(body["moved"]) == {
        "residents",
        "inflow",
        "outflow",
        "archive",
        "custom",
        "payments",
        "events",
        "aliases",
        "notes",
        "plans",
        "arrivals",
    }


def test_merge_refusals_are_passed_with_contract_details(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    first, second = duplicate_pair(client, db_session)

    invalid = client.post(
        f"{PLATFORM}/duplicates/merge",
        headers=OPERATOR_HEADERS,
        json={"keep_id": first, "remove_ids": []},
    )
    assert invalid.status_code == 422
    assert invalid.json() == {"detail": CHOOSE_CARDS_DETAIL}

    missing = client.post(
        f"{PLATFORM}/duplicates/merge",
        headers=OPERATOR_HEADERS,
        json={"keep_id": "no-such-card", "remove_ids": [second]},
    )
    assert missing.status_code == 404
    assert missing.json() == {"detail": CARD_NOT_FOUND_DETAIL}

    third = Employee(
        organization_id=(
            db_session.get(Employee, first).organization_id  # type: ignore[union-attr]
        ),
        full_name="Другой Человек",
        personnel_number="9999",
        identity_status="confirmed",
    )
    db_session.add(third)
    db_session.commit()
    conflict = client.post(
        f"{PLATFORM}/duplicates/merge",
        headers=OPERATOR_HEADERS,
        json={"keep_id": first, "remove_ids": [third.id]},
    )
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": DUPLICATES_CHANGED_DETAIL}
