"""Статусы и воронки CRM: CRUD, права, изоляция организаций и тексты отказов."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_headers

STATUSES = "/api/crm/statuses"
FUNNELS = "/api/crm/funnels"
CARDS = "/api/crm/cards"

ORG = 101
USER = 17
BOTH_PERMS = {"crm_individual": "edit", "crm_legal_entity": "edit"}
VIEW_ONLY = {"crm_individual": "view", "crm_legal_entity": "view"}
NONE_PERMS = {"crm_individual": "none", "crm_legal_entity": "none"}
SECTION_FORBIDDEN = "Доступ к разделу «CRM» отключён для вашей должности"
EDIT_FORBIDDEN = "Нет права на изменение раздела «CRM — физические лица»"
STATUS_NOT_FOUND = "Статус не найден"
FUNNEL_NOT_FOUND = "Воронка не найдена"
STATUS_CONFLICT = "Статус с таким названием уже есть"
FUNNEL_CONFLICT = "Воронка с таким названием уже есть"
STATUS_IN_USE = "Статус используется в воронке или карточке"


def headers(**overrides: object) -> dict[str, str]:
    values: dict[str, Any] = {
        "user_id": USER,
        "organization_id": ORG,
        "role": "owner",
        "permissions": BOTH_PERMS,
    }
    values.update(overrides)
    return make_headers(**values)


def create_status(client: TestClient, name: str, **overrides: object) -> dict[str, Any]:
    response = client.post(STATUSES, headers=headers(**overrides), json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def create_funnel(
    client: TestClient, name: str, status_ids: list[int], **overrides: object
) -> dict[str, Any]:
    response = client.post(
        FUNNELS,
        headers=headers(**overrides),
        json={"name": name, "status_ids": status_ids},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_statuses_crud_normalizes_names_and_orders_by_id(client: TestClient) -> None:
    assert client.get(STATUSES, headers=headers()).json() == []
    first = client.post(STATUSES, headers=headers(), json={"name": "  Новый   статус  "})
    assert first.status_code == 201, first.text
    assert first.json() == {"id": first.json()["id"], "name": "Новый статус"}
    second = create_status(client, "В работе")
    listed = client.get(STATUSES, headers=headers())
    assert listed.status_code == 200
    assert listed.json() == [first.json(), second]

    renamed = client.patch(
        f"{STATUSES}/{first.json()['id']}", headers=headers(), json={"name": " Связаться "}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == {"id": first.json()["id"], "name": "Связаться"}
    assert client.get(STATUSES, headers=headers()).json() == [renamed.json(), second]

    same_case = client.patch(
        f"{STATUSES}/{first.json()['id']}", headers=headers(), json={"name": "связаться"}
    )
    assert same_case.status_code == 200, same_case.text
    duplicate = client.patch(
        f"{STATUSES}/{first.json()['id']}", headers=headers(), json={"name": "в работе"}
    )
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": STATUS_CONFLICT}

    deleted = client.delete(f"{STATUSES}/{second['id']}", headers=headers())
    assert deleted.status_code == 204, deleted.text
    assert deleted.content == b""
    assert client.get(STATUSES, headers=headers()).json() == [same_case.json()]


@pytest.mark.parametrize(
    "payload,detail",
    [
        ({"name": ""}, "Укажите название статуса"),
        ({"name": "   "}, "Укажите название статуса"),
        ({}, "Укажите название статуса"),
        ({"name": "x" * 81}, "Название статуса не длиннее 80 символов"),
        ({"name": "abc\x00def"}, "Укажите название статуса"),
    ],
)
def test_status_name_validation_texts(
    client: TestClient, payload: dict[str, object], detail: str
) -> None:
    response = client.post(STATUSES, headers=headers(), json=payload)
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": detail}


def test_status_name_conflict_is_case_and_space_insensitive(client: TestClient) -> None:
    create_status(client, "Новый")
    for name in ("новый", "  НОВЫЙ ", "Новый"):
        response = client.post(STATUSES, headers=headers(), json={"name": name})
        assert response.status_code == 409, response.text
        assert response.json() == {"detail": STATUS_CONFLICT}


def test_status_extra_fields_and_org_isolation(client: TestClient) -> None:
    extra = client.post(
        STATUSES,
        headers=headers(),
        json={"name": "Лишнее поле", "organization_id": ORG},
    )
    assert extra.status_code == 422, extra.text

    own = create_status(client, "Свой")
    foreign = headers(organization_id=ORG + 1)
    assert client.get(STATUSES, headers=foreign).json() == []
    for method, url, body in (
        ("patch", f"{STATUSES}/{own['id']}", {"name": "Чужой"}),
        ("delete", f"{STATUSES}/{own['id']}", None),
    ):
        response = getattr(client, method)(
            url, headers=foreign, **({"json": body} if body is not None else {})
        )
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": STATUS_NOT_FOUND}
    missing = client.patch(f"{STATUSES}/99999", headers=headers(), json={"name": "Нет"})
    assert missing.status_code == 404
    assert missing.json() == {"detail": STATUS_NOT_FOUND}


def test_statuses_and_funnels_permissions(client: TestClient) -> None:
    status = create_status(client, "Статус")
    funnel = create_funnel(client, "Воронка", [status["id"]])

    view = headers(permissions=VIEW_ONLY)
    assert client.get(STATUSES, headers=view).status_code == 200
    assert client.get(FUNNELS, headers=view).status_code == 200
    for response in (
        client.post(STATUSES, headers=view, json={"name": "Новый"}),
        client.patch(f"{STATUSES}/{status['id']}", headers=view, json={"name": "Новый"}),
        client.delete(f"{STATUSES}/{status['id']}", headers=view),
        client.post(FUNNELS, headers=view, json={"name": "Новая", "status_ids": [status["id"]]}),
        client.patch(f"{FUNNELS}/{funnel['id']}", headers=view, json={"name": "Новая"}),
        client.delete(f"{FUNNELS}/{funnel['id']}", headers=view),
    ):
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": EDIT_FORBIDDEN}

    none = headers(permissions=NONE_PERMS)
    for response in (
        client.get(STATUSES, headers=none),
        client.post(STATUSES, headers=none, json={"name": "Новый"}),
        client.get(FUNNELS, headers=none),
        client.post(FUNNELS, headers=none, json={"name": "Новая", "status_ids": [1]}),
    ):
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": SECTION_FORBIDDEN}

    only_legal = headers(permissions={"crm_individual": "none", "crm_legal_entity": "edit"})
    assert client.get(STATUSES, headers=only_legal).status_code == 200
    denied = client.post(STATUSES, headers=only_legal, json={"name": "Новый"})
    assert denied.status_code == 403, denied.text
    assert denied.json() == {
        "detail": "Доступ к карточкам физических лиц отключён для вашей должности"
    }


def test_funnels_crud_keeps_stage_order(client: TestClient) -> None:
    first = create_status(client, "Новый")
    second = create_status(client, "В работе")
    third = create_status(client, "Договор заключён")

    created = create_funnel(
        client, "  Основная   воронка ", [third["id"], first["id"], second["id"]]
    )
    assert created["name"] == "Основная воронка"
    assert created["status_ids"] == [third["id"], first["id"], second["id"]]
    second_funnel = create_funnel(client, "Дополнительная", [first["id"]])
    assert [item["id"] for item in client.get(FUNNELS, headers=headers()).json()] == [
        created["id"],
        second_funnel["id"],
    ]

    renamed = client.patch(
        f"{FUNNELS}/{created['id']}", headers=headers(), json={"name": "Продажи"}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == {
        "id": created["id"],
        "name": "Продажи",
        "status_ids": [third["id"], first["id"], second["id"]],
    }

    reordered = client.patch(
        f"{FUNNELS}/{created['id']}",
        headers=headers(),
        json={"status_ids": [second["id"], first["id"]]},
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["status_ids"] == [second["id"], first["id"]]
    assert reordered.json()["name"] == "Продажи"

    unchanged = client.patch(f"{FUNNELS}/{created['id']}", headers=headers(), json={})
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json() == reordered.json()

    deleted = client.delete(f"{FUNNELS}/{second_funnel['id']}", headers=headers())
    assert deleted.status_code == 204, deleted.text
    assert client.get(FUNNELS, headers=headers()).json() == [reordered.json()]


@pytest.mark.parametrize(
    "name,detail",
    [
        ("", "Укажите название воронки"),
        ("   ", "Укажите название воронки"),
        (None, "Укажите название воронки"),
        ("x" * 101, "Название воронки не длиннее 100 символов"),
        ("a\x00b", "Укажите название воронки"),
    ],
)
def test_funnel_name_validation_texts(client: TestClient, name: str | None, detail: str) -> None:
    status = create_status(client, "Новый")
    response = client.post(
        FUNNELS, headers=headers(), json={"name": name, "status_ids": [status["id"]]}
    )
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": detail}


def test_funnel_statuses_validation_texts(client: TestClient) -> None:
    own = create_status(client, "Свой")
    foreign = create_status(client, "Чужой", organization_id=ORG + 1)

    cases: list[tuple[dict[str, object], str]] = [
        ({"name": "Пустая", "status_ids": []}, "Выберите хотя бы один статус для воронки"),
        ({"name": "Пустая"}, "Выберите хотя бы один статус для воронки"),
        (
            {"name": "Пустая", "status_ids": None},
            "Выберите хотя бы один статус для воронки",
        ),
        (
            {"name": "Дубли", "status_ids": [own["id"], own["id"]]},
            "Статусы воронки должны быть уникальными",
        ),
        (
            {"name": "Чужая", "status_ids": [own["id"], foreign["id"]]},
            "Выберите статусы из списка",
        ),
        (
            {"name": "Нет", "status_ids": [own["id"], 99999]},
            "Выберите статусы из списка",
        ),
    ]
    for payload, detail in cases:
        response = client.post(FUNNELS, headers=headers(), json=payload)
        assert response.status_code == 422, response.text
        assert response.json() == {"detail": detail}

    funnel = create_funnel(client, "Воронка", [own["id"]])
    for payload, detail in (
        ({"status_ids": []}, "Выберите хотя бы один статус для воронки"),
        (
            {"status_ids": [own["id"], own["id"]]},
            "Статусы воронки должны быть уникальными",
        ),
        ({"status_ids": [foreign["id"]]}, "Выберите статусы из списка"),
    ):
        response = client.patch(f"{FUNNELS}/{funnel['id']}", headers=headers(), json=payload)
        assert response.status_code == 422, response.text
        assert response.json() == {"detail": detail}
    assert client.get(FUNNELS, headers=headers()).json() == [funnel]


def test_funnel_name_conflict_and_isolation(client: TestClient) -> None:
    status = create_status(client, "Новый")
    create_funnel(client, "Основная воронка", [status["id"]])
    duplicate = client.post(
        FUNNELS,
        headers=headers(),
        json={"name": "  основная  ВОРОНКА ", "status_ids": [status["id"]]},
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json() == {"detail": FUNNEL_CONFLICT}

    second = create_funnel(client, "Другая", [status["id"]])
    renamed = client.patch(
        f"{FUNNELS}/{second['id']}",
        headers=headers(),
        json={"name": "Основная воронка"},
    )
    assert renamed.status_code == 409
    assert renamed.json() == {"detail": FUNNEL_CONFLICT}

    foreign = headers(organization_id=ORG + 1)
    assert client.get(FUNNELS, headers=foreign).json() == []
    for response in (
        client.patch(f"{FUNNELS}/{second['id']}", headers=foreign, json={"name": "Чужая"}),
        client.delete(f"{FUNNELS}/{second['id']}", headers=foreign),
    ):
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": FUNNEL_NOT_FOUND}
    missing = client.patch(f"{FUNNELS}/99999", headers=headers(), json={"name": "Нет"})
    assert missing.status_code == 404
    assert missing.json() == {"detail": FUNNEL_NOT_FOUND}

    extra = client.post(
        FUNNELS,
        headers=headers(),
        json={"name": "Лишнее", "status_ids": [status["id"]], "organization_id": ORG},
    )
    assert extra.status_code == 422, extra.text


def test_status_in_use_cannot_be_deleted(client: TestClient) -> None:
    status = create_status(client, "Новый")
    other = create_status(client, "Запасной")
    funnel = create_funnel(client, "Воронка", [status["id"]])

    in_funnel = client.delete(f"{STATUSES}/{status['id']}", headers=headers())
    assert in_funnel.status_code == 409, in_funnel.text
    assert in_funnel.json() == {"detail": STATUS_IN_USE}

    card = client.post(
        CARDS,
        headers=headers(),
        json={
            "kind": "individual",
            "name": "Иван",
            "phone": "+79990000000",
            "status_id": status["id"],
        },
    )
    assert card.status_code == 201, card.text
    assert client.delete(f"{FUNNELS}/{funnel['id']}", headers=headers()).status_code == 204
    in_card = client.delete(f"{STATUSES}/{status['id']}", headers=headers())
    assert in_card.status_code == 409
    assert in_card.json() == {"detail": STATUS_IN_USE}

    assert client.delete(f"{STATUSES}/{other['id']}", headers=headers()).status_code == 204
    cleared = client.patch(
        f"{CARDS}/{card.json()['id']}", headers=headers(), json={"status_id": None}
    )
    assert cleared.status_code == 200, cleared.text
    assert client.delete(f"{STATUSES}/{status['id']}", headers=headers()).status_code == 204


def test_status_rename_is_visible_in_cards_and_funnels(client: TestClient) -> None:
    status = create_status(client, "Новый")
    funnel = create_funnel(client, "Воронка", [status["id"]])
    card = client.post(
        CARDS,
        headers=headers(),
        json={
            "kind": "individual",
            "name": "Иван",
            "phone": "+79990000001",
            "status_id": status["id"],
        },
    )
    assert card.status_code == 201, card.text

    renamed = client.patch(
        f"{STATUSES}/{status['id']}", headers=headers(), json={"name": "Связаться"}
    )
    assert renamed.status_code == 200, renamed.text

    listed_card = client.get(f"{CARDS}/{card.json()['id']}", headers=headers())
    assert listed_card.status_code == 200, listed_card.text
    assert listed_card.json()["status_name"] == "Связаться"
    listed_funnel = client.get(FUNNELS, headers=headers()).json()[0]
    assert listed_funnel == funnel
    assert client.get(STATUSES, headers=headers()).json()[0]["name"] == "Связаться"


def test_card_status_validation_and_history(client: TestClient) -> None:
    first = create_status(client, "Новый")
    second = create_status(client, "В работе")
    foreign = create_status(client, "Чужой", organization_id=ORG + 1)

    missing_status = client.post(
        CARDS,
        headers=headers(),
        json={
            "kind": "individual",
            "name": "Иван",
            "phone": "+79990000001",
            "status_id": 99999,
        },
    )
    assert missing_status.status_code == 422, missing_status.text
    assert missing_status.json() == {"detail": "Выберите статус из списка"}
    foreign_status = client.post(
        CARDS,
        headers=headers(),
        json={
            "kind": "individual",
            "name": "Иван",
            "phone": "+79990000001",
            "status_id": foreign["id"],
        },
    )
    assert foreign_status.status_code == 422
    assert foreign_status.json() == {"detail": "Выберите статус из списка"}
    assert client.get(CARDS, headers=headers()).json() == []

    created = client.post(
        CARDS,
        headers=headers(),
        json={
            "kind": "individual",
            "name": "Иван",
            "phone": "+79990000001",
            "status_id": first["id"],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status_id"] == first["id"]
    assert body["status_name"] == "Новый"
    card_id = body["id"]

    changed = client.patch(
        f"{CARDS}/{card_id}", headers=headers(), json={"status_id": second["id"]}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["status_id"] == second["id"]
    assert changed.json()["status_name"] == "В работе"
    history = client.get(f"{CARDS}/{card_id}/history", headers=headers()).json()
    status_events = [entry for entry in history if entry.get("field", {}).get("id") == "status"]
    assert len(status_events) == 1
    assert status_events[0]["field"] == {
        "id": "status",
        "title": "Статус",
        "format": "select",
    }
    assert status_events[0]["before"] == "Новый"
    assert status_events[0]["after"] == "В работе"

    same = client.patch(f"{CARDS}/{card_id}", headers=headers(), json={"status_id": second["id"]})
    assert same.status_code == 200
    assert same.json()["status_name"] == "В работе"
    history = client.get(f"{CARDS}/{card_id}/history", headers=headers()).json()
    assert len([entry for entry in history if entry.get("field", {}).get("id") == "status"]) == 1

    denied = client.patch(
        f"{CARDS}/{card_id}", headers=headers(), json={"status_id": foreign["id"]}
    )
    assert denied.status_code == 422, denied.text
    assert denied.json() == {"detail": "Выберите статус из списка"}
    assert client.get(f"{CARDS}/{card_id}", headers=headers()).json()["status_id"] == second["id"]

    cleared = client.patch(f"{CARDS}/{card_id}", headers=headers(), json={"status_id": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["status_id"] is None
    assert cleared.json()["status_name"] is None
    history = client.get(f"{CARDS}/{card_id}/history", headers=headers()).json()
    status_events = [entry for entry in history if entry.get("field", {}).get("id") == "status"]
    assert len(status_events) == 2
    assert status_events[0]["before"] == "В работе"
    assert status_events[0]["after"] == ""

    stage = client.patch(
        f"{CARDS}/{card_id}", headers=headers(), json={"custom_values": {"stage": "Новый"}}
    )
    assert stage.status_code == 422, stage.text
    assert stage.json() == {"detail": "Неизвестное поле карточки. Обновите страницу."}

    archived = client.patch(f"{CARDS}/{card_id}", headers=headers(), json={"is_archived": True})
    assert archived.status_code == 200, archived.text
    archived_status = client.patch(
        f"{CARDS}/{card_id}", headers=headers(), json={"status_id": first["id"]}
    )
    assert archived_status.status_code == 409, archived_status.text
    assert archived_status.json() == {"detail": "Сначала восстановите карточку из архива"}


def test_card_without_status_has_null_status_fields(client: TestClient) -> None:
    created = client.post(
        CARDS,
        headers=headers(),
        json={"kind": "individual", "name": "Иван", "phone": "+79990000001"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["status_id"] is None
    assert created.json()["status_name"] is None
    listed = client.get(CARDS, headers=headers()).json()
    assert listed[0]["status_id"] is None
    assert listed[0]["status_name"] is None
