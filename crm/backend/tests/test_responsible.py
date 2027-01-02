"""Ответственный сотрудник, настройка роли и ограничение видимости лидов (#479)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_headers

ROLE_URL = "/api/crm/responsible-role"
SETTINGS_URL = "/api/crm/settings"
CARDS = "/api/crm/cards"
ROLE_REQUIRED = "Выберите роль из списка"
RESPONSIBLE_REQUIRED = "Укажите ответственного сотрудника"
CARD_NOT_FOUND = "Карточка не найдена"
EDIT_FORBIDDEN = "Нет права на изменение раздела «CRM — физические лица»"

ALICE = make_headers(user_id=8, overrides={"author": "Орлова Анна Петровна"})
EDIT_ONLY = {"crm_individual": "edit", "crm_legal_entity": "edit"}
VIEW_ONLY = {"crm_individual": "view", "crm_legal_entity": "view"}
CONTACT = {"name": "Иванов Пётр", "kind": "individual", "phone": "+79990000001"}


def restricted_context(user_id: int = 21, role_id: int = 42) -> dict[str, str]:
    return make_headers(
        user_id=user_id,
        role="manager",
        role_id=role_id,
        permissions=EDIT_ONLY,
        overrides={"author": "Сотрудник Ответственный"},
    )


_next_phone = 100


def create_card(client: TestClient, headers: dict[str, str], **extra: Any) -> dict[str, Any]:
    global _next_phone
    _next_phone += 1
    payload = {**CONTACT, "phone": f"+7999000{_next_phone:04d}", **extra}
    response = client.post(CARDS, headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_role_get_put_and_settings_preserve_role(client: TestClient) -> None:
    assert client.get(ROLE_URL, headers=ALICE).json() == {"role_id": None}

    saved = client.put(ROLE_URL, headers=ALICE, json={"role_id": 7})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"role_id": 7}
    assert client.get(ROLE_URL, headers=ALICE).json() == {"role_id": 7}

    settings = client.get(SETTINGS_URL, headers=ALICE).json()
    assert settings.pop("author") == "Орлова Анна Петровна"
    assert settings["revision"] == 0
    assert all(field["id"] != "manager" for field in settings["fields"])
    settings["fields"].append({"id": "city", "title": "Город", "format": "text"})
    settings["tile_field_ids"] = ["city"]
    updated = client.put(SETTINGS_URL, headers=ALICE, json=settings)
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == 1
    assert client.get(ROLE_URL, headers=ALICE).json() == {"role_id": 7}
    stored_settings = client.get(SETTINGS_URL, headers=ALICE).json()
    assert stored_settings["fields"] == settings["fields"]
    assert stored_settings["tile_field_ids"] == ["city"]

    cleared = client.put(ROLE_URL, headers=ALICE, json={"role_id": None})
    assert cleared.status_code == 200 and cleared.json() == {"role_id": None}
    assert client.get(ROLE_URL, headers=ALICE).json() == {"role_id": None}
    stored_settings = client.get(SETTINGS_URL, headers=ALICE).json()
    assert stored_settings["revision"] == 1
    assert stored_settings["fields"] == settings["fields"]


def test_role_put_on_existing_settings_keeps_revision_fields_and_tiles(client: TestClient) -> None:
    settings = client.get(SETTINGS_URL, headers=ALICE).json()
    settings.pop("author")
    settings["fields"].append({"id": "city", "title": "Город", "format": "text"})
    settings["tile_field_ids"] = ["city"]
    assert client.put(SETTINGS_URL, headers=ALICE, json=settings).status_code == 200
    before = client.get(SETTINGS_URL, headers=ALICE).json()

    response = client.put(ROLE_URL, headers=ALICE, json={"role_id": 9})
    assert response.status_code == 200
    after = client.get(SETTINGS_URL, headers=ALICE).json()
    assert after == before


def test_role_validation_and_permissions(client: TestClient) -> None:
    assert client.put(ROLE_URL, headers=ALICE, json={"role_id": 0}).status_code == 422
    assert client.put(ROLE_URL, headers=ALICE, json={"role_id": 0}).json() == {
        "detail": ROLE_REQUIRED
    }
    assert client.put(ROLE_URL, headers=ALICE, json={"role_id": -3}).status_code == 422
    too_big = client.put(ROLE_URL, headers=ALICE, json={"role_id": 10**12})
    assert too_big.status_code == 422
    assert too_big.json() == {"detail": ROLE_REQUIRED}
    assert client.put(ROLE_URL, headers=ALICE, json={}).status_code == 422
    assert client.put(ROLE_URL, headers=ALICE, json={"role_id": "1"}).status_code == 422
    extra = client.put(ROLE_URL, headers=ALICE, json={"role_id": 1, "extra": True})
    assert extra.status_code == 422

    view_headers = make_headers(permissions=VIEW_ONLY, overrides={"author": "Читатель"})
    assert client.get(ROLE_URL, headers=view_headers).status_code == 200
    denied = client.put(ROLE_URL, headers=view_headers, json={"role_id": 7})
    assert denied.status_code == 403
    assert denied.json() == {"detail": EDIT_FORBIDDEN}
    no_crm = make_headers(
        permissions={"crm_individual": "none", "crm_legal_entity": "none"},
        overrides={"author": "Без CRM"},
    )
    assert client.get(ROLE_URL, headers=no_crm).status_code == 403


def test_card_responsible_create_patch_clear_and_history(client: TestClient) -> None:
    plain = create_card(client, ALICE)
    assert plain["responsible_user_id"] is None
    assert plain["responsible_name"] is None

    cleared = create_card(client, ALICE, responsible_user_id=None, responsible_name=None)
    assert cleared["responsible_user_id"] is None and cleared["responsible_name"] is None

    created = create_card(
        client,
        ALICE,
        responsible_user_id=5,
        responsible_name="  Иванов   Иван ",
    )
    assert created["responsible_user_id"] == 5
    assert created["responsible_name"] == "Иванов Иван"
    url = f"{CARDS}/{created['id']}"

    changed = client.patch(
        url,
        headers=ALICE,
        json={"responsible_user_id": 6, "responsible_name": "Петров Пётр", "revision": 1},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["responsible_user_id"] == 6
    assert changed.json()["responsible_name"] == "Петров Пётр"

    listed = client.get(f"{url}/history", headers=ALICE).json()
    events = [item for item in listed if item.get("field", {}).get("id") == "responsible"]
    assert len(events) == 1
    assert events[0]["field"] == {"id": "responsible", "title": "Ответственный", "format": "text"}
    assert events[0]["before"] == "Иванов Иван"
    assert events[0]["after"] == "Петров Пётр"

    unchanged = client.patch(url, headers=ALICE, json={"name": "Иванов Пётр"})
    assert unchanged.status_code == 200
    history = client.get(f"{url}/history", headers=ALICE).json()
    assert sum(1 for item in history if item.get("field", {}).get("id") == "responsible") == 1

    removed = client.patch(url, headers=ALICE, json={"responsible_user_id": None})
    assert removed.status_code == 200, removed.text
    assert removed.json()["responsible_user_id"] is None
    assert removed.json()["responsible_name"] is None
    history = client.get(f"{url}/history", headers=ALICE).json()
    events = [item for item in history if item.get("field", {}).get("id") == "responsible"]
    assert len(events) == 2
    assert events[0]["before"] == "Петров Пётр" and events[0]["after"] == ""

    again = client.patch(
        url,
        headers=ALICE,
        json={"responsible_user_id": 6, "responsible_name": "Петров Пётр"},
    )
    assert again.status_code == 200
    assert again.json()["responsible_name"] == "Петров Пётр"
    assert client.patch(url, headers=ALICE, json={"responsible_user_id": None}).status_code == 200


@pytest.mark.parametrize(
    "payload",
    [
        {"responsible_name": "Иванов Иван"},
        {"responsible_user_id": 5},
        {"responsible_user_id": 5, "responsible_name": None},
        {"responsible_user_id": 5, "responsible_name": "   "},
        {"responsible_user_id": 5, "responsible_name": "Иванов\x00Иван"},
        {"responsible_user_id": 5, "responsible_name": "я" * 256},
        {"responsible_user_id": 0, "responsible_name": "Иванов Иван"},
        {"responsible_user_id": -1, "responsible_name": "Иванов Иван"},
        {"responsible_user_id": 10**12, "responsible_name": "Иванов Иван"},
    ],
)
def test_card_responsible_pair_validation(client: TestClient, payload: dict[str, object]) -> None:
    response = client.post(CARDS, headers=ALICE, json={**CONTACT, **payload})
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": RESPONSIBLE_REQUIRED}

    card = create_card(client, ALICE)
    patched = client.patch(f"{CARDS}/{card['id']}", headers=ALICE, json=payload)
    assert patched.status_code == 422, patched.text
    assert patched.json() == {"detail": RESPONSIBLE_REQUIRED}


def test_create_rejects_name_without_id_and_patch_clears_name_with_null_id(
    client: TestClient,
) -> None:
    response = client.post(
        CARDS,
        headers=ALICE,
        json={**CONTACT, "responsible_user_id": None, "responsible_name": "Иванов Иван"},
    )
    assert response.status_code == 422
    assert response.json() == {"detail": RESPONSIBLE_REQUIRED}

    card = create_card(client, ALICE, responsible_user_id=5, responsible_name="Иванов Иван")
    cleared = client.patch(
        f"{CARDS}/{card['id']}",
        headers=ALICE,
        json={"responsible_user_id": None, "responsible_name": "Иванов Иван"},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["responsible_user_id"] is None
    assert cleared.json()["responsible_name"] is None


def test_card_responsible_patch_requires_explicit_name_with_id(client: TestClient) -> None:
    card = create_card(client, ALICE, responsible_user_id=5, responsible_name="Иванов Иван")
    url = f"{CARDS}/{card['id']}"
    for payload in (
        {"responsible_user_id": 6},
        {"responsible_user_id": 6, "responsible_name": None},
        {"responsible_user_id": 6, "responsible_name": "  "},
        {"responsible_name": "Петров Пётр"},
    ):
        response = client.patch(url, headers=ALICE, json=payload)
        assert response.status_code == 422, payload
        assert response.json() == {"detail": RESPONSIBLE_REQUIRED}
    assert client.get(url, headers=ALICE).json()["responsible_user_id"] == 5


def test_archived_card_rejects_responsible_patch(client: TestClient) -> None:
    card = create_card(client, ALICE, responsible_user_id=5, responsible_name="Иванов Иван")
    url = f"{CARDS}/{card['id']}"
    assert client.patch(url, headers=ALICE, json={"is_archived": True}).status_code == 200
    response = client.patch(url, headers=ALICE, json={"responsible_user_id": None})
    assert response.status_code == 409
    assert response.json() == {"detail": "Сначала восстановите карточку из архива"}


def test_visibility_restriction_for_role_member(client: TestClient) -> None:
    assert client.put(ROLE_URL, headers=ALICE, json={"role_id": 42}).status_code == 200
    own = create_card(client, ALICE, responsible_user_id=21, responsible_name="Иванов Иван")
    other = create_card(client, ALICE, responsible_user_id=22, responsible_name="Петров Пётр")
    unassigned = create_card(client, ALICE)
    other_url = f"{CARDS}/{other['id']}"
    own_url = f"{CARDS}/{own['id']}"

    restricted = restricted_context(21, 42)
    listed = client.get(CARDS, headers=restricted)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [own["id"]]

    assert client.get(own_url, headers=restricted).status_code == 200
    for url, method in (
        (other_url, "get"),
        (f"{other_url}/history", "get"),
        (f"{CARDS}/{unassigned['id']}", "get"),
    ):
        response = getattr(client, method)(url, headers=restricted)
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": CARD_NOT_FOUND}
    assert (
        client.post(f"{other_url}/messages", headers=restricted, json={"text": "Текст"}).status_code
        == 404
    )
    assert client.patch(other_url, headers=restricted, json={"name": "Чужое"}).status_code == 404

    moved = client.patch(
        own_url,
        headers=restricted,
        json={"responsible_user_id": 22, "responsible_name": "Петров Пётр"},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["responsible_user_id"] == 22
    assert client.get(own_url, headers=restricted).status_code == 404


def test_visibility_restriction_scope_and_autoassignment(client: TestClient) -> None:
    assert client.put(ROLE_URL, headers=ALICE, json={"role_id": 42}).status_code == 200
    first = create_card(client, ALICE, responsible_user_id=21, responsible_name="Иванов Иван")
    second = create_card(client, ALICE, responsible_user_id=22, responsible_name="Петров Пётр")

    owner = make_headers(user_id=8, role="owner", role_id=42, overrides={"author": "Орлова"})
    assert len(client.get(CARDS, headers=owner).json()) == 2
    assert client.get(f"{CARDS}/{first['id']}", headers=owner).status_code == 200

    other_role = make_headers(
        user_id=31,
        role="admin",
        role_id=77,
        permissions=EDIT_ONLY,
        overrides={"author": "Другой"},
    )
    assert len(client.get(CARDS, headers=other_role).json()) == 2

    restricted = restricted_context(21, 42)
    auto = create_card(client, restricted)
    assert auto["responsible_user_id"] == 21
    assert auto["responsible_name"] == "Сотрудник Ответственный"

    explicit = create_card(
        client,
        restricted,
        responsible_user_id=22,
        responsible_name="Петров Пётр",
    )
    assert explicit["responsible_user_id"] == 22
    assert explicit["responsible_name"] == "Петров Пётр"

    assert client.put(ROLE_URL, headers=ALICE, json={"role_id": None}).status_code == 200
    assert len(client.get(CARDS, headers=restricted).json()) == 4
    assert client.get(f"{CARDS}/{second['id']}", headers=restricted).status_code == 200
