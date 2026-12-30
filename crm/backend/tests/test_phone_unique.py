"""Уникальность телефона CRM-карточки физлица в организации (#470)."""

from fastapi.testclient import TestClient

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


def test_other_org_and_legal_entity_do_not_conflict(client: TestClient) -> None:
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


def test_patch_phone_conflict_and_self_exclusion(client: TestClient) -> None:
    first = client.post(API, headers=headers(), json=individual("+79990000001"))
    second = client.post(API, headers=headers(), json=individual("+79990000002"))
    assert first.status_code == 201 and second.status_code == 201
    first_id = first.json()["id"]
    second_id = second.json()["id"]

    conflict = client.patch(
        f"{API}/{second_id}", headers=headers(), json={"phone": "8 999 000 00 01"}
    )
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": CONFLICT}
    unchanged = client.get(f"{API}/{second_id}", headers=headers()).json()
    assert unchanged["phone"] == "+79990000002"

    renamed = client.patch(f"{API}/{first_id}", headers=headers(), json={"name": "Петров Пётр"})
    assert renamed.status_code == 200, renamed.text
    same_phone = client.patch(
        f"{API}/{first_id}", headers=headers(), json={"phone": "+7 999 000-00-01"}
    )
    assert same_phone.status_code == 200, same_phone.text
