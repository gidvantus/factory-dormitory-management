"""CRM-карточки: оба вида, изоляция организаций, право раздела и тексты 422."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.audit import AuditEvent
from app.models.crm import CrmCard
from app.models.organization import OrganizationMember
from tests.conftest import sign_in

API = "/api/crm/cards"
PLATFORM = "/api/platform/access-rights"
HEADERS = {"X-Operator-Token": "crm-unit-test-token"}
FORBIDDEN_DETAIL = "Доступ к разделу «CRM» отключён для вашей должности"
NOT_FOUND_DETAIL = "Карточка не найдена"


@pytest.fixture(autouse=True)
def operator_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("OPERATOR_SERVICE_TOKEN", HEADERS["X-Operator-Token"])
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def set_role(db_session: Session, user_id: int, role: str) -> None:
    member = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == user_id)
    )
    assert member is not None
    member.role = role
    db_session.commit()


def test_creates_both_kinds_and_returns_them_without_client_owned_fields(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None

    individual = client.post(
        API,
        json={
            "kind": "individual",
            "name": "  Иванов   Иван ",
            "phone": "+7 (921) 555-18-42",
            "email": "ivanov@example.com",
            "inn": None,
        },
    )
    assert individual.status_code == 201, individual.text
    body = individual.json()
    assert body["kind"] == "individual"
    assert body["name"] == "Иванов Иван"
    assert body["phone"] == "+7 (921) 555-18-42"
    assert body["email"] == "ivanov@example.com"
    assert body["inn"] is None
    assert isinstance(body["created_at"], str)

    legal = client.post(
        API,
        json={
            "kind": "legal_entity",
            "name": "ООО «Ромашка»",
            "phone": None,
            "email": "office@example.com",
            "inn": "7707083893",
        },
    )
    assert legal.status_code == 201, legal.text
    assert legal.json()["kind"] == "legal_entity"
    assert legal.json()["inn"] == "7707083893"

    card = db_session.get(CrmCard, body["id"])
    assert card is not None
    assert card.organization_id == user.active_organization_id
    assert card.created_by_id == user.id

    listed = client.get(API)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [legal.json()["id"], body["id"]]

    read = client.get(f"{API}/{body['id']}")
    assert read.status_code == 200, read.text
    assert read.json() == body


def test_list_is_ordered_by_created_at_then_id_desc(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    older = CrmCard(
        organization_id=user.active_organization_id,
        created_by_id=user.id,
        kind="individual",
        name="Старая",
        phone="+79990000001",
        created_at=now - timedelta(days=1),
    )
    first_new = CrmCard(
        organization_id=user.active_organization_id,
        created_by_id=user.id,
        kind="individual",
        name="Новая первая",
        phone="+79990000002",
        created_at=now,
    )
    second_new = CrmCard(
        organization_id=user.active_organization_id,
        created_by_id=user.id,
        kind="legal_entity",
        name="Новая вторая",
        inn="7707083893",
        created_at=now,
    )
    db_session.add_all([older, first_new, second_new])
    db_session.commit()
    db_session.refresh(older)
    db_session.refresh(first_new)
    db_session.refresh(second_new)

    response = client.get(API)

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [
        second_new.id,
        first_new.id,
        older.id,
    ]


@pytest.mark.parametrize(
    "payload,detail",
    [
        (
            {"kind": "individual", "name": "   ", "phone": "+79990000000"},
            "Укажите ФИО или наименование",
        ),
        (
            {"kind": "individual", "phone": "+79990000000"},
            "Укажите ФИО или наименование",
        ),
        (
            {"kind": "individual", "name": "Иван"},
            "Укажите телефон для физического лица",
        ),
        (
            {"kind": "individual", "name": "Иван", "phone": "  "},
            "Укажите телефон для физического лица",
        ),
        (
            {
                "kind": "individual",
                "name": "Иван",
                "phone": "+79990000000",
                "inn": "7707083893",
            },
            "ИНН указывается только для юридического лица",
        ),
        (
            {"kind": "individual", "name": "Иван", "phone": "123"},
            "Укажите номер телефона из 10–15 цифр",
        ),
        (
            {"kind": "legal_entity", "name": "ООО «Ромашка»"},
            "Укажите ИНН для юридического лица",
        ),
        (
            {"kind": "legal_entity", "name": "ООО «Ромашка»", "inn": "   "},
            "Укажите ИНН для юридического лица",
        ),
        (
            {"kind": "legal_entity", "name": "ООО «Ромашка»", "inn": "12345"},
            "ИНН должен состоять из 10 или 12 цифр",
        ),
        (
            {
                "kind": "legal_entity",
                "name": "ООО «Ромашка»",
                # Арабо-индийские цифры: `\d` их пропускает, ИНН — только ASCII.
                "inn": "٧٧٠٧٠٨٣٨٩٣",
            },
            "ИНН должен состоять из 10 или 12 цифр",
        ),
        (
            {
                "kind": "legal_entity",
                "name": "ООО «Ромашка»",
                "inn": "1234567890123",
            },
            "ИНН должен состоять из 10 или 12 цифр",
        ),
        (
            {
                "kind": "legal_entity",
                "name": "ООО «Ромашка»",
                "inn": "7707083893",
                "phone": "123",
            },
            "Укажите номер телефона из 10–15 цифр",
        ),
        (
            {
                "kind": "individual",
                "name": "Иван",
                "phone": "+79990000000",
                "email": "not-an-email",
            },
            "Укажите корректный email",
        ),
        (
            {
                "kind": "legal_entity",
                "name": "ООО «Ромашка»",
                "inn": "7707083893",
                "email": "bad@example",
            },
            "Укажите корректный email",
        ),
    ],
)
def test_validation_returns_exact_detail_text(
    client: TestClient, db_session: Session, payload: dict[str, object], detail: str
) -> None:
    sign_in(client, db_session)

    response = client.post(API, json=payload)

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize(
    "extra",
    [
        {"user_id": 1},
        {"organization_id": 1},
        {"unexpected": "поле"},
    ],
)
def test_extra_fields_are_rejected(
    client: TestClient, db_session: Session, extra: dict[str, object]
) -> None:
    sign_in(client, db_session)

    response = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000", **extra},
    )

    assert response.status_code == 422, response.text


def test_cards_of_another_organization_are_not_visible(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    created = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 201, created.text
    card_id = created.json()["id"]

    sign_in(client, db_session, email="other@example.com")

    assert client.get(API).json() == []
    foreign = client.get(f"{API}/{card_id}")
    assert foreign.status_code == 404, foreign.text
    assert foreign.json() == {"detail": NOT_FOUND_DETAIL}

    missing = client.get(f"{API}/99999")
    assert missing.status_code == 404, missing.text
    assert missing.json() == {"detail": NOT_FOUND_DETAIL}


def test_disabled_crm_returns_403_exact_detail_and_me_reflects_the_flag(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    set_role(db_session, user.id, "manager")

    assert client.get("/api/me").json()["permissions"]["crm_enabled"] is True
    patched = client.patch(f"{PLATFORM}/manager", headers=HEADERS, json={"crm_enabled": False})
    assert patched.status_code == 200, patched.text
    assert patched.json()["crm_enabled"] is False
    assert client.get("/api/me").json()["permissions"]["crm_enabled"] is False

    listed = client.get(API)
    assert listed.status_code == 403, listed.text
    assert listed.json() == {"detail": FORBIDDEN_DETAIL}

    created = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 403, created.text
    assert created.json() == {"detail": FORBIDDEN_DETAIL}

    enabled = client.patch(f"{PLATFORM}/manager", headers=HEADERS, json={"crm_enabled": True})
    assert enabled.status_code == 200, enabled.text
    assert client.get(API).status_code == 200


def test_owner_always_keeps_crm_access(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    for role in ("manager", "admin", "commandant"):
        patched = client.patch(f"{PLATFORM}/{role}", headers=HEADERS, json={"crm_enabled": False})
        assert patched.status_code == 200, patched.text

    assert client.get("/api/me").json()["permissions"]["crm_enabled"] is True
    assert client.get(API).status_code == 200
    created = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 201, created.text


def test_access_rights_list_exposes_crm_enabled(client: TestClient) -> None:
    response = client.get(PLATFORM, headers=HEADERS)

    assert response.status_code == 200, response.text
    items = response.json()
    assert [item["role"] for item in items] == ["manager", "admin", "commandant"]
    assert all(item["crm_enabled"] is True for item in items)


def test_audit_masks_crm_name_phone_and_email(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    created = client.post(
        API,
        json={
            "kind": "individual",
            "name": "Иванов Иван",
            "phone": "+7 (921) 555-18-42",
            "email": "ivanov@example.com",
        },
    )
    assert created.status_code == 201, created.text

    db_session.expire_all()
    event = db_session.scalars(
        select(AuditEvent).where(AuditEvent.path == API).order_by(AuditEvent.id.desc()).limit(1)
    ).first()
    assert event is not None

    body = event.request_body
    assert isinstance(body, dict)
    assert body["name"]["_masked"] == "И*** И***"
    assert body["phone"]["_masked"] == "+7***42"
    assert body["email"]["_masked"] == "i***@example.com"
    assert "Иванов Иван" not in str(body)
    assert "ivanov@example.com" not in str(body)

    records = [r for r in (event.changes or []) if r.get("entity") == "crm_cards"]
    name_record = next(r for r in records if r["field"] == "name")
    assert name_record["new"]["_masked"] == "И*** И***"
    assert "Иванов Иван" not in str(event.changes)
