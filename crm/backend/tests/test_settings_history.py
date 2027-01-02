"""Карточки, вид списка, изоляция данных и авторство истории."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_headers

SETTINGS = "/api/crm/settings"
CARDS = "/api/crm/cards"
ALICE = make_headers(user_id=8, overrides={"author": "Орлова Анна Петровна"})
BOB = make_headers(user_id=9, overrides={"author": "Кузнецов Иван Сергеевич"})
CONTACT = {"name": "Иванов Пётр", "kind": "individual", "phone": "+79990000001"}


def settings(client: TestClient) -> dict[str, Any]:
    data = client.get(SETTINGS, headers=ALICE).json()
    assert data.pop("author") == "Орлова Анна Петровна"
    return dict(data)


def test_settings_for_existing_and_new_contacts(client: TestClient) -> None:
    old = client.post(CARDS, headers=ALICE, json=CONTACT).json()
    url = f"{CARDS}/{old['id']}"
    data = settings(client)
    assert data["tile_field_ids"] == ["phone", "email"]
    assert not any(field["id"] == "stage" for field in data["fields"])
    data["fields"].append({"id": "city", "format": "text", "title": "Город"})
    data["fields"].append(
        {"id": "source", "format": "select", "title": "Источник", "options": ["Сайт"]}
    )
    data["tile_field_ids"] = ["city"]
    saved = client.put(SETTINGS, headers=BOB, json=data)
    assert saved.status_code == 200 and saved.json()["revision"] == 1
    assert client.put(SETTINGS, headers=ALICE, json=data).status_code == 409
    assert client.get(SETTINGS, headers=make_headers(organization_id=2)).json()["revision"] == 0
    values = {"city": "Сочи", "source": "Сайт", "beds": "0", "meeting": "2026-12-10"}
    assert client.patch(url, headers=BOB, json={"custom_values": values}).status_code == 200
    data = settings(client)
    data["fields"][-2]["title"] = "Город проживания"
    data["fields"][-1]["options"].append("Перезвонить")
    data["tile_field_ids"] = []
    assert client.put(SETTINGS, headers=ALICE, json=data).status_code == 200
    assert client.get(url, headers=BOB).json()["custom_values"] == values
    assert settings(client)["tile_field_ids"] == []
    change = {"custom_values": {"source": "Перезвонить", "city": ""}}
    updated = client.patch(url, headers=ALICE, json=change).json()
    assert updated["custom_values"] == {
        "beds": "0",
        "meeting": "2026-12-10",
        "source": "Перезвонить",
    }
    new = client.post(
        CARDS,
        headers=BOB,
        json={**CONTACT, "phone": "+79990000009", "custom_values": values},
    )
    assert new.status_code == 201 and new.json()["custom_values"] == values
    history = client.get(url + "/history", headers=ALICE).json()
    cities = [item for item in history if item.get("field", {}).get("id") == "city"]
    assert [item["field"]["title"] for item in cities] == ["Город проживания", "Город"]
    assert cities[0]["before"] == "Сочи" and cities[0]["after"] == ""


def test_reject_invalid_settings(client: TestClient) -> None:
    original = settings(client)
    for ids in (
        ["stage"],
        ["name"],
        ["email", "email"],
        ["bad"],
        ["phone", "email", "beds"],
    ):
        response = client.put(SETTINGS, headers=ALICE, json={**original, "tile_field_ids": ids})
        assert response.status_code == 422, ids
    for changes in (
        {"format": "date"},
        {"title": " телефон "},
        {"id": "inn"},
        {"options": ["Новый"]},
        {"title": "  "},
    ):
        data = settings(client)
        data["fields"][3].update(changes)
        assert client.put(SETTINGS, headers=ALICE, json=data).status_code == 422, changes
    data = settings(client)
    data["fields"].append(
        {"id": "stage", "title": "Статус", "format": "select", "options": ["Новый"]}
    )
    assert client.put(SETTINGS, headers=ALICE, json=data).status_code == 422
    data = settings(client)
    data["fields"].pop()
    assert client.put(SETTINGS, headers=ALICE, json=data).status_code == 422
    assert settings(client) == original


@pytest.mark.parametrize(
    "value",
    [
        {"stage": "Чужой"},
        {"meeting": "2026-02-31"},
        {"name": "Подмена"},
        {"beds": "NaN"},
        {"beds": "1e500"},
        {"unknown": "Текст"},
    ],
)
def test_bad_value_is_atomic(client: TestClient, value: dict[str, str]) -> None:
    card = client.post(CARDS, headers=ALICE, json=CONTACT).json()
    url = f"{CARDS}/{card['id']}"
    result = client.patch(url, headers=BOB, json={"name": "Изменение", "custom_values": value})
    assert result.status_code == 422
    assert client.get(url, headers=ALICE).json() == card
    assert len(client.get(url + "/history", headers=ALICE).json()) == 1
    assert (
        client.post(CARDS, headers=ALICE, json={**CONTACT, "custom_values": value}).status_code
        == 422
    )


def test_history_and_chat(client: TestClient) -> None:
    card = client.post(CARDS, headers=ALICE, json=CONTACT).json()
    url = f"{CARDS}/{card['id']}"
    changes = {
        "phone": "+79990000002",
        "custom_values": {"manager": "Петров Иван"},
        "revision": 1,
    }
    assert client.patch(url, headers=BOB, json=changes).status_code == 200
    assert client.patch(url, headers=ALICE, json=changes).status_code == 409
    assert client.patch(url, headers=BOB, json={"phone": "+79990000002"}).json()["revision"] == 2
    for bad in ({"text": "  "}, {"text": "Текст", "author": "Подмена"}):
        assert client.post(url + "/messages", headers=ALICE, json=bad).status_code == 422
    msg = client.post(url + "/messages", headers=ALICE, json={"text": " Созвон в 14:00 "})
    assert msg.status_code == 201
    history = client.get(url + "/history", headers=BOB).json()
    assert len(history) == 4 and all(entry["at"] for entry in history)
    assert history[0] == msg.json() and history[0]["text"] == "Созвон в 14:00"
    assert history[0]["author"] == history[-1]["author"] == "Орлова Анна Петровна"
    assert history[-1]["action"] == "created"
    assert history[1]["author"] == history[2]["author"] == "Кузнецов Иван Сергеевич"
    assert history[2]["before"] == CONTACT["phone"] and history[2]["after"] == changes["phone"]
    denied = make_headers(permissions={"crm_individual": "none", "crm_legal_entity": "edit"})
    for context, code in ((denied, 403), (make_headers(organization_id=77), 404)):
        assert client.get(url + "/history", headers=context).status_code == code
        assert (
            client.post(url + "/messages", headers=context, json={"text": "Тест"}).status_code
            == code
        )
    assert client.put(SETTINGS, headers=denied, json=settings(client)).status_code == 403
    client.patch(url, headers=ALICE, json={"is_archived": True})
    assert client.post(url + "/messages", headers=BOB, json={"text": "Тест"}).status_code == 409
    client.patch(url, headers=ALICE, json={"is_archived": False})
    actions = client.get(url + "/history", headers=BOB).json()
    assert [entry["action"] for entry in actions[:2]] == ["restored", "archived"]
