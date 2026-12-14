"""Заселение после перевода использует фактическую дату и место назначения."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import inflow as inflow_api
from app.models.hostel import Hostel
from app.models.resident import Resident
from tests.test_reports import create_dormitory
from tests.test_resident_payments import cell, column, setup
from tests.test_resident_transfer import payload, preview


def test_settle_transferred_employee_on_actual_date_in_selected_hostel(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, resident_id = setup(client, db_session)
    target = create_dormitory(client, "По новому адресу")
    available = Hostel(
        dormitory_id=target, name="Новый корпус", active_from_month=date(2026, 12, 1)
    )
    closed = Hostel(
        dormitory_id=target,
        name="Старый корпус",
        active_from_month=date(2026, 10, 1),
        active_until_month=date(2026, 12, 1),
    )
    db_session.add_all([available, closed])
    db_session.commit()
    available_id, closed_id = available.id, closed.id
    plan = preview(client, source, resident_id, target)
    moved = client.post(
        f"/api/dormitories/{source}/residents/{resident_id}/transfer",
        json={**payload(target, plan, True), "departure_date": "2026-12-15"},
    )
    assert moved.status_code == 200, moved.text
    ids = moved.json()
    evict = client.post(f"/api/dormitories/{source}/outflow/{ids['outflow_id']}/evict/preview")
    assert evict.status_code == 409, evict.text
    assert evict.json()["detail"] == "Выезд по переводу уже оформлен"
    changed = client.patch(
        f"/api/dormitories/{source}/outflow/{ids['outflow_id']}",
        json={"departure_date": "2026-12-16"},
    )
    assert changed.status_code == 409, changed.text
    settle = f"/api/dormitories/{target}/inflow/{ids['inflow_id']}/settle"
    response = client.post(f"{settle}/preview")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["transfer_departure_date"] == "2026-12-15"
    assert data["settlement_date"] is None
    assert data["transfer_hostel_id"] is None
    assert {item["id"] for item in data["transfer_hostels"]} == {available_id, closed_id}
    request = {"preview_token": data["preview_token"]}
    monkeypatch.setattr(inflow_api, "occupancy_today", lambda: date(2026, 12, 16))
    for fields in (
        {},
        {"settlement_date": "2026-12-14"},
        {"settlement_date": "2026-12-17"},
        {"settlement_date": "2026-12-16", "hostel_id": closed_id},
    ):
        rejected = client.post(settle, json={**request, **fields})
        assert rejected.status_code == 422, rejected.text
    result = client.post(
        settle, json={**request, "settlement_date": "2026-12-16", "hostel_id": available_id}
    )
    assert result.status_code == 201, result.text
    db_session.expire_all()
    resident = db_session.get(Resident, result.json()["row_id"])
    assert resident is not None
    assert resident.dormitory_id == target and resident.hostel_id == available_id
    assert result.json()["inflow"]["settlement_date"] == "2026-12-16"
    changed = client.patch(
        f"/api/dormitories/{target}/inflow/{ids['inflow_id']}",
        json={"settlement_date": "2026-12-15"},
    )
    assert changed.status_code == 409, changed.text


def test_settlement_after_transfer_keeps_cleared_inflow_cells_empty(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, resident_id = setup(client, db_session)
    target = create_dormitory(client, "По новому адресу")
    response = client.patch(
        f"/api/dormitories/{source}/residents/{resident_id}",
        params={"month": "2026-10-01"},
        json={"shift_count": 7},
    )
    assert response.status_code == 200, response.text
    source_room = column(client, source, "residents", "Комната", "text")
    target_room = column(client, target, "residents", "Комната", "text")
    inflow_room = column(client, target, "inflow", "Комната", "text")
    source_section = column(client, source, "residents", "Секция", "text")
    target_section = column(client, target, "residents", "Секция", "text")
    cell(client, source, resident_id, source_room, "205")
    cell(client, source, resident_id, source_section, "Север")

    plan = preview(client, source, resident_id, target)
    moved = client.post(
        f"/api/dormitories/{source}/residents/{resident_id}/transfer",
        json=payload(target, plan, True),
    )
    assert moved.status_code == 200, moved.text
    inflow_id = moved.json()["inflow_id"]
    row_url = f"/api/dormitories/{target}/inflow/{inflow_id}"
    pending = client.get(
        f"/api/dormitories/{target}/inflow", params={"from": "2026-10-01", "to": "2026-10-31"}
    )
    assert pending.status_code == 200, pending.text
    before = next(row for row in pending.json() if row["id"] == inflow_id)
    assert before["shift_count"] == 7
    assert before["custom_values"][str(inflow_room["id"])] == "205"
    # У нового поля Притока значения ещё не было, поэтому оно не стирает снимок.
    column(client, target, "inflow", "Секция", "text")
    cleared = client.patch(row_url, json={"shift_count": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["shift_count"] is None
    cleared = client.put(
        f"/api/dormitories/{target}/tables/inflow/rows/{inflow_id}/cells/{inflow_room['id']}",
        json={"value": None},
    )
    assert cleared.status_code == 200, cleared.text

    monkeypatch.setattr(inflow_api, "occupancy_today", lambda: date(2026, 10, 16))
    confirmed = client.post(f"{row_url}/settle/preview")
    assert confirmed.status_code == 200, confirmed.text
    result = client.post(
        f"{row_url}/settle",
        json={
            "preview_token": confirmed.json()["preview_token"],
            "settlement_date": "2026-10-16",
        },
    )
    assert result.status_code == 201, result.text
    resident = db_session.get(Resident, result.json()["row_id"])
    assert resident is not None
    assert resident.shift_count is None
    assert str(target_room["id"]) not in resident.custom_values
    assert resident.custom_values[str(target_section["id"])] == "Север"
