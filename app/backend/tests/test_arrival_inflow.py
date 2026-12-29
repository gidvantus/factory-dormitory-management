"""Подтверждение приезда комендантом и одноразовая настройка переноса полей."""

from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.arrival_plans import report_arrivals
from app.models.arrival_plan import ArrivalVisit
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.organization import OrganizationMember
from app.models.resident import Resident
from app.models.role_permission import RolePermission
from app.table_data import columns_for, named_phone_column
from tests.conftest import sign_in
from tests.test_arrival_fields import API, body
from tests.test_custom_tab_options import create
from tests.test_reports import create_dormitory


def setup_plan(
    client: TestClient, db: Session, *, extra: bool = False
) -> tuple[int, str, dict[str, Any]]:
    sign_in(client, db)
    dorm = create_dormitory(client)
    tab = create(client, dorm, data_source="arrival_plan", period_mode="month")
    data = body(dorm)
    for index, person in enumerate(data["people"]):
        employee = client.post(
            "/api/personnel/employees",
            json={
                "full_name": f"Соколов Алексей {index}",
                "personnel_number": f"00{index}",
                "phone": f"+7912000000{index}",
            },
        )
        assert employee.status_code == 201, employee.text
        person["employee_id"] = employee.json()["employee_id"]
        if not extra:
            person["custom_values"].pop("workdate", None)
    if extra:
        data["custom_values"].update(transport="Автобус", transfer=True)
    created = client.post(API, json=data)
    assert created.status_code == 201, created.text
    return dorm, f"/api/dormitories/{dorm}/tabs/{tab['id']}", created.json()


def decision(plan: dict[str, Any], status: str = "arrived", index: int = 0) -> dict[str, Any]:
    return {
        "plan_id": plan["id"],
        "person_id": plan["people"][index]["id"],
        "revision": plan["revision"],
        "status": status,
    }


def test_commandant_confirm_once_without_personnel_or_settings(
    client: TestClient,
    db_session: Session,
) -> None:
    db = db_session
    dorm, base, plan = setup_plan(client, db)
    member = db.scalar(select(OrganizationMember))
    assert member
    member.role = "commandant"
    stored = db.get(Dormitory, dorm)
    assert stored
    stored.curator_id = member.user_id
    db.add(
        RolePermission(
            organization_id=member.organization_id,
            role="commandant",
            personnel_enabled=False,
            table_settings_enabled=False,
        )
    )
    db.commit()
    assert client.get(API).status_code == 403
    assert client.put(base + "/arrival-inflow", json={}).status_code == 403
    url = base + "/arrival-status"
    payload = decision(plan)
    response = client.post(url, json=payload)
    assert response.status_code == 204, response.text
    assert client.post(url, json=payload).status_code == 204
    (row,) = db.scalars(select(PersonnelInflow))
    assert row.employee_id == plan["employee_ids"][payload["person_id"]]
    assert row.dormitory_id == dorm and row.processed_as is None
    assert row.full_name == "Соколов Алексей 0" and row.personnel_number == "000"
    phone = named_phone_column(columns_for(db, dorm, "inflow"))
    assert phone and row.custom_values[str(phone.id)] == "+79120000000"
    assert row.settlement_date == date.fromisoformat(plan["date"])
    assert row.shift_count == 15 and row.notes == "Встреча в 09:00"
    assert db.scalar(select(Resident)) is None
    (visit,) = db.scalars(select(ArrivalVisit))
    assert visit.status == "arrived" and len(visit.history) == 1
    assert visit.history[0]["inflow_id"] == row.id
    rows = client.get(base + "/arrival-rows?from=2026-10-01&to=2026-10-31").json()
    assert rows[0]["status"] == "arrived" and "Приехал" in rows[0]["custom_values"].values()
    assert rows[1]["status"] == "expected" and rows[1]["revision"] == 1
    assert client.post(url, json={**payload, "revision": 1, "status": "no_show"}).status_code == 409
    settle = f"/api/dormitories/{dorm}/inflow/{row.id}/settle"
    preview = client.post(settle + "/preview")
    assert preview.status_code == 200, preview.text
    saved = client.post(settle, json={"preview_token": preview.json()["preview_token"]})
    assert saved.status_code == 201, saved.text
    (resident,) = db.scalars(select(Resident))
    assert resident.employee_id == row.employee_id and resident.shift_count == 15
    assert resident.full_name == row.full_name and resident.phone == "+79120000000"
    assert client.post(url, json=payload).status_code == 204
    assert list(db.scalars(select(PersonnelInflow))) == [row]


def test_no_show_report_then_late_arrival(client: TestClient, db_session: Session) -> None:
    dorm, base, plan = setup_plan(client, db_session)
    url = base + "/arrival-status"
    payload = decision(plan, "no_show")
    for _ in range(2):
        assert client.post(url, json=payload).status_code == 204
    assert db_session.scalar(select(PersonnelInflow)) is None
    current = client.get(f"{API}/{plan['id']}").json()
    assert current["workflow"][payload["person_id"]]["status"] == "no_show"
    day = date.fromisoformat(plan["date"])
    assert report_arrivals(db_session, dorm, day, day)[day] == 1
    assert client.post(url, json=decision(current)).status_code == 204
    assert report_arrivals(db_session, dorm, day, day)[day] == 2
    assert db_session.scalar(select(PersonnelInflow)) is not None


def test_no_show_does_not_block_adding_people_if_card_is_elsewhere(
    client: TestClient,
    db_session: Session,
) -> None:
    dorm, base, plan = setup_plan(client, db_session)
    assert client.post(base + "/arrival-status", json=decision(plan, "no_show")).status_code == 204
    other = create_dormitory(client, "Новый дом")
    card = plan["employee_ids"][plan["people"][0]["id"]]
    db_session.add(PersonnelInflow(employee_id=card, dormitory_id=other))
    db_session.commit()
    payload = body(dorm)
    payload.update(
        revision=1,
        count=3,
        people=[
            {"id": p["id"], "employee_id": plan["employee_ids"][p["id"]], "custom_values": {}}
            for p in plan["people"]
        ]
        + [{"id": str(uuid4()), "full_name": "Новый сотрудник"}],
    )
    updated = client.put(f"{API}/{plan['id']}", json=payload)
    assert updated.status_code == 200, updated.text
    assert updated.json()["count"] == 3
    # Оформить поздний приезд в исходное общежитие при этом нельзя.
    assert client.post(base + "/arrival-status", json=decision(updated.json())).status_code == 409


def test_mismatched_columns_rollback_and_reuse_saved_mapping(
    client: TestClient,
    db_session: Session,
) -> None:
    db = db_session
    dorm, base, plan = setup_plan(client, db, extra=True)
    settings = base + "/arrival-inflow"
    url = base + "/arrival-status"
    response = client.post(url, json=decision(plan))
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "arrival_mapping"
    assert db.scalar(select(ArrivalVisit)) is None
    assert db.scalar(select(PersonnelInflow)) is None
    before = client.get(settings).json()

    def add_column(name: str, kind: str) -> int:
        response = client.post(
            f"/api/dormitories/{dorm}/tables/inflow/columns", json={"name": name, "kind": kind}
        )
        assert response.status_code == 201, response.text
        return int(response.json()["id"])

    work = add_column("Выход", "date")
    transport = add_column("Как добирается", "text")
    manager = add_column("Ответственный", "text")
    config = client.get(settings).json()
    mappings = {field["id"]: field["target_id"] for field in config["fields"]}
    mappings.update(
        {
            "person:workdate": work,
            "arrival:transfer": None,
            "arrival:transport": transport,
            "manager": manager,
        }
    )
    save = {"mappings": mappings, "revision": config["revision"]}
    assert client.put(settings, json={**save, "revision": before["revision"]}).status_code == 409
    for target in (transport, work, 999999):
        invalid = {**mappings, "manager": target}
        assert client.put(settings, json={**save, "mappings": invalid}).status_code == 422
    assert client.put(settings, json=save).status_code == 204
    result = client.post(url, json=decision(plan))
    assert result.status_code == 204, result.text
    assert client.post(url, json=decision(plan, index=1)).status_code == 409
    current = client.get(f"{API}/{plan['id']}").json()
    assert client.post(url, json=decision(current, index=1)).status_code == 204
    rows = list(db.scalars(select(PersonnelInflow).order_by(PersonnelInflow.id)))
    assert len(rows) == 2
    assert rows[0].custom_values[str(work)] == "2026-10-28"
    assert str(work) not in rows[1].custom_values
    assert [row.shift_count for row in rows] == [15, 30]
    for row in rows:
        assert row.custom_values[str(transport)] == "Автобус"
        assert row.custom_values[str(manager)] == next(iter(plan["manager_names"].values()))


@pytest.mark.parametrize("reason", ["dorm", "person", "hidden", "archive", "inflow", "occupied"])
def test_conflicts_leave_status_and_inflow_intact(
    client: TestClient,
    db_session: Session,
    reason: str,
) -> None:
    db = db_session
    dorm, base, plan = setup_plan(client, db)
    stored = db.get(Dormitory, dorm)
    assert stored
    payload = decision(plan)
    if reason == "dorm":
        other = create_dormitory(client, "Другой дом")
        tab = create(client, other, data_source="arrival_plan")
        base = f"/api/dormitories/{other}/tabs/{tab['id']}"
    elif reason == "person":
        payload["person_id"] = str(uuid4())
    elif reason == "hidden":
        assert client.patch(base, json={"is_active": False}).status_code == 200
    elif reason == "archive":
        stored.is_archived = True
    elif reason == "inflow":
        stored.section_states = {"inflow": "hidden"}
    else:
        db.add(
            PersonnelInflow(
                dormitory_id=dorm, employee_id=plan["employee_ids"][payload["person_id"]]
            )
        )
    db.commit()
    response = client.post(base + "/arrival-status", json=payload)
    assert response.status_code in (404, 409), response.text
    assert db.scalar(select(ArrivalVisit)) is None
    assert len(list(db.scalars(select(PersonnelInflow)))) == int(reason == "occupied")
