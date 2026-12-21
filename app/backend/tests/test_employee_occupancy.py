"""Общая база карточек и запрет добавления занятого сотрудника (#422)."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.inflow import PersonnelInflow
from app.models.personnel import Employee, EmployeeEvent
from app.models.resident import Resident
from app.personnel import today
from tests.conftest import add_colleague, create_user, login, organizations_for, sign_in
from tests.test_custom_tab_options import create as create_tab
from tests.test_personnel import API, create, legacy_merge
from tests.test_reports import create_dormitory

TARGET_NAME = "Торбеево"
RESIDENT_MESSAGE = "Сотрудник занят: проживает в общежитии «Торбеево»"
INFLOW_MESSAGE = "Сотрудник занят: состоит в притоке общежития «Торбеево»"
ARRIVAL_MESSAGE = "Сотрудник занят: включён в план заезда общежития «Торбеево»"


def new_card(client: TestClient, name: str) -> str:
    response = client.post(
        API + "/employees",
        json={"full_name": name, "personnel_number": f"З-{uuid4().hex[:8]}"},
    )
    assert response.status_code == 201, response.text
    return response.json()["employee_id"]


def lookup(client: TestClient, query: str, dormitory_id: int | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"query": query}
    if dormitory_id is not None:
        params["dormitory_id"] = dormitory_id
    response = client.get(API + "/lookup", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def check_token(client: TestClient, full_name: str) -> str:
    response = client.post(API + "/check", json={"full_name": full_name})
    assert response.status_code == 200, response.text
    return response.json()["check_token"]


def existing(employee_id: str, full_name: str, token: str) -> dict[str, Any]:
    return {
        "full_name": full_name,
        "mode": "existing",
        "employee_id": employee_id,
        "check_token": token,
    }


def arrival_payload(
    client: TestClient,
    dormitory_id: int,
    date: str,
    people: list[dict[str, Any]],
    *,
    revision: int | None = None,
) -> dict[str, Any]:
    settings = client.get(API + "/arrivals/settings")
    assert settings.status_code == 200, settings.text
    payload: dict[str, Any] = {
        "date": date,
        "dormitory_id": dormitory_id,
        "count": len(people),
        "people": people,
        "custom_values": {},
        "settings_revision": settings.json()["revision"],
    }
    if revision is not None:
        payload["revision"] = revision
    return payload


def arrival_person(employee_id: str, full_name: str) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "full_name": full_name,
        "employee_id": employee_id,
        "custom_values": {},
    }


def inflow_entry_body(client: TestClient, dormitory_id: int, employee_id: str) -> dict[str, Any]:
    form = client.get(f"/api/dormitories/{dormitory_id}/inflow/entry-form?month=2026-10-01")
    assert form.status_code == 200, form.text
    definition = form.json()
    return {
        "employee_id": employee_id,
        "month": definition["month"],
        "schema_token": definition["schema_token"],
        "values": {str(column["id"]): None for column in definition["columns"]},
    }


def direct_employee(
    db: Session, organization_id: int, name: str, status: str = "confirmed"
) -> Employee:
    employee = Employee(
        organization_id=organization_id,
        full_name=name,
        personnel_number=f"З-{uuid4().hex[:8]}",
        identity_status=status,
    )
    db.add(employee)
    db.flush()
    return employee


def test_commandant_search_excludes_archived_and_finds_shared_cards(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    organization_id = owner.active_organization_id or 0
    home = create_dormitory(client)
    other = create_dormitory(client, TARGET_NAME)
    archived = create_dormitory(client, "Архивное")
    assert (
        client.patch(f"/api/dormitories/{archived}", json={"is_archived": True}).status_code == 200
    )

    active = direct_employee(db_session, organization_id, "Гибадатова Активная")
    archived_card = direct_employee(db_session, organization_id, "Гибадатова Архивная")
    bare = direct_employee(db_session, organization_id, "Гибадатова Новая", status="pending")
    db_session.add_all(
        [
            Resident(dormitory_id=other, employee_id=active.id, full_name=active.full_name),
            EmployeeEvent(
                employee_id=active.id,
                dormitory_id=other,
                kind="source",
                title="Строка в другом общежитии",
                happened_on=today(),
            ),
            Resident(
                dormitory_id=archived,
                employee_id=archived_card.id,
                full_name=archived_card.full_name,
            ),
            EmployeeEvent(
                employee_id=archived_card.id,
                dormitory_id=archived,
                kind="source",
                title="Строка в архивном общежитии",
                happened_on=today(),
            ),
        ]
    )
    stranger = create_user(db_session, email="stranger@example.com")
    foreign_organization, _ = organizations_for(db_session, stranger)
    alien = direct_employee(db_session, foreign_organization.id, "Гибадатова Чужая")
    db_session.commit()

    commandant = add_colleague(
        db_session, organization_id, email="com@example.com", role="commandant"
    )
    assert (
        client.put(
            f"/api/dormitories/{home}/curator", json={"curator_id": commandant.id}
        ).status_code
        == 200
    )
    assert login(client, commandant.email).status_code == 200

    found = lookup(client, "Гибадатова")
    assert {item["id"] for item in found} == {active.id, bare.id}
    assert {item["full_name"] for item in found} == {"Гибадатова Активная", "Гибадатова Новая"}
    assert lookup(client, "Архивная") == []
    assert lookup(client, "Чужая") == []
    occupied = lookup(client, "Активная", home)
    assert occupied[0]["occupied"] == {
        "dormitories": [{"id": other, "name": TARGET_NAME}],
        "message": RESIDENT_MESSAGE,
    }

    archived_check = client.post(API + "/check", json={"full_name": "Гибадатова Архивная"})
    assert archived_check.status_code == 200, archived_check.text
    assert archived_card.id not in {item["id"] for item in archived_check.json()["candidates"]}
    bare_check = client.post(API + "/check", json={"full_name": "Гибадатова Новая"})
    assert bare.id in {item["id"] for item in bare_check.json()["candidates"]}
    alien_check = client.post(API + "/check", json={"full_name": "Гибадатова Чужая"})
    assert alien.id not in {item["id"] for item in alien_check.json()["candidates"]}

    page = client.get(API + "/employees", params={"query": "Гибадатова", "filter": "all"})
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["total"] == 2
    assert {item["id"] for item in body["items"]} == {active.id, bare.id}
    assert client.get(API + "/employees", params={"query": "Архивная"}).json()["total"] == 0
    assert client.get(API + "/employees", params={"query": "Чужая"}).json()["total"] == 0

    cards = client.get(API + "/cards")
    assert cards.status_code == 200, cards.text
    cards_by_id = {item["id"]: item for item in cards.json()["employees"]}
    assert {active.id, bare.id, archived_card.id} <= set(cards_by_id)
    assert alien.id not in cards_by_id
    assert cards_by_id[active.id]["sources"] == []
    assert cards_by_id[archived_card.id]["sources"] == []

    profile = client.get(f"{API}/employees/{active.id}/profile")
    assert profile.status_code == 200, profile.text
    assert profile.json()["employee"]["id"] == active.id
    assert profile.json()["employee"]["sources"] == []
    detail = client.get(f"{API}/employees/{active.id}")
    assert detail.status_code == 200, detail.text
    assert all(item["dormitory_id"] != other for item in detail.json()["events"])


def test_occupied_employee_rejected_by_all_write_paths(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    target = create_dormitory(client)
    other = create_dormitory(client, TARGET_NAME)
    occupied = create(
        client,
        other,
        fields={"full_name": "Занятый Сотрудник", "phone": ""},
    )
    employee_id = occupied["employee_id"]
    token = check_token(client, "Занятый Сотрудник")

    [found] = lookup(client, "Занятый", target)
    assert found["occupied"]["message"] == RESIDENT_MESSAGE

    for table_key in ("residents", "inflow", "outflow"):
        response = client.post(
            API + "/rows",
            json={
                "dormitory_id": target,
                "table_key": table_key,
                "employee_id": employee_id,
            },
        )
        assert response.status_code == 409, (table_key, response.text)
        assert response.json() == {"detail": RESIDENT_MESSAGE}

    for table_key in ("residents", "inflow", "outflow"):
        response = client.post(
            API + "/records",
            json={
                "dormitory_id": target,
                "table_key": table_key,
                "identity": existing(employee_id, "Занятый Сотрудник", token),
            },
        )
        assert response.status_code == 409, (table_key, response.text)
        assert response.json() == {"detail": RESIDENT_MESSAGE}

    free_row = create(client, target, fields={"full_name": "Свободный Житель", "phone": ""})
    linked = client.post(
        API + "/link",
        json={
            "dormitory_id": target,
            "table_key": "residents",
            "row_id": free_row["row_id"],
            "identity": existing(employee_id, "Занятый Сотрудник", token),
        },
    )
    assert linked.status_code == 409, linked.text
    assert linked.json() == {"detail": RESIDENT_MESSAGE}

    inflow = client.post(
        f"/api/dormitories/{target}/inflow/entries",
        json=inflow_entry_body(client, target, employee_id),
    )
    assert inflow.status_code == 409, inflow.text
    assert inflow.json() == {"detail": RESIDENT_MESSAGE}

    arrival = client.post(
        API + "/arrivals",
        json=arrival_payload(
            client,
            target,
            today().isoformat(),
            [arrival_person(employee_id, "Занятый Сотрудник")],
        ),
    )
    assert arrival.status_code == 409, arrival.text
    assert arrival.json() == {"detail": RESIDENT_MESSAGE}

    from_employee = client.post(
        f"{API}/arrivals/from-employee/{employee_id}",
        json={"date": today().isoformat(), "dormitory_id": target, "values": {}},
    )
    assert from_employee.status_code == 409, from_employee.text
    assert from_employee.json() == {"detail": RESIDENT_MESSAGE}

    plan = client.post(
        API + "/arrivals",
        json=arrival_payload(
            client,
            target,
            today().isoformat(),
            [{"id": str(uuid4()), "full_name": "Ручной Человек", "custom_values": {}}],
        ),
    )
    assert plan.status_code == 201, plan.text
    plan_body = plan.json()
    update = client.put(
        f"{API}/arrivals/{plan_body['id']}",
        json=arrival_payload(
            client,
            target,
            today().isoformat(),
            [arrival_person(employee_id, "Занятый Сотрудник")],
            revision=plan_body["revision"],
        ),
    )
    assert update.status_code == 409, update.text
    assert update.json() == {"detail": RESIDENT_MESSAGE}

    archive = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "archive", "employee_id": employee_id},
    )
    assert archive.status_code == 201, archive.text

    custom_tab = client.post(
        f"/api/dormitories/{target}/tabs", json={"name": "Своя таблица"}
    ).json()
    table = client.post(
        f"/api/dormitories/{target}/tabs/{custom_tab['id']}/table",
        json={"columns": [{"name": "Поле", "kind": "text"}]},
    )
    assert table.status_code == 201, table.text
    custom = client.post(
        API + "/rows",
        json={
            "dormitory_id": target,
            "table_key": custom_tab["table_key"],
            "employee_id": employee_id,
        },
    )
    assert custom.status_code == 201, custom.text


def test_occupancy_by_inflow_and_processed_inflow_is_free(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    target = create_dormitory(client)
    other = create_dormitory(client, TARGET_NAME)
    employee_id = new_card(client, "Приточный Сотрудник")
    inflow = create(client, other, employee=employee_id, table="inflow")
    assert inflow["employee_id"] == employee_id

    blocked = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": employee_id},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json() == {"detail": INFLOW_MESSAGE}
    [found] = lookup(client, "Приточный", target)
    assert found["occupied"]["message"] == INFLOW_MESSAGE

    row = db_session.get(PersonnelInflow, inflow["row_id"])
    assert row is not None
    row.processed_as = "outflow"
    row.processed_row_id = 999
    db_session.commit()

    [found] = lookup(client, "Приточный", target)
    assert found["occupied"] is None
    accepted = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": employee_id},
    )
    assert accepted.status_code == 201, accepted.text


def test_occupancy_by_arrival_plan_and_excluded_plans(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    target = create_dormitory(client)
    other = create_dormitory(client, TARGET_NAME)
    today_text = today().isoformat()

    planned_id = new_card(client, "Плановый Сотрудник")
    plan = client.post(
        API + "/arrivals",
        json=arrival_payload(
            client,
            other,
            today_text,
            [arrival_person(planned_id, "Плановый Сотрудник")],
        ),
    )
    assert plan.status_code == 201, plan.text
    blocked = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": planned_id},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json() == {"detail": ARRIVAL_MESSAGE}
    [found] = lookup(client, "Плановый", target)
    assert found["occupied"]["message"] == ARRIVAL_MESSAGE

    # Неявка не держит сотрудника занятым.
    no_show_id = new_card(client, "Неявившийся Сотрудник")
    no_show_plan = client.post(
        API + "/arrivals",
        json=arrival_payload(
            client,
            other,
            (today() + timedelta(days=1)).isoformat(),
            [arrival_person(no_show_id, "Неявившийся Сотрудник")],
        ),
    ).json()
    tab = create_tab(client, other, data_source="arrival_plan")
    marked = client.post(
        f"/api/dormitories/{other}/tabs/{tab['id']}/arrival-status",
        json={
            "plan_id": no_show_plan["id"],
            "person_id": no_show_plan["people"][0]["id"],
            "revision": no_show_plan["revision"],
            "status": "no_show",
        },
    )
    assert marked.status_code == 204, marked.text
    free_after_no_show = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": no_show_id},
    )
    assert free_after_no_show.status_code == 201, free_after_no_show.text

    # Перенесённая строка (moved) занятость не создаёт.
    moved_id = new_card(client, "Перенесённый Сотрудник")
    moved_plan = client.post(
        API + "/arrivals",
        json=arrival_payload(
            client,
            other,
            (today() + timedelta(days=2)).isoformat(),
            [arrival_person(moved_id, "Перенесённый Сотрудник")],
        ),
    ).json()
    db_session.add(
        ArrivalVisit(
            plan_id=moved_plan["id"],
            person_id=moved_plan["people"][0]["id"],
            lineage_id=str(uuid4()),
            status="moved",
            employee_id=moved_id,
            history=[],
        )
    )
    db_session.commit()
    free_after_moved = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": moved_id},
    )
    assert free_after_moved.status_code == 201, free_after_moved.text

    # План на прошедшую дату не блокирует.
    past_id = new_card(client, "Прошлый Сотрудник")
    db_session.add(
        ArrivalPlan(
            id=str(uuid4()),
            dormitory_id=other,
            date=today() - timedelta(days=1),
            count=1,
            names=["Прошлый Сотрудник"],
            people=[
                {
                    "id": str(uuid4()),
                    "full_name": "Прошлый Сотрудник",
                    "employee_id": past_id,
                    "custom_values": {},
                }
            ],
            custom_values={},
        )
    )
    db_session.commit()
    free_after_past = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": past_id},
    )
    assert free_after_past.status_code == 201, free_after_past.text

    # Карточка только в ArrivalVisit.employee_id тоже считается занятой.
    visit_id = new_card(client, "Визитный Сотрудник")
    visit_person = str(uuid4())
    visit_plan = ArrivalPlan(
        id=str(uuid4()),
        dormitory_id=other,
        date=today() + timedelta(days=3),
        count=1,
        names=["Ручной Визит"],
        people=[{"id": visit_person, "full_name": "Ручной Визит", "custom_values": {}}],
        custom_values={},
    )
    db_session.add(visit_plan)
    db_session.flush()
    db_session.add(
        ArrivalVisit(
            plan_id=visit_plan.id,
            person_id=visit_person,
            lineage_id=str(uuid4()),
            status="expected",
            employee_id=visit_id,
            history=[],
        )
    )
    db_session.commit()
    blocked_by_visit = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": visit_id},
    )
    assert blocked_by_visit.status_code == 409, blocked_by_visit.text
    assert blocked_by_visit.json() == {"detail": ARRIVAL_MESSAGE}


def test_occupancy_uses_merges_and_formats_multiple_reasons(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    organization_id = owner.active_organization_id or 0
    target = create_dormitory(client)
    beta = create_dormitory(client, "Бета")
    alpha = create_dormitory(client, "Альфа")
    root = direct_employee(db_session, organization_id, "Корнева Анна")
    member = direct_employee(db_session, organization_id, "Участникова Анна")
    db_session.commit()
    legacy_merge(db_session, member.id, root.id, owner.id)
    db_session.add_all(
        [
            Resident(dormitory_id=alpha, employee_id=member.id, full_name=member.full_name),
            Resident(dormitory_id=beta, employee_id=root.id, full_name=root.full_name),
            PersonnelInflow(dormitory_id=alpha, employee_id=member.id, full_name=member.full_name),
        ]
    )
    db_session.commit()
    expected = {
        "dormitories": [
            {"id": alpha, "name": "Альфа"},
            {"id": beta, "name": "Бета"},
        ],
        "message": (
            "Сотрудник занят: проживает в общежитиях «Альфа», «Бета»; "
            "состоит в притоке общежития «Альфа»"
        ),
    }

    [by_member] = lookup(client, "Участникова", target)
    assert by_member["id"] == root.id
    assert by_member["occupied"] == expected
    [by_root] = lookup(client, "Корнева", target)
    assert by_root["id"] == root.id
    assert by_root["occupied"] == expected
    checked = client.post(API + "/check", json={"full_name": "Участникова Анна"})
    assert checked.status_code == 200, checked.text
    checked_ids = {item["id"] for item in checked.json()["candidates"]}
    assert root.id in checked_ids and member.id not in checked_ids

    blocked = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": member.id},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json() == {"detail": expected["message"]}


def test_arrival_update_excludes_itself_when_moving_plan(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    first = create_dormitory(client)
    second = create_dormitory(client, TARGET_NAME)
    employee_id = new_card(client, "Свободный План")
    plan = client.post(
        API + "/arrivals",
        json=arrival_payload(
            client,
            first,
            today().isoformat(),
            [arrival_person(employee_id, "Свободный План")],
        ),
    )
    assert plan.status_code == 201, plan.text
    body = plan.json()
    people = [
        {**person, "employee_id": body["employee_ids"][person["id"]]} for person in body["people"]
    ]
    moved = client.put(
        f"{API}/arrivals/{body['id']}",
        json=arrival_payload(
            client,
            second,
            body["date"],
            people,
            revision=body["revision"],
        ),
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["dormitory_id"] == second


def test_outflow_only_employee_is_free(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    target = create_dormitory(client)
    other = create_dormitory(client, TARGET_NAME)
    outflow = create(
        client, other, table="outflow", fields={"full_name": "Ушедший Сотрудник", "phone": ""}
    )
    employee_id = outflow["employee_id"]
    [found] = lookup(client, "Ушедший", target)
    assert found["occupied"] is None
    accepted = client.post(
        API + "/rows",
        json={"dormitory_id": target, "table_key": "residents", "employee_id": employee_id},
    )
    assert accepted.status_code == 201, accepted.text
