from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import hostel_occupancy, personnel
from app.models.hostel import Hostel
from app.models.inflow import PersonnelInflow
from app.models.payment import PaymentEntry
from app.models.resident import Resident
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
    client: TestClient, db_session: Session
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
