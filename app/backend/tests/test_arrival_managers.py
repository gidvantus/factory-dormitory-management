"""Авторство строк плана заездов при совместной работе менеджеров."""

from datetime import date
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.audit import mask
from app.models.arrival_plan import ArrivalPlan, ArrivalSettings
from app.models.user import User
from tests.conftest import add_colleague, login, sign_in
from tests.test_arrival_fields import API, body, config, save_config
from tests.test_custom_tab_options import create as create_tab
from tests.test_reports import create_dormitory


def managers(client: TestClient, db: Session) -> tuple[User, User]:
    owner = sign_in(client, db)
    assert owner.active_organization_id is not None
    colleague = add_colleague(db, owner.active_organization_id, role="manager")
    owner.full_name = "Сидоров Иван Петрович"
    colleague.full_name = "Крылова Елена Ивановна"
    db.commit()
    return owner, colleague


def card(client: TestClient, number: str) -> str:
    response = client.post(
        "/api/personnel/employees",
        json={"full_name": "Иванов Иван", "personnel_number": number},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["employee_id"])


def test_manager_saved_for_each_person_across_edits_and_replacements(
    client: TestClient, db_session: Session
) -> None:
    owner, colleague = managers(client, db_session)
    payload = body(create_dormitory(client))
    first, blank = payload["people"]
    first["employee_id"] = card(client, "Т-1")
    blank.update(full_name="", custom_values={})
    second, third = card(client, "Т-2"), card(client, "Т-3")
    created = client.post(API, json=payload)
    assert created.status_code == 201, created.text
    plan = created.json()
    url = f"{API}/{plan['id']}"
    original = owner.full_name
    assert plan["manager_names"] == {first["id"]: original, blank["id"]: original}
    assert all("manager" not in row for row in plan["people"])

    owner.full_name = "Новое имя владельца"
    db_session.commit()
    assert login(client, colleague.email).status_code == 200
    # Старые клиенты не пересылают ссылку на карточку при изменении смен.
    del first["employee_id"]
    first["custom_values"]["shifts"] = "33"
    blank["employee_id"] = second
    added = {"id": str(uuid4()), "employee_id": third}
    payload.update(count=3, people=[blank, added, first], revision=plan["revision"])
    edited = client.put(url, json=payload)
    assert edited.status_code == 200, edited.text
    expected = {
        first["id"]: original,
        blank["id"]: colleague.full_name,
        added["id"]: colleague.full_name,
    }
    assert edited.json()["manager_names"] == expected
    assert client.get(url).json()["manager_names"] == expected
    listed = client.get(API, params={"from": payload["date"]}).json()["arrival_plans"]
    assert listed[0]["manager_names"] == expected

    # Одинаковые ФИО не должны мешать отличать замену карточки от правки смен.
    first["employee_id"] = card(client, "Т-4")
    payload.update(revision=edited.json()["revision"])
    changed = client.put(url, json=payload)
    assert changed.status_code == 200, changed.text
    assert changed.json()["manager_names"][first["id"]] == colleague.full_name


def test_card_action_repeat_and_dormitory_status_preserve_original_manager(
    client: TestClient, db_session: Session
) -> None:
    owner, colleague = managers(client, db_session)
    dorm = create_dormitory(client)
    tab = create_tab(client, dorm, data_source="arrival_plan")
    action = f"{API}/from-employee/{card(client, 'Т-1')}"
    payload = {"date": "2026-10-27", "dormitory_id": dorm}
    saved = client.post(action, json=payload).json()["plan"]
    person = saved["people"][0]["id"]
    assert saved["manager_names"] == {person: owner.full_name}
    assert login(client, colleague.email).status_code == 200
    assert client.post(action, json=payload).json() == {"created": False, "plan": saved}
    marked = client.post(
        f"/api/dormitories/{dorm}/tabs/{tab['id']}/arrival-status",
        json={
            "plan_id": saved["id"],
            "person_id": person,
            "revision": saved["revision"],
            "status": "no_show",
        },
    )
    assert marked.status_code == 204, marked.text
    updated = client.get(f"{API}/{saved['id']}").json()
    assert updated["workflow"][person]["history"][-1]["actor_id"] == colleague.id
    assert updated["manager_names"] == saved["manager_names"]


def test_legacy_rows_are_not_attributed_to_the_last_editor(
    client: TestClient, db_session: Session
) -> None:
    owner, _ = managers(client, db_session)
    dorm = create_dormitory(client)
    plan = ArrivalPlan(dormitory_id=dorm, date=date(2026, 10, 27), count=1, names=["Старая строка"])
    db_session.add(plan)
    db_session.commit()
    url = f"{API}/{plan.id}"
    original = client.get(url).json()
    assert original["manager_names"] == {}
    payload = {"date": original["date"], "dormitory_id": dorm, "count": 2, "revision": 0}
    edited = client.put(url, json=payload)
    assert edited.status_code == 200, edited.text
    people = edited.json()["people"]
    assert edited.json()["manager_names"] == {people[1]["id"]: owner.full_name}
    assert people[0] == original["people"][0]


def test_manager_is_server_only_and_masked_in_audit_payloads(
    client: TestClient, db_session: Session
) -> None:
    owner, colleague = managers(client, db_session)
    payload = body(create_dormitory(client))
    row = payload["people"][0]
    spoofed = {"id": colleague.id, "full_name": colleague.full_name}
    row["manager"] = spoofed
    assert client.post(API, json=payload).status_code == 422
    del row["manager"]
    fake = {row["id"]: colleague.full_name}
    assert client.post(API, json={**payload, "manager_names": fake}).status_code == 422
    assert colleague.full_name not in str(mask({"manager_names": fake}))
    saved = client.post(API, json=payload).json()
    stored = db_session.get(ArrivalPlan, saved["id"])
    assert stored and stored.people
    assert stored.people[0]["manager"] == {"id": owner.id, "full_name": owner.full_name}
    assert owner.full_name not in str(mask({"people": stored.people}))


def test_manager_column_is_reserved_but_previous_custom_fields_are_preserved(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    dorm = create_dormitory(client)
    settings = config(client)
    field: dict[str, Any] = {"id": "copy", "label": "Менеджер", "type": "text", "scope": "person"}
    settings["fields"].append(field)
    settings["display"]["order"].append(field["id"])
    assert save_config(client, settings).status_code == 422
    field["label"] = "Ответственный менеджер"
    assert save_config(client, settings).status_code == 200

    # У организации до появления авторства уже был личный столбец с таким именем.
    assert owner.active_organization_id is not None
    stored = db_session.get(ArrivalSettings, owner.active_organization_id)
    assert stored
    previous = config(client)
    previous["fields"][-1]["label"] = "Менеджер"
    stored.settings = {"fields": previous["fields"], "display": previous["display"]}
    db_session.commit()
    current = save_config(client, config(client))
    assert current.status_code == 200, current.text
    payload = body(dorm)
    payload["settings_revision"] = current.json()["revision"]
    person = payload["people"][0]
    person["custom_values"]["copy"] = "Контакт"
    created = client.post(API, json=payload)
    assert created.status_code == 201, created.text
    plan = created.json()
    assert plan["people"][0]["custom_values"]["copy"] == "Контакт"
    assert plan["manager_names"][person["id"]] == owner.full_name
