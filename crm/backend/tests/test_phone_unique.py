"""Уникальность телефона CRM-карточки физлица в организации (#470)."""

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.crm import CrmCard, CrmEvent
from tests.conftest import make_headers

API = "/api/crm/cards"
ORG = 101
CONFLICT = "Карточка с этим телефоном уже существует"


def headers(**overrides: object) -> dict[str, str]:
    data: dict[str, object] = {"user_id": 17, "organization_id": ORG, "role": "manager"}
    data.update(overrides)
    return make_headers(**data)


def individual(phone: str, **extra: object) -> dict[str, object]:
    return {"kind": "individual", "name": "Иванов Иван", "phone": phone, **extra}


def test_duplicate_phone_variants_conflict_and_archived_occupies(client: TestClient) -> None:
    created = client.post(API, headers=headers(), json=individual("+7 (921) 555-18-42"))
    assert created.status_code == 201, created.text
    card_id = created.json()["id"]

    for phone in ("89215551842", "8 (921) 555-18-42", "+79215551842"):
        response = client.post(API, headers=headers(), json=individual(phone))
        assert response.status_code == 409, response.text
        assert response.json() == {"detail": CONFLICT}
    listed = client.get(API, headers=headers()).json()
    assert len(listed) == 1

    archived = client.patch(f"{API}/{card_id}", headers=headers(), json={"is_archived": True})
    assert archived.status_code == 200
    duplicate = client.post(API, headers=headers(), json=individual("79215551842"))
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": CONFLICT}


def test_other_org_and_legal_entity_do_not_conflict(
    client: TestClient, db_session: Session
) -> None:
    first = client.post(API, headers=headers(), json=individual("+79990000001"))
    assert first.status_code == 201
    other = client.post(
        API, headers=headers(organization_id=ORG + 1), json=individual("+79990000001")
    )
    assert other.status_code == 201, other.text
    legal = client.post(
        API,
        headers=headers(),
        json={
            "kind": "legal_entity",
            "name": "ООО «Ромашка»",
            "phone": "+79990000001",
            "inn": "7707083893",
        },
    )
    assert legal.status_code == 201, legal.text
    second_legal = client.post(
        API,
        headers=headers(),
        json={
            "kind": "legal_entity",
            "name": "ООО «Лютик»",
            "phone": "+79990000002",
            "inn": "7707083894",
        },
    )
    assert second_legal.status_code == 201, second_legal.text

    stored = db_session.scalars(
        select(CrmCard.phone_normalized).where(CrmCard.kind == "legal_entity")
    ).all()
    assert stored == [None, None]


def test_patch_phone_conflict_is_atomic_and_self_exclusion_works(client: TestClient) -> None:
    first = client.post(API, headers=headers(), json=individual("+79990000001"))
    second = client.post(API, headers=headers(), json=individual("+79990000002"))
    assert first.status_code == 201 and second.status_code == 201
    first_id = first.json()["id"]
    second_id = second.json()["id"]
    second_url = f"{API}/{second_id}"
    history = client.get(second_url + "/history", headers=headers()).json()

    conflict = client.patch(
        second_url,
        headers=headers(),
        json={"name": "Пётр Петров", "phone": "8 999 000 00 01"},
    )
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": CONFLICT}
    assert client.get(second_url, headers=headers()).json() == second.json()
    assert client.get(second_url + "/history", headers=headers()).json() == history

    renamed = client.patch(f"{API}/{first_id}", headers=headers(), json={"name": "Петров Пётр"})
    assert renamed.status_code == 200, renamed.text
    same_phone = client.patch(
        f"{API}/{first_id}", headers=headers(), json={"phone": "+7 999 000-00-01"}
    )
    assert same_phone.status_code == 200, same_phone.text


@pytest.mark.parametrize(
    "phone,normalized",
    [("+1 (212) 555-0101", "12125550101"), ("8 123 456 789 012", "8123456789012")],
)
def test_patch_reserves_new_phone_and_releases_old(
    client: TestClient, db_session: Session, phone: str, normalized: str
) -> None:
    card = client.post(API, headers=headers(), json=individual("+79990000001"))
    assert card.status_code == 201, card.text
    card_id = card.json()["id"]
    updated = client.patch(f"{API}/{card_id}", headers=headers(), json={"phone": phone})
    assert updated.status_code == 200, updated.text
    assert updated.json()["phone"] == phone
    assert "phone_normalized" not in updated.json()
    stored = db_session.get(CrmCard, card_id)
    assert stored and stored.phone_normalized == normalized

    released = client.post(API, headers=headers(), json=individual("+79990000001"))
    assert released.status_code == 201, released.text
    duplicate = client.post(API, headers=headers(), json=individual(normalized))
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": CONFLICT}


def test_unique_index_handles_race_on_create_and_update(
    client: TestClient, db_session: Session
) -> None:
    current = client.post(API, headers=headers(), json=individual("+79990000001"))
    assert current.status_code == 201, current.text
    current_id = current.json()["id"]
    payload = individual("+79990000002")
    assert client.post(API, headers=headers(), json=payload).status_code == 201
    cards = client.get(API, headers=headers()).json()
    events = db_session.scalars(select(CrmEvent.id)).all()

    # Предварительная проверка пропускает запрос: номер занял конкурент между
    # проверкой и записью, поэтому сработать должен только уникальный индекс.
    with patch("app.api.cards._phone_taken", return_value=False):
        created = client.post(API, headers=headers(), json=payload)
        assert created.status_code == 409
        assert created.json() == {"detail": CONFLICT}
        updated = client.patch(
            f"{API}/{current_id}",
            headers=headers(),
            json={"name": "Анна", "phone": "8 999 000 00 02"},
        )
        assert updated.status_code == 409
        assert updated.json() == {"detail": CONFLICT}

    assert client.get(API, headers=headers()).json() == cards
    assert db_session.scalars(select(CrmEvent.id)).all() == events
