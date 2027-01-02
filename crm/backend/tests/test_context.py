"""Служебный контекст: токен, подпись, срок, claims и health без контекста."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from tests.conftest import (
    TEST_SERVICE_TOKEN,
    make_context,
    make_headers,
)

API = "/api/crm/cards"
DETAIL = "Требуется служебный контекст"


def assert_unauthorized(client: TestClient, headers: dict[str, str]) -> None:
    response = client.get(API, headers=headers)
    assert response.status_code == 401, response.text
    assert response.json() == {"detail": DETAIL}


def test_health_is_open_without_context(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "ok"}


def test_missing_headers_are_rejected(client: TestClient) -> None:
    assert_unauthorized(client, {})
    assert_unauthorized(client, {"X-CRM-Service-Token": TEST_SERVICE_TOKEN})
    assert_unauthorized(client, {"X-CRM-Context": make_context()})


def test_wrong_service_token_is_rejected(client: TestClient) -> None:
    assert_unauthorized(
        client,
        {"X-CRM-Service-Token": "wrong-token", "X-CRM-Context": make_context()},
    )
    assert_unauthorized(
        client,
        {"X-CRM-Service-Token": TEST_SERVICE_TOKEN + "x", "X-CRM-Context": make_context()},
    )


def test_context_with_foreign_signature_is_rejected(client: TestClient) -> None:
    token = make_context(secret="another-secret-value-0123456789-abcdef")
    assert_unauthorized(client, {"X-CRM-Service-Token": TEST_SERVICE_TOKEN, "X-CRM-Context": token})


def test_expired_context_is_rejected(client: TestClient) -> None:
    expired = datetime.now(UTC) - timedelta(seconds=5)
    token = make_context(now=expired - timedelta(seconds=60), ttl_seconds=60)
    assert_unauthorized(client, {"X-CRM-Service-Token": TEST_SERVICE_TOKEN, "X-CRM-Context": token})


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "other-service"},
        {"aud": "other-audience"},
    ],
)
def test_wrong_issuer_or_audience_is_rejected(
    client: TestClient, overrides: dict[str, object]
) -> None:
    token = make_context(overrides=overrides)
    assert_unauthorized(client, {"X-CRM-Service-Token": TEST_SERVICE_TOKEN, "X-CRM-Context": token})


@pytest.mark.parametrize(
    "claim",
    ["sub", "org_id", "role", "role_id", "permissions", "impersonated", "iss", "aud", "exp"],
)
def test_missing_required_claim_is_rejected(client: TestClient, claim: str) -> None:
    token = make_context(omit=(claim,))
    assert_unauthorized(client, {"X-CRM-Service-Token": TEST_SERVICE_TOKEN, "X-CRM-Context": token})


@pytest.mark.parametrize(
    "overrides",
    [
        {"sub": "not-a-number"},
        {"sub": 42},
        {"org_id": "42"},
        {"org_id": True},
        {"role": 42},
        {"role_id": "42"},
        {"role_id": 0},
        {"role_id": -1},
        {"role_id": True},
        {"role_id": 42.5},
        {"permissions": []},
        {"permissions": {"crm_individual": "edit"}},
        {"permissions": {"crm_individual": True, "crm_legal_entity": "edit"}},
        {"permissions": {"crm_individual": "yes", "crm_legal_entity": "edit"}},
        {"impersonated": "false"},
    ],
)
def test_malformed_claims_are_rejected(client: TestClient, overrides: dict[str, object]) -> None:
    token = make_context(overrides=overrides)
    assert_unauthorized(client, {"X-CRM-Service-Token": TEST_SERVICE_TOKEN, "X-CRM-Context": token})


def test_valid_context_is_accepted_without_cookie(client: TestClient) -> None:
    response = client.get(API, headers=make_headers())

    assert response.status_code == 200, response.text
    assert response.json() == []


@pytest.mark.parametrize("role_id", [None, 42])
def test_valid_role_id_null_or_positive_is_accepted(
    client: TestClient, role_id: int | None
) -> None:
    response = client.get(API, headers=make_headers(role_id=role_id))

    assert response.status_code == 200, response.text
    assert response.json() == []
