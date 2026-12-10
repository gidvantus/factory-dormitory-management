from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import hostel_occupancy, personnel
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelOccupancyChange
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import EmployeeEvent
from app.models.resident import Resident, ResidentHistory
from tests.test_inflow_entry import form, payload, settle, setup
from tests.test_reports import create_dormitory
from tests.test_resident_transfer import payload as transfer_payload
from tests.test_resident_transfer import preview as transfer_preview


def test_cancellation_rolls_back_both_occupancy_views_and_enables_deletion(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    dorm, hostel_id = setup(client, db_session)
    today = date(2026, 10, 23)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: today)
    monkeypatch.setattr(personnel, "today", lambda: today)
    hostel = db_session.get(Hostel, hostel_id)
    assert hostel is not None
    hostel.occupancy_since = date(2026, 10, 1)
    db_session.commit()
    base = f"/api/dormitories/{dorm}"
    columns = {col["builtin_key"]: col["id"] for col in form(client, dorm)["columns"]}
    rows = [
        {
            "key": "residents_total",
            "name": "Состав",
            "link": {"table_key": "resident_occupancy", "gender": "all"},
        },
        {
            "key": "residents_m",
            "name": "Проживает М",
            "link": {
                "table_key": "residents",
                "column_id": columns["gender"],
                "count_mode": "stay",
                "scope": "hostel",
                "value": "М",
                "stay_start": {"table_key": "residents", "column_id": columns["shift_start"]},
                "stay_end": {"table_key": "residents", "column_id": columns["shift_end"]},
            },
        },
    ]
    result = client.put(
        f"{base}/hostels/{hostel_id}/settings",
        json={"name": "Корпус 1", "month": "2026-10-01", "rows": rows, "version": 0},
    )
    assert result.status_code == 204, result.text
    values = {
        "full_name": "Иванов Иван",
        "gender": "М",
        "hostel_id": hostel_id,
        "shift_start": "2026-10-20",
    }
    result = client.post(f"{base}/inflow/entries", json=payload(client, form(client, dorm), values))
    assert result.status_code == 201, result.text
    inflow_id = result.json()["id"]
    row_url = f"{base}/inflow/{inflow_id}"
    assert client.patch(row_url, json={"settlement_date": "2026-10-20"}).status_code == 200
    resident_id = settle(client, dorm, inflow_id)["row_id"]

    def occupancy() -> dict[str, dict[str, int]]:
        result = client.get(f"{base}/hostels?from=2026-10-20&to=2026-10-23")
        assert result.status_code == 200, result.text
        return result.json()["months"][0]["hostels"][0]["values"]

    expected = {f"2026-10-{day}": 1 for day in range(20, 24)}
    assert occupancy() == {"residents_total": expected, "residents_m": expected}
    url = f"{row_url}/settlement/cancel"
    preview = client.post(url + "/preview")
    assert preview.status_code == 200, preview.text
    assert [item["table"] for item in preview.json()["deletes"]] == ["residents"]
    payment = client.post(f"{base}/residents/{resident_id}/payments/advance")
    assert payment.status_code == 201, payment.text
    assert (
        client.post(url, json={"preview_token": preview.json()["preview_token"]}).status_code == 409
    )
    preview = client.post(url + "/preview").json()
    assert {item["table"] for item in preview["deletes"]} == {"residents", "advance"}
    confirmation = client.post(url, json={"preview_token": preview["preview_token"]})
    assert confirmation.status_code == 200, confirmation.text
    assert confirmation.json()["processed_as"] is None
    assert confirmation.json()["processed_row_id"] is None
    assert confirmation.json()["processed_at"] is None
    assert confirmation.json()["full_name"] == "Иванов Иван"
    assert occupancy() == {
        key: dict.fromkeys(expected, 0) for key in ("residents_total", "residents_m")
    }
    assert db_session.get(Resident, resident_id) is None
    assert db_session.scalar(select(PaymentEntry)) is None
    assert client.post(url, json={"preview_token": preview["preview_token"]}).status_code == 409
    assert client.delete(row_url).status_code == 204
    assert db_session.get(PersonnelInflow, inflow_id) is None


def test_cancellation_follows_linked_transfer_and_payments_but_skips_manual_entries(
    client: TestClient, db_session: Session
) -> None:
    dorm, _ = setup(client, db_session)
    target = create_dormitory(client, "Второе общежитие")
    base = f"/api/dormitories/{dorm}"
    values = {"full_name": "Иванов Иван", "personnel_number": "0012"}
    entered = client.post(
        f"{base}/inflow/entries", json=payload(client, form(client, dorm), values)
    )
    assert entered.status_code == 201, entered.text
    inflow_id = entered.json()["id"]
    resident_id = settle(client, dorm, inflow_id)["row_id"]
    assert client.post(f"{base}/residents/{resident_id}/payments/advance").status_code == 201
    move = transfer_preview(client, dorm, resident_id, target)
    moved = client.post(
        f"{base}/residents/{resident_id}/transfer", json=transfer_payload(target, move, True)
    )
    assert moved.status_code == 200, moved.text
    target_path = f"/api/dormitories/{target}/residents/{resident_id}"
    assert client.post(target_path + "/payments/settlement").status_code == 201
    manual = PaymentEntry(dormitory_id=dorm, kind="advance", personnel_number="0012")
    db_session.add(manual)
    db_session.commit()
    manual_id = manual.id
    cancel = f"{base}/inflow/{inflow_id}/settlement/cancel"
    response = client.post(cancel + "/preview")
    assert response.status_code == 200, response.text
    assert [(item["table"], item["count"]) for item in response.json()["deletes"]] == [
        ("advance", 1),
        ("residents", 1),
        ("settlement", 1),
    ]
    cancelled = client.post(cancel, json={"preview_token": response.json()["preview_token"]})
    assert cancelled.status_code == 200, cancelled.text
    assert db_session.get(Resident, resident_id) is None
    assert list(db_session.scalars(select(PaymentEntry.id))) == [manual_id]
    assert client.delete(f"{base}/inflow/{inflow_id}").status_code == 204


def test_closed_settlement_requires_review_instead_of_guessing_its_links(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    dorm, _ = setup(client, db_session)
    base = f"/api/dormitories/{dorm}"
    entered = client.post(
        f"{base}/inflow/entries",
        json=payload(client, form(client, dorm), {"full_name": "Иванов Иван"}),
    )
    assert entered.status_code == 201, entered.text
    inflow_id = entered.json()["id"]
    resident_id = settle(client, dorm, inflow_id)["row_id"]
    assert client.delete(f"{base}/residents/{resident_id}").status_code == 204
    blocked = client.post(f"{base}/inflow/{inflow_id}/settlement/cancel/preview")
    assert blocked.status_code == 409
    assert "уже закрыто или удалено" in blocked.json()["detail"]
    assert [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.name == "app.dormitory_operation_conflict"
    ] == [
        (
            "WARNING",
            f"preview_conflict operation=settlement_cancellation dormitory_id={dorm} "
            f"table=inflow row_id={inflow_id} reason=closed_departure_mismatch",
        )
    ]


@pytest.mark.parametrize("legacy", [False, True])
def test_cancel_closed_settlement_leaves_later_stay_and_unrelated_outflow(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    legacy: bool,
) -> None:
    dorm, hostel_id = setup(client, db_session)
    base = f"/api/dormitories/{dorm}"
    today = date(2026, 10, 23)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: today)
    monkeypatch.setattr(personnel, "today", lambda: today)
    dormitory = db_session.get(Dormitory, dorm)
    hostel = db_session.get(Hostel, hostel_id)
    assert dormitory is not None and hostel is not None
    dormitory.resident_history_since = date(2026, 10, 1)
    hostel.occupancy_since = date(2026, 10, 1)
    db_session.commit()
    settings = client.put(
        f"{base}/hostels/{hostel_id}/settings",
        json={
            "name": "Корпус 1",
            "month": "2026-10-01",
            "version": 0,
            "rows": [
                {
                    "key": "residents_total",
                    "name": "Состав",
                    "link": {"table_key": "resident_occupancy", "gender": "all"},
                }
            ],
        },
    )
    assert settings.status_code == 204, settings.text
    values = {"full_name": "Иванов Иван", "gender": "М", "hostel_id": hostel_id}
    entry = client.post(f"{base}/inflow/entries", json=payload(client, form(client, dorm), values))
    assert entry.status_code == 201, entry.text
    inflow_id = entry.json()["id"]
    employee_id = entry.json()["employee_id"]
    if not legacy:
        dated = client.patch(f"{base}/inflow/{inflow_id}", json={"settlement_date": "2026-10-20"})
        assert dated.status_code == 200, dated.text
    resident_id = settle(client, dorm, inflow_id)["row_id"]
    move = f"{base}/residents/{resident_id}/outflow"
    move_preview = client.post(move + "/preview")
    assert move_preview.status_code == 200, move_preview.text
    moved = client.post(
        move,
        json={
            "preview_token": move_preview.json()["preview_token"],
            "confirm_loss": True,
            "reason": "Окончание вахты",
            "departure_date": "2026-10-23" if legacy else "2026-10-22",
        },
    )
    assert moved.status_code == 201, moved.text
    outflow_id = moved.json()["id"]
    manual = PersonnelOutflow(dormitory_id=dorm, employee_id=employee_id, notes="Ручная запись")
    db_session.add(manual)
    db_session.commit()
    manual_id = manual.id

    cancel = f"{base}/inflow/{inflow_id}/settlement/cancel"
    if legacy:
        # У старого переноса связь с дельтами была утрачена при закрытии проживания.
        db_session.execute(
            update(HostelOccupancyChange)
            .where(HostelOccupancyChange.resident_id == resident_id)
            .values(resident_id=None)
        )
        created = db_session.scalar(
            select(EmployeeEvent).where(
                EmployeeEvent.source_table == "outflow",
                EmployeeEvent.source_id == outflow_id,
                EmployeeEvent.kind == "outflow",
            )
        )
        departure = db_session.scalar(
            select(EmployeeEvent).where(
                EmployeeEvent.source_table == "residents",
                EmployeeEvent.source_id == resident_id,
                EmployeeEvent.kind == "outflow",
            )
        )
        assert created is not None and departure is not None
        created.snapshot = {
            key: value for key, value in created.snapshot.items() if key != "source_resident_id"
        }
        created.created_at = departure.created_at
        db_session.commit()
        deleted = client.delete(f"{base}/outflow/{outflow_id}")
        assert deleted.status_code == 204, deleted.text
    else:
        assert db_session.scalar(
            select(ResidentHistory.id).where(ResidentHistory.resident_id == resident_id)
        )

    second = client.post(
        f"{base}/inflow/entries", json=payload(client, form(client, dorm), values, employee_id)
    )
    assert second.status_code == 201, second.text
    second_inflow_id = second.json()["id"]
    second_resident_id = settle(client, dorm, second_inflow_id)["row_id"]
    assert second_resident_id != resident_id

    inflow = client.get(f"{base}/inflow?from=2026-10-01&to=2026-10-31&page=1")
    assert inflow.status_code == 200, inflow.text
    assert {row["id"]: row["moved_to_outflow"] for row in inflow.json()["rows"]} == {
        inflow_id: True,
        second_inflow_id: False,
    }

    confirmation = client.post(cancel + "/preview")
    assert confirmation.status_code == 200, confirmation.text
    impact = confirmation.json()["deletes"]
    assert [item["table"] for item in impact] == ([] if legacy else ["outflow"])
    if not legacy:
        edited = client.patch(f"{base}/outflow/{outflow_id}", json={"notes": "Обновлено"})
        assert edited.status_code == 200, edited.text
        stale = client.post(cancel, json={"preview_token": confirmation.json()["preview_token"]})
        assert stale.status_code == 409, stale.text
        confirmation = client.post(cancel + "/preview")
        assert confirmation.status_code == 200, confirmation.text
    result = client.post(cancel, json={"preview_token": confirmation.json()["preview_token"]})
    assert result.status_code == 200, result.text
    assert result.json()["processed_row_id"] is None
    assert client.delete(f"{base}/inflow/{inflow_id}").status_code == 204

    db_session.expire_all()
    second_inflow = db_session.get(PersonnelInflow, second_inflow_id)
    assert second_inflow is not None and second_inflow.processed_row_id == second_resident_id
    assert db_session.get(Resident, second_resident_id) is not None
    assert list(db_session.scalars(select(PersonnelOutflow.id))) == [manual_id]
    assert not db_session.scalar(
        select(ResidentHistory.id).where(ResidentHistory.resident_id == resident_id)
    )
    deltas = db_session.scalars(select(HostelOccupancyChange.resident_id).distinct()).all()
    assert set(deltas) == ({None, second_resident_id} if legacy else {second_resident_id})
    placement = client.get(f"{base}/hostels?from=2026-10-20&to=2026-10-23")
    assert placement.status_code == 200, placement.text
    totals = placement.json()["months"][0]["hostels"][0]["values"]["residents_total"]
    assert totals == {f"2026-10-{day}": int(day == 23) for day in range(20, 24)}
