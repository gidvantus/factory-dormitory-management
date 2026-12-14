"""Границы проживания при переводе и обычном оттоке."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import hostel_occupancy, personnel, resident_history
from app.api import residents as residents_api
from app.hostel_resident_fields import set_occupancy_day
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.resident import Resident
from tests.conftest import sign_in
from tests.test_inflow_actions import column
from tests.test_inflow_entry import form, payload, settle
from tests.test_reports import create_dormitory

START = date(2026, 12, 10)
LAST_SOURCE_DAY = date(2026, 12, 15)
FIRST_TARGET_DAY = date(2026, 12, 16)
END = date(2026, 12, 17)
MODES = ("residents_total", "residents_m", "residents_f")
SHIFT_START_MODE = "r_6c3e21b0af479128d58e"


def build_hostel(
    client: TestClient, db: Session, dormitory_id: int, name: str, *, custom_start: bool = False
) -> tuple[int, int]:
    base = f"/api/dormitories/{dormitory_id}"

    def builtin(table: str, key: str) -> int:
        response = client.get(f"{base}/tables/{table}/columns")
        assert response.is_success, response.text
        return next(col["id"] for col in response.json() if col["builtin_key"] == key)

    start = (
        column(client, dormitory_id, "inflow", "Ожидаемая дата", "date")["id"]
        if custom_start
        else builtin("inflow", "settlement_date")
    )
    rule = {
        "table_key": "residents",
        "column_id": builtin("residents", "gender"),
        "value": "М",
        "scope": "hostel",
    }
    stay_rule = {
        **rule,
        "count_mode": "stay",
        "stay_start": {"table_key": "inflow", "column_id": start},
        "stay_end": {"table_key": "outflow", "column_id": builtin("outflow", "departure_date")},
    }
    rows = [
        {
            "key": "residents_total",
            "name": "По составу",
            "link": {"table_key": "resident_occupancy", "gender": "all"},
        },
        {"key": "residents_m", "name": "По полу", "link": {**rule, "count_mode": "snapshot"}},
        {
            "key": "residents_f",
            "name": "Между датами",
            "link": stay_rule,
        },
    ]
    if custom_start:
        rows.append(
            {
                "key": SHIFT_START_MODE,
                "name": "От начала вахты",
                "link": {
                    **stay_rule,
                    "stay_start": {
                        "table_key": "residents",
                        "column_id": builtin("residents", "shift_start"),
                    },
                },
            }
        )
    response = client.post(
        f"{base}/hostels", json={"name": name, "month": "2026-10-01", "rows": rows}
    )
    assert response.is_success, response.text
    hostel_id = response.json()["id"]
    hostel = db.get(Hostel, hostel_id)
    dormitory = db.get(Dormitory, dormitory_id)
    assert hostel is not None and dormitory is not None
    hostel.occupancy_since = hostel.resident_fields_since = dormitory.resident_history_since = START
    db.commit()
    return hostel_id, start


def source_resident(client: TestClient, dormitory_id: int, hostel_id: int) -> int:
    base = f"/api/dormitories/{dormitory_id}/inflow"
    entered = client.post(
        base + "/entries",
        json=payload(
            client,
            form(client, dormitory_id),
            {"full_name": "Иванов Иван", "gender": "М", "hostel_id": hostel_id},
        ),
    )
    assert entered.is_success, entered.text
    inflow_id = entered.json()["id"]
    response = client.patch(f"{base}/{inflow_id}", json={"settlement_date": START.isoformat()})
    assert response.is_success, response.text
    return settle(client, dormitory_id, inflow_id)["row_id"]


def place_counts(client: TestClient, dormitory: int) -> dict[str, dict[str, int]]:
    response = client.get(f"/api/dormitories/{dormitory}/hostels?from={START}&to={END}")
    assert response.is_success, response.text
    return response.json()["months"][0]["hostels"][0]["values"]


def roster(client: TestClient, dormitory: int, day: date) -> list[int]:
    response = client.get(f"/api/dormitories/{dormitory}/residents/history?day={day}")
    assert response.is_success, response.text
    return [row["id"] for row in response.json()["rows"]]


def assert_counts(
    values: dict[str, dict[str, int]],
    expected: dict[str, int],
    *,
    extra_modes: tuple[str, ...] = (),
) -> None:
    for mode in MODES + extra_modes:
        assert values[mode] == expected, mode


def test_transfer_keeps_source_on_departure_day_and_waits_for_actual_settlement(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = sign_in(client, db_session)
    today = LAST_SOURCE_DAY - timedelta(days=1)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: today)
    monkeypatch.setattr(resident_history, "occupancy_today", lambda: today)
    monkeypatch.setattr(residents_api, "occupancy_today", lambda: today)
    monkeypatch.setattr(personnel, "today", lambda: today)
    source = create_dormitory(client, "Исходное")
    target = create_dormitory(client, "Принимающее")
    old_hostel, _ = build_hostel(client, db_session, source, "Корпус 1")
    new_hostel, start_column = build_hostel(
        client, db_session, target, "Корпус 2", custom_start=True
    )
    old_id = source_resident(client, source, old_hostel)
    resident = db_session.get(Resident, old_id, populate_existing=True)
    assert resident is not None and resident.employee_id is not None
    employee_id = resident.employee_id
    outflow = PersonnelOutflow(
        dormitory_id=source, employee_id=employee_id, departure_date=LAST_SOURCE_DAY
    )
    db_session.add(outflow)
    db_session.flush()
    outflow_id = outflow.id
    pending = PersonnelInflow(
        dormitory_id=target,
        employee_id=employee_id,
        settlement_date=LAST_SOURCE_DAY,
        custom_values={str(start_column): LAST_SOURCE_DAY.isoformat()},
        resident_values={
            "transfer": {
                "source_dormitory_id": source,
                "source_outflow_id": outflow_id,
                "source_resident_id": old_id,
                "departure_date": LAST_SOURCE_DAY.isoformat(),
            }
        },
    )
    db_session.add(pending)
    db_session.flush()
    personnel.record_changed(
        db_session,
        resident,
        actor.id,
        kind="outflow",
        title=personnel.RESIDENT_OUTFLOW_TITLE,
        happened_on=LAST_SOURCE_DAY,
        snapshot_extra={"departure_inclusive": True, "transfer_inflow_id": pending.id},
    )
    personnel.record_changed(
        db_session, outflow, actor.id, snapshot_extra={"source_resident_id": old_id}
    )
    set_occupancy_day(resident, FIRST_TARGET_DAY, allow_future=True)
    db_session.delete(resident)
    db_session.commit()

    occupied = {(START + timedelta(days=index)).isoformat(): 1 for index in range(6)}
    through_today = {day: count for day, count in occupied.items() if day <= today.isoformat()}
    assert_counts(place_counts(client, source), through_today)
    assert_counts(place_counts(client, target), dict.fromkeys(through_today, 0))

    today = LAST_SOURCE_DAY
    assert_counts(place_counts(client, source), occupied)
    assert_counts(place_counts(client, target), dict.fromkeys(occupied, 0))
    assert roster(client, source, LAST_SOURCE_DAY) == [old_id]
    assert roster(client, target, LAST_SOURCE_DAY) == []

    today = END
    source_expected = {**occupied, FIRST_TARGET_DAY.isoformat(): 0, END.isoformat(): 0}
    assert_counts(place_counts(client, source), source_expected)
    assert_counts(place_counts(client, target), dict.fromkeys(source_expected, 0))
    assert roster(client, source, FIRST_TARGET_DAY) == []
    response = client.delete(f"/api/dormitories/{source}/outflow/{outflow_id}")
    assert response.is_success, response.text
    assert_counts(place_counts(client, source), source_expected)

    new_resident = Resident(
        dormitory_id=target,
        employee_id=employee_id,
        hostel_id=new_hostel,
        gender="М",
        shift_start=START,
    )
    set_occupancy_day(new_resident, FIRST_TARGET_DAY)
    db_session.add(new_resident)
    db_session.flush()
    new_id = new_resident.id
    pending.processed_as = "residents"
    pending.processed_row_id = new_id
    pending.settlement_date = FIRST_TARGET_DAY
    personnel.record_changed(
        db_session,
        new_resident,
        actor.id,
        happened_on=FIRST_TARGET_DAY,
        snapshot_extra={"transfer_settlement": True},
    )
    db_session.commit()
    assert_counts(
        place_counts(client, target),
        {**dict.fromkeys(occupied, 0), FIRST_TARGET_DAY.isoformat(): 1, END.isoformat(): 1},
        extra_modes=(SHIFT_START_MODE,),
    )
    assert roster(client, target, LAST_SOURCE_DAY) == []
    assert roster(client, target, FIRST_TARGET_DAY) == [new_id]


def test_ordinary_stay_still_uses_configured_start_before_its_first_event(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = sign_in(client, db_session)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: END)
    monkeypatch.setattr(resident_history, "occupancy_today", lambda: END)
    dormitory = create_dormitory(client)
    hostel, _ = build_hostel(client, db_session, dormitory, "Корпус", custom_start=True)
    response = client.post(
        "/api/personnel/employees", json={"full_name": "Сотрудник", "personnel_number": "T-42"}
    )
    assert response.is_success, response.text
    resident = Resident(
        dormitory_id=dormitory,
        employee_id=response.json()["employee_id"],
        hostel_id=hostel,
        gender="М",
        shift_start=START,
    )
    set_occupancy_day(resident, FIRST_TARGET_DAY)
    db_session.add(resident)
    personnel.record_changed(db_session, resident, actor.id, happened_on=FIRST_TARGET_DAY)
    db_session.commit()
    assert place_counts(client, dormitory)[SHIFT_START_MODE] == {
        (START + timedelta(days=index)).isoformat(): 1 for index in range(8)
    }


def test_standard_departure_keeps_its_exclusive_end(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    sign_in(client, db_session)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: END)
    monkeypatch.setattr(resident_history, "occupancy_today", lambda: END)
    monkeypatch.setattr(residents_api, "occupancy_today", lambda: END)
    monkeypatch.setattr(personnel, "today", lambda: END)
    dormitory = create_dormitory(client)
    hostel, _ = build_hostel(client, db_session, dormitory, "Корпус")
    resident = source_resident(client, dormitory, hostel)
    path = f"/api/dormitories/{dormitory}/residents/{resident}/outflow"
    preview = client.post(path + "/preview")
    assert preview.is_success, preview.text
    response = client.post(
        path,
        json={
            "preview_token": preview.json()["preview_token"],
            "confirm_loss": True,
            "reason": "Окончание вахты",
            "departure_date": LAST_SOURCE_DAY.isoformat(),
        },
    )
    assert response.is_success, response.text
    assert_counts(
        place_counts(client, dormitory),
        {(START + timedelta(days=index)).isoformat(): int(index < 5) for index in range(8)},
    )
    assert roster(client, dormitory, LAST_SOURCE_DAY) == []
