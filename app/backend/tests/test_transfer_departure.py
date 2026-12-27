"""Перевод с неверной датой выезда и исправление ранее оформленной записи."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import hostel_occupancy, personnel, resident_history
from app.api import inflow as inflow_api
from app.api import residents as residents_api
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.personnel import EmployeeEvent
from app.models.resident import Resident
from tests.conftest import add_colleague, login, sign_in
from tests.test_reports import create_dormitory
from tests.test_resident_payments import column, setup
from tests.test_resident_transfer import payload, preview
from tests.test_transfer_occupancy import (
    END,
    FIRST_TARGET_DAY,
    LAST_SOURCE_DAY,
    START,
    assert_counts,
    build_hostel,
    place_counts,
    roster,
    source_resident,
)


def test_future_transfer_rejected_without_changing_either_dormitory(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, resident_id = setup(client, db_session)
    target = create_dormitory(client, "Принимающее")
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: LAST_SOURCE_DAY)
    plan = preview(client, source, resident_id, target)
    url = f"/api/dormitories/{source}/residents/{resident_id}/transfer"
    data = payload(target, plan, True)
    failed = client.post(url, json={**data, "departure_date": FIRST_TARGET_DAY.isoformat()})
    assert failed.status_code == 422, failed.text
    assert "позже сегодняшнего дня" in failed.json()["detail"]
    assert db_session.get(Resident, resident_id, populate_existing=True) is not None
    assert not db_session.scalar(
        select(PersonnelOutflow.id).where(PersonnelOutflow.dormitory_id == source)
    )
    assert not db_session.scalar(
        select(PersonnelInflow.id).where(PersonnelInflow.dormitory_id == target)
    )
    result = client.post(url, json={**data, "departure_date": LAST_SOURCE_DAY.isoformat()})
    assert result.status_code == 200, result.text


def test_correct_custom_outflow_column_and_preserve_reason(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, resident_id = setup(client, db_session)
    target = create_dormitory(client, "Принимающее")
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: END)
    columns = f"/api/dormitories/{source}/tables/outflow/columns"
    old = next(col for col in client.get(columns).json() if col["builtin_key"] == "departure_date")
    assert client.delete(f"{columns}/{old['id']}").status_code == 204
    custom = column(client, source, "outflow", "Дата выселения", "date")
    plan = preview(client, source, resident_id, target)
    moved = client.post(
        f"/api/dormitories/{source}/residents/{resident_id}/transfer",
        json={**payload(target, plan, True), "departure_date": END.isoformat()},
    )
    assert moved.is_success, moved.text
    ids = moved.json()
    base = f"/api/dormitories/{target}/inflow/{ids['inflow_id']}"
    initial = client.post(base + "/settle/preview").json()
    response = client.patch(
        base + "/transfer-departure",
        json={
            "preview_token": initial["preview_token"],
            "departure_date": LAST_SOURCE_DAY.isoformat(),
        },
    )
    assert response.status_code == 204, response.text
    outflow = db_session.get(PersonnelOutflow, ids["outflow_id"], populate_existing=True)
    assert outflow is not None and outflow.reason == "Перевод"
    assert outflow.departure_date == LAST_SOURCE_DAY
    assert outflow.custom_values[str(custom["id"])] == LAST_SOURCE_DAY.isoformat()


def test_commandant_cannot_change_transfer_from_another_dormitory(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, resident_id = setup(client, db_session)
    target = create_dormitory(client, "Принимающее")
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: END)
    plan = preview(client, source, resident_id, target)
    moved = client.post(
        f"/api/dormitories/{source}/residents/{resident_id}/transfer",
        json={**payload(target, plan, True), "departure_date": LAST_SOURCE_DAY.isoformat()},
    )
    assert moved.is_success, moved.text
    ids = moved.json()
    base = f"/api/dormitories/{target}/inflow/{ids['inflow_id']}"
    dormitory = db_session.get(Dormitory, target)
    assert dormitory is not None
    commandant = add_colleague(db_session, dormitory.organization_id, role="commandant")
    dormitory.curator_id = commandant.id
    db_session.commit()
    assert login(client, commandant.email).is_success
    check = client.post(base + "/settle/preview")
    assert check.is_success, check.text
    assert check.json()["can_correct_transfer_departure"] is False
    denied = client.patch(
        base + "/transfer-departure",
        json={"preview_token": check.json()["preview_token"], "departure_date": END.isoformat()},
    )
    assert denied.status_code == 404, denied.text
    outflow = db_session.get(PersonnelOutflow, ids["outflow_id"], populate_existing=True)
    assert outflow is not None and outflow.departure_date == LAST_SOURCE_DAY


@pytest.mark.parametrize("original", [date(2026, 12, 31), date(2026, 12, 13)])
def test_correct_pending_transfer_reschedules_stay_and_requires_new_confirmation(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch, original: date
) -> None:
    sign_in(client, db_session)
    today = END
    for module in (hostel_occupancy, resident_history, residents_api, inflow_api):
        monkeypatch.setattr(module, "occupancy_today", lambda: today)
    monkeypatch.setattr(personnel, "today", lambda: today)
    source = create_dormitory(client, "Исходное")
    target = create_dormitory(client, "Принимающее")
    old_hostel, _ = build_hostel(client, db_session, source, "Корпус 1")
    new_hostel, _ = build_hostel(client, db_session, target, "Корпус 2")
    resident_id = source_resident(client, source, old_hostel)
    path = f"/api/dormitories/{source}/residents/{resident_id}/transfer"
    selection = {"target_dormitory_id": target, "month": "2026-12-01"}
    plan = client.post(path + "/preview", json=selection)
    assert plan.is_success, plan.text
    # Сдвиг часов позволяет воспроизвести старый перевод с будущим выездом.
    today = max(END, original)
    moved = client.post(
        path,
        json={
            **payload(target, plan.json(), True),
            **selection,
            "departure_date": original.isoformat(),
        },
    )
    assert moved.is_success, moved.text
    today = END
    ids = moved.json()
    base = f"/api/dormitories/{target}/inflow/{ids['inflow_id']}"
    correction = base + "/transfer-departure"
    initial = client.post(base + "/settle/preview").json()
    assert initial["can_correct_transfer_departure"] is True
    assert initial["transfer_departure_date"] == original.isoformat()
    token = {"preview_token": initial["preview_token"]}
    for invalid in (today + timedelta(days=1), START - timedelta(days=1)):
        failed = client.patch(correction, json={**token, "departure_date": invalid.isoformat()})
        assert failed.status_code == 422, failed.text
    if original > today:
        assert (
            client.post(
                base + "/settle", json={**token, "settlement_date": today.isoformat()}
            ).status_code
            == 422
        )

    request = {**token, "departure_date": LAST_SOURCE_DAY.isoformat()}
    corrected = client.patch(correction, json=request)
    assert corrected.status_code == 204, corrected.text
    assert client.patch(correction, json=request).status_code == 409
    assert (
        client.post(
            base + "/settle", json={**token, "settlement_date": today.isoformat()}
        ).status_code
        == 409
    )
    db_session.expire_all()
    outflow = db_session.get(PersonnelOutflow, ids["outflow_id"])
    assert outflow is not None and outflow.departure_date == LAST_SOURCE_DAY
    events = db_session.scalars(
        select(EmployeeEvent).where(
            EmployeeEvent.dormitory_id == source, EmployeeEvent.kind == "outflow"
        )
    ).all()
    assert len(events) == 2 and all(item.happened_on == LAST_SOURCE_DAY for item in events)
    assert roster(client, source, LAST_SOURCE_DAY) == [resident_id]
    assert roster(client, source, FIRST_TARGET_DAY) == []
    occupied = {(START + timedelta(days=index)).isoformat(): 1 for index in range(6)}
    expected = {**occupied, FIRST_TARGET_DAY.isoformat(): 0, END.isoformat(): 0}
    assert_counts(place_counts(client, source), expected)
    assert_counts(place_counts(client, target), dict.fromkeys(expected, 0))

    refreshed = client.post(base + "/settle/preview").json()
    assert refreshed["transfer_departure_date"] == LAST_SOURCE_DAY.isoformat()
    approved = {"preview_token": refreshed["preview_token"]}
    settled = client.post(
        base + "/settle",
        json={
            **approved,
            "settlement_date": FIRST_TARGET_DAY.isoformat(),
            "hostel_id": new_hostel,
        },
    )
    assert settled.status_code == 201, settled.text
    assert_counts(
        place_counts(client, target),
        {**dict.fromkeys(occupied, 0), FIRST_TARGET_DAY.isoformat(): 1, END.isoformat(): 1},
    )
    assert (
        client.patch(correction, json={**approved, "departure_date": END.isoformat()}).status_code
        == 409
    )
