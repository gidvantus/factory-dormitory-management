"""Статусы из общежитий и чтение планов с историей прежних действий."""

from copy import deepcopy
from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.arrival_plans import report_arrivals
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.inflow import PersonnelInflow
from app.models.personnel import Employee, EmployeeEvent
from app.models.resident import Resident
from tests.conftest import sign_in
from tests.test_arrival_fields import API, body, legacy_arrived
from tests.test_custom_tab_options import create as create_tab
from tests.test_personnel import create as create_employee
from tests.test_reports import create_dormitory


def prepare(client: TestClient, db: Session) -> dict[str, Any]:
    sign_in(client, db)
    payload = body(create_dormitory(client))
    payload["people"][0]["full_name"] = "Петров Пётр"
    response = client.post(API, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def legacy_move(db: Session, plan: dict[str, Any], destination: date, count: int = 1) -> str:
    """Снимок двух дат с историческим переносом. В исходной дате запись скрыта."""
    source = db.get(ArrivalPlan, plan["id"])
    assert source and source.people
    people = [{**deepcopy(person), "id": str(uuid4())} for person in source.people[:count]]
    target = ArrivalPlan(
        id=str(uuid4()),
        dormitory_id=source.dormitory_id,
        date=destination,
        people=people,
        names=[person["full_name"] for person in people],
        count=count,
        custom_values=deepcopy(source.custom_values),
    )
    db.add(target)
    for index, person in enumerate(people):
        original = source.people[index]
        lineage = str(uuid4())
        source.visits.append(
            ArrivalVisit(
                lineage_id=lineage,
                person_id=original["id"],
                employee_id=original.get("employee_id"),
                status="moved",
                destination={
                    "plan_id": target.id,
                    "person_id": person["id"],
                    "date": destination.isoformat(),
                    "dormitory_id": source.dormitory_id,
                },
            )
        )
        target.visits.append(
            ArrivalVisit(
                lineage_id=lineage,
                person_id=person["id"],
                employee_id=person.get("employee_id"),
                status="expected",
                origin={
                    "plan_id": source.id,
                    "person_id": original["id"],
                    "date": plan["date"],
                    "dormitory_id": source.dormitory_id,
                },
            )
        )
    source.revision += count
    db.commit()
    return target.id


@pytest.mark.parametrize(
    ("action", "values"),
    [
        ("status", {"status": "arrived"}),
        ("status", {"status": "no_show"}),
        ("status", {"status": "expected"}),
        ("move", {"date": "2026-10-29"}),
        ("undo-move", {}),
        ("settle", {}),
    ],
)
def test_personnel_marks_and_moves_are_unavailable(
    client: TestClient, db_session: Session, action: str, values: dict[str, Any]
) -> None:
    plan = prepare(client, db_session)
    url = f"{API}/{plan['id']}"
    response = client.post(
        f"{url}/people/{plan['people'][0]['id']}/{action}",
        json={"revision": plan["revision"], **values},
    )
    assert response.status_code == 404, response.text
    unchanged = client.get(url).json()
    assert unchanged["workflow"] == {}
    assert unchanged["revision"] == plan["revision"]
    assert db_session.scalar(select(func.count()).select_from(ArrivalPlan)) == 1
    for model in (Resident, Employee, EmployeeEvent, PersonnelInflow):
        assert db_session.scalar(select(func.count()).select_from(model)) == 0


def test_no_show_in_dormitory_is_idempotent_and_requires_matching_revision(
    client: TestClient, db_session: Session
) -> None:
    plan = prepare(client, db_session)
    dorm = plan["dormitory_id"]
    tab = create_tab(client, dorm, data_source="arrival_plan")
    url = f"/api/dormitories/{dorm}/tabs/{tab['id']}/arrival-status"
    first, second = (person["id"] for person in plan["people"])
    payload = {
        "plan_id": plan["id"],
        "person_id": first,
        "revision": plan["revision"],
        "status": "no_show",
    }
    for _ in range(2):
        response = client.post(url, json=payload)
        assert response.status_code == 204, response.text
    assert client.post(url, json={**payload, "person_id": second}).status_code == 409
    saved = client.get(f"{API}/{plan['id']}").json()
    assert saved["revision"] == plan["revision"] + 1
    assert list(saved["workflow"]) == [first]
    assert saved["workflow"][first]["status"] == "no_show"
    assert len(saved["workflow"][first]["history"]) == 1
    day = date.fromisoformat(plan["date"])
    assert report_arrivals(db_session, dorm, day, day) == {day: 1}
    assert db_session.scalar(select(func.count()).select_from(PersonnelInflow)) == 0
    assert db_session.scalar(select(func.count()).select_from(Resident)) == 0


def test_arrived_person_keeps_personal_fields_editable(
    client: TestClient, db_session: Session
) -> None:
    plan = legacy_arrived(client, db_session, prepare(client, db_session))
    payload = {
        key: plan[key]
        for key in ("dormitory_id", "date", "count", "people", "custom_values", "revision")
    }
    payload["settings_revision"] = 0
    payload["people"][0]["custom_values"]["shifts"] = "30"
    response = client.put(f"{API}/{plan['id']}", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["people"][0]["custom_values"]["shifts"] == "30"
    assert response.json()["workflow"][plan["people"][0]["id"]]["status"] == "arrived"
    assert db_session.scalar(select(func.count()).select_from(Resident)) == 0


def test_archived_source_is_readable_but_cannot_be_changed(
    client: TestClient, db_session: Session
) -> None:
    plan = legacy_arrived(client, db_session, prepare(client, db_session))
    assert (
        client.patch(
            f"/api/dormitories/{plan['dormitory_id']}", json={"is_archived": True}
        ).status_code
        == 200
    )
    source = client.get(f"{API}/{plan['id']}")
    assert source.status_code == 200
    assert source.json()["is_archived"] is True
    assert source.json()["dormitory_name"] == "Северное"
    assert client.delete(f"{API}/{plan['id']}?revision={plan['revision']}").status_code == 409


def test_audit_masks_arbitrary_personal_and_shared_snapshot_values() -> None:
    from app.audit import mask

    masked = mask(
        {
            "personal_values": {"custom-id": "Телефон +79000000000"},
            "arrival_values": {"comment-id": "Секретная заметка"},
        }
    )
    assert "79000000000" not in str(masked)
    assert "Секретная заметка" not in str(masked)


def test_legacy_settlement_preserves_resident_link_and_snapshot(
    client: TestClient, db_session: Session
) -> None:
    plan = legacy_arrived(client, db_session, prepare(client, db_session))
    resident = Resident(
        dormitory_id=plan["dormitory_id"], full_name="Петров Пётр", notes="Ранее заселён"
    )
    db_session.add(resident)
    db_session.flush()
    row = db_session.get(ArrivalPlan, plan["id"])
    assert row
    visit = row.visits[0]
    visit.status = "settled"
    visit.resident = resident
    visit.settlement = {"settlement_date": "2026-10-27", "arrival_values": plan["custom_values"]}
    db_session.commit()
    response = client.get(f"{API}/{plan['id']}")
    assert response.status_code == 200
    saved = response.json()
    legacy = saved["workflow"][plan["people"][0]["id"]]
    assert legacy["status"] == "arrived"
    assert legacy["resident"]["id"] == resident.id
    assert legacy["settlement"] == visit.settlement
    assert saved["revision"] == plan["revision"]
    db_session.refresh(visit)
    assert visit.status == "settled"  # Чтение не переписывает старые данные.
    assert client.delete(f"{API}/{plan['id']}?revision={plan['revision']}").status_code == 409
    db_session.refresh(resident)
    assert resident.notes == "Ранее заселён"
    assert db_session.scalar(select(func.count()).select_from(Resident)) == 1


def test_legacy_people_keep_stable_ids_and_other_organizations_cannot_change_them(
    client: TestClient, db_session: Session
) -> None:
    plan = prepare(client, db_session)
    row = db_session.get(ArrivalPlan, plan["id"])
    assert row
    row.people = None
    db_session.commit()
    legacy = client.get(f"{API}/{plan['id']}").json()
    saved = legacy_arrived(client, db_session, legacy)
    assert saved["people"][0]["id"] == legacy["people"][0]["id"]
    client.post("/api/auth/logout")
    sign_in(client, db_session, email="other-workflow@example.com")
    assert client.get(f"{API}/{plan['id']}").status_code == 404
    assert client.delete(f"{API}/{plan['id']}?revision={saved['revision']}").status_code == 404


def test_edit_source_after_legacy_move_preserves_history_and_target(
    client: TestClient, db_session: Session
) -> None:
    plan = prepare(client, db_session)
    target_id = legacy_move(db_session, plan, date(2026, 10, 29))
    source = client.get(f"{API}/{plan['id']}").json()
    assert source["people"] == [plan["people"][1]]
    assert source["count"] == 1 and source["workflow"] == {}
    target = client.get(f"{API}/{target_id}").json()
    person = target["people"][0]
    assert person["custom_values"] == plan["people"][0]["custom_values"]
    assert target["workflow"][person["id"]]["origin"]["date"] == plan["date"]
    assert target["manager_names"][person["id"]] == plan["manager_names"][plan["people"][0]["id"]]
    assert client.delete(f"{API}/{target_id}?revision={target['revision']}").status_code == 409
    payload = {
        key: source[key]
        for key in ("dormitory_id", "date", "count", "people", "custom_values", "revision")
    }
    payload["settings_revision"] = 0
    payload["people"][0]["custom_values"]["shifts"] = "25"
    response = client.put(f"{API}/{source['id']}", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["count"] == 1
    assert response.json()["people"][0]["custom_values"]["shifts"] == "25"
    raw = db_session.get(ArrivalPlan, source["id"])
    assert raw and raw.count == 2 and any(visit.status == "moved" for visit in raw.visits)
    assert client.get(f"{API}/{target_id}").json() == target
    assert report_arrivals(
        db_session, plan["dormitory_id"], date(2026, 10, 27), date(2026, 10, 29)
    ) == {date(2026, 10, 27): 1, date(2026, 10, 29): 1}


def test_legacy_moved_employee_stays_linked_without_duplicate_on_either_date(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    employee = create_employee(client, dorm)["employee_id"]
    url = f"{API}/from-employee/{employee}"
    original = {"dormitory_id": dorm, "date": "2026-11-24"}
    next_day = date(2026, 11, 25)
    destination = {**original, "date": next_day.isoformat()}
    plan = client.post(url, json=original).json()["plan"]
    target_id = legacy_move(db_session, plan, next_day)
    repeated = client.post(url, json=destination).json()
    assert repeated["created"] is False and repeated["plan"]["id"] == target_id
    assert repeated["plan"]["count"] == 1
    added_again = client.post(url, json=original).json()
    assert added_again["created"] is True and added_again["plan"]["count"] == 1
    assert client.post(url, json=original).json()["created"] is False


def test_can_add_people_to_a_day_after_everyone_moved_away(
    client: TestClient, db_session: Session
) -> None:
    plan = prepare(client, db_session)
    legacy_move(db_session, plan, date(2026, 10, 29), count=2)
    empty = client.get(f"{API}/{plan['id']}").json()
    assert empty["count"] == 0 and empty["people"] == [] and empty["names"] == []
    payload = body(plan["dormitory_id"])
    payload["people"] = payload["people"][:1]
    payload["people"][0]["full_name"] = "Новый человек"
    payload["count"] = 1
    payload["revision"] = empty["revision"]
    response = client.put(f"{API}/{plan['id']}", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["count"] == 1
    assert response.json()["names"] == ["Новый человек"]
    raw = db_session.get(ArrivalPlan, plan["id"])
    assert raw and raw.count == 3 and len(raw.visits) == 2
    assert db_session.scalar(select(func.count()).select_from(Resident)) == 0
