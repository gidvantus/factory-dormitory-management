"""Персональные изменения в заезде и их отражение у коменданта."""

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.arrival_plans import report_arrivals
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.personnel import Employee
from tests.conftest import add_colleague, sign_in
from tests.test_arrival_fields import API, body
from tests.test_arrival_inflow import decision, setup_plan
from tests.test_arrival_managers import managers
from tests.test_custom_tab_options import create
from tests.test_reports import create_dormitory


def person_url(plan: dict[str, Any], index: int = 0) -> str:
    return f"{API}/{plan['id']}/people/{plan['people'][index]['id']}"


def rows(client: TestClient, base: str) -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = client.get(
        base + "/arrival-rows?from=2026-10-01&to=2026-10-31"
    ).json()
    return data


def test_cancel_blocks_inflow_then_remove_both_people(
    client: TestClient, db_session: Session
) -> None:
    dorm, base, plan = setup_plan(client, db_session)
    path = person_url(plan)
    result = client.post(path + "/cancel", json={"revision": plan["revision"]})
    assert result.status_code == 200, result.text
    current = result.json()["plans"][0]
    assert current["workflow"][plan["people"][0]["id"]]["status"] == "cancelled"
    day = date.fromisoformat(plan["date"])
    assert report_arrivals(db_session, dorm, day, day) == {day: 1}
    first, second = rows(client, base)
    assert first["status"] == "cancelled" and "Отменил приезд" in first["custom_values"].values()
    assert second["status"] == "expected"
    assert client.post(base + "/arrival-status", json=decision(current)).status_code == 409
    assert db_session.scalar(select(PersonnelInflow)) is None
    assert client.delete(path, params={"revision": plan["revision"]}).status_code == 409
    removed = client.delete(path, params={"revision": current["revision"]})
    assert removed.status_code == 200, removed.text
    remaining = removed.json()["plans"][0]
    assert remaining["people"] == plan["people"][1:] and remaining["count"] == 1
    assert len(rows(client, base)) == 1
    assert db_session.get(Employee, first["employee_id"]) is not None
    last = client.delete(person_url(remaining), params={"revision": remaining["revision"]})
    assert last.json() == {"plans": [], "deleted_plan_ids": [plan["id"]]}
    assert rows(client, base) == []
    assert db_session.scalar(select(ArrivalVisit)) is None
    assert db_session.get(ArrivalPlan, plan["id"]) is None


def test_move_after_no_show_to_new_dorm_and_back_to_existing_group(
    client: TestClient, db_session: Session
) -> None:
    dorm, base, plan = setup_plan(client, db_session)
    other = create_dormitory(client, "Другой дом")
    tab = create(client, other, data_source="arrival_plan", period_mode="month")
    target_base = f"/api/dormitories/{other}/tabs/{tab['id']}"
    assert client.post(base + "/arrival-status", json=decision(plan, "no_show")).status_code == 204
    move = {"revision": 1, "date": "2026-10-28", "dormitory_id": other}
    moved = client.post(person_url(plan) + "/reschedule", json=move)
    assert moved.status_code == 200, moved.text
    target, source = moved.json()["plans"]
    first = plan["people"][0]["id"]
    new = target["people"][0]["id"]
    assert source["count"] == target["count"] == 1
    assert target["workflow"][new]["status"] == "expected"
    assert target["workflow"][new]["history"][0]["action"] == "no_show"
    assert target["people"][0]["custom_values"] == plan["people"][0]["custom_values"]
    assert target["manager_names"][new] == plan["manager_names"][first]
    assert rows(client, base)[0]["person_id"] == plan["people"][1]["id"]
    (visible,) = rows(client, target_base)
    assert visible["employee_id"] == plan["employee_ids"][first]
    assert visible["date"] == "2026-10-28" and visible["status"] == "expected"
    day = date.fromisoformat(visible["date"])
    assert report_arrivals(db_session, other, day, day) == {day: 1}
    back = {"revision": target["revision"], "date": plan["date"], "dormitory_id": dorm}
    returned = client.post(person_url(target) + "/reschedule", json=back)
    assert returned.status_code == 200, returned.text
    assert returned.json()["deleted_plan_ids"] == [target["id"]]
    assert rows(client, target_base) == []
    assert len(rows(client, base)) == 2
    restored = returned.json()["plans"][0]
    assert (
        client.post(base + "/arrival-status", json=decision(restored, index=1)).status_code == 204
    )
    (row,) = db_session.scalars(select(PersonnelInflow))
    assert row.shift_count == 15 and row.employee_id == visible["employee_id"]


def test_assign_card_to_blank_slot_after_moving_only_dormitory(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    other = create_dormitory(client, "Другой дом")
    data = body(dorm)
    plan = client.post(API, json=data).json()
    move = {"revision": plan["revision"], "date": plan["date"], "dormitory_id": other}
    moved = client.post(person_url(plan) + "/reschedule", json=move)
    assert moved.status_code == 200, moved.text
    target, source = moved.json()["plans"]
    assert source["people"] == plan["people"][1:]
    (person,) = target["people"]
    card = client.post(
        "/api/personnel/employees",
        json={
            "full_name": "Соколов Алексей Иванович",
            "personnel_number": "101",
            "phone": "+79120000009",
        },
    )
    assert card.status_code == 201, card.text
    employee = card.json()["employee_id"]
    person["employee_id"] = employee
    data.update(dormitory_id=other, count=1, people=[person], revision=target["revision"])
    updated = client.put(f"{API}/{target['id']}", json=data)
    assert updated.status_code == 200, updated.text
    result = updated.json()
    assert result["employee_ids"][person["id"]] == employee
    visit = result["workflow"][person["id"]]
    assert visit["employee_id"] == employee and visit["status"] == "expected"
    assert visit["history"][0]["action"] == "rescheduled_from"


def test_date_only_move_preserves_destination_and_blocks_duplicates(
    client: TestClient, db_session: Session
) -> None:
    dorm, base, plan = setup_plan(client, db_session)
    target = body(dorm)
    target.update(date="2026-10-28", count=1, custom_values={"comment": "Общая поездка"})
    target["people"] = target["people"][:1]
    target["people"][0]["employee_id"] = plan["employee_ids"][plan["people"][0]["id"]]
    assert client.post(API, json=target).status_code == 201
    move = {"revision": 0, "date": target["date"], "dormitory_id": dorm}
    assert client.post(person_url(plan) + "/reschedule", json=move).status_code == 409
    assert len(rows(client, base)) == 3
    moved = client.post(person_url(plan, 1) + "/reschedule", json=move)
    assert moved.status_code == 200, moved.text
    destination, source = moved.json()["plans"]
    assert destination["custom_values"] == target["custom_values"]
    assert destination["count"] == 2 and source["count"] == 1
    assert destination["people"][1]["custom_values"]["shifts"] == "30"
    assert client.post(person_url(plan) + "/reschedule", json=move).status_code == 409


@pytest.mark.parametrize("reason", ["arrived", "archived", "missing", "same"])
def test_refused_actions_keep_original_people(
    client: TestClient, db_session: Session, reason: str
) -> None:
    dorm, base, plan = setup_plan(client, db_session)
    path = person_url(plan)
    move = {"revision": 0, "date": "2026-10-28", "dormitory_id": dorm}
    if reason == "arrived":
        assert client.post(base + "/arrival-status", json=decision(plan)).status_code == 204
        move["revision"] = 1
        assert client.delete(path, params={"revision": 1}).status_code == 409
        assert client.post(path + "/cancel", json={"revision": 1}).status_code == 409
    elif reason == "archived":
        other = db_session.get(Dormitory, create_dormitory(client, "Закрыто"))
        assert other
        other.is_archived = True
        db_session.commit()
        move["dormitory_id"] = other.id
    elif reason == "missing":
        move["dormitory_id"] = 999999
    else:
        move["date"] = plan["date"]
    assert client.post(path + "/reschedule", json=move).status_code in (404, 409, 422)
    assert len(rows(client, base)) == 2
    assert len(list(db_session.scalars(select(PersonnelInflow)))) == int(reason == "arrived")


def test_manager_selection_on_create_edit_and_dormitory(
    client: TestClient, db_session: Session
) -> None:
    owner, manager = managers(client, db_session)
    assert owner.active_organization_id
    second = add_colleague(
        db_session, owner.active_organization_id, role="manager", email="manager2@example.com"
    )
    second.full_name = "Другой менеджер"
    db_session.commit()
    dorm = create_dormitory(client)
    tab = create(client, dorm, data_source="arrival_plan")
    base = f"/api/dormitories/{dorm}/tabs/{tab['id']}"
    data = body(dorm)
    first, other = data["people"]
    first.update(manager_id=manager.id, full_name="Иван Петров")
    created = client.post(API, json=data)
    assert created.status_code == 201, created.text
    saved = created.json()
    assert saved["manager_ids"] == {first["id"]: manager.id, other["id"]: owner.id}
    assert manager.full_name in rows(client, base)[0]["custom_values"].values()
    url = f"{API}/{saved['id']}"
    data["revision"] = saved["revision"]
    first["manager_id"] = second.id
    updated = client.put(url, json=data)
    assert updated.status_code == 200, updated.text
    left, right = rows(client, base)
    assert second.full_name in left["custom_values"].values()
    assert owner.full_name in right["custom_values"].values()
    manager.is_active = False
    db_session.commit()
    choices = client.get(API).json()["arrival_managers"]
    assert choices == [{"id": second.id, "full_name": second.full_name}]
    data["revision"] = updated.json()["revision"]
    for bad in (manager.id, owner.id, 999999):
        first["manager_id"] = bad
        assert client.put(url, json=data).status_code == 422
    assert client.get(url).json()["manager_names"][first["id"]] == second.full_name
