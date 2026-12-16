from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import hostel_occupancy, personnel, resident_history
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelOccupancyChange
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import Employee, EmployeeEvent
from app.models.resident import Resident, ResidentHistory
from tests.test_inflow_entry import form, payload, settle, setup
from tests.test_report_sources import report, report_row
from tests.test_reports import create_dormitory
from tests.test_resident_transfer import payload as transfer_payload
from tests.test_resident_transfer import preview as transfer_preview


def open_stay(
    client: TestClient,
    dormitory: int,
    hostel: int,
    *,
    employee_id: str | None = None,
    settlement_date: str = "2026-10-20",
) -> tuple[int, int, str]:
    base = f"/api/dormitories/{dormitory}"
    entered = client.post(
        f"{base}/inflow/entries",
        json=payload(
            client,
            form(client, dormitory),
            {"full_name": "Иванов Иван", "gender": "М", "hostel_id": hostel},
            employee=employee_id,
        ),
    )
    assert entered.status_code == 201, entered.text
    entry = entered.json()
    dated = client.patch(f"{base}/inflow/{entry['id']}", json={"settlement_date": settlement_date})
    assert dated.status_code == 200, dated.text
    return entry["id"], settle(client, dormitory, entry["id"])["row_id"], entry["employee_id"]


def option(client: TestClient, url: str, mode: str) -> dict:
    response = client.get(url + "/preview")
    assert response.status_code == 200, response.text
    result = next(item for item in response.json()["options"] if item["mode"] == mode)
    assert result["preview_token"], result
    return result


def confirm(client: TestClient, url: str, preview: dict) -> int:
    result = client.post(url, json={k: preview[k] for k in ("mode", "preview_token")})
    assert result.status_code in (204, 409), result.text
    return result.status_code


def test_preview_is_required_and_invalid_after_inflow_edit(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    dormitory, _ = setup(client, db_session)
    base = f"/api/dormitories/{dormitory}"
    entered = client.post(
        f"{base}/inflow/entries",
        json=payload(client, form(client, dormitory), {"full_name": "Ошибочная строка"}),
    )
    assert entered.status_code == 201, entered.text
    row_id = entered.json()["id"]
    employee_id = entered.json()["employee_id"]
    url = f"{base}/tables/inflow/rows/{row_id}/deletion"
    columns_url = f"{base}/tables/inflow/columns"
    columns = client.get(columns_url)
    assert columns.status_code == 200, columns.text
    delete_column = next(
        column for column in columns.json() if column["builtin_key"] == "action_delete"
    )
    action_url = f"{columns_url}/{delete_column['id']}"
    archived = client.delete(action_url)
    assert archived.status_code == 204, archived.text
    blocked = client.get(url + "/preview")
    assert blocked.status_code == 409, blocked.text
    assert blocked.json() == {"detail": "Включите «Удалить строку» в настройках таблицы"}
    assert [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.name == "app.dormitory_operation_conflict"
    ] == [
        (
            "WARNING",
            f"preview_conflict operation=row_deletion dormitory_id={dormitory} "
            f"table=inflow row_id={row_id} reason=deletion_action_disabled",
        )
    ]
    restored = client.post(action_url + "/restore")
    assert restored.status_code == 200, restored.text
    first = option(client, url, "delete")
    assert [(item["table"], item["operation"]) for item in first["effects"]] == [
        ("inflow", "delete")
    ]
    assert client.patch(f"{base}/inflow/{row_id}", json={"full_name": None}).status_code == 200
    assert confirm(client, url, first) == 409
    assert confirm(client, url, option(client, url, "delete")) == 204
    assert db_session.get(PersonnelInflow, row_id) is None
    assert db_session.get(Employee, employee_id) is not None


def test_deleting_active_stay_removes_exact_sources_and_payments(
    client: TestClient, db_session: Session
) -> None:
    dormitory, hostel = setup(client, db_session)
    base = f"/api/dormitories/{dormitory}"
    inflow, resident, _ = open_stay(client, dormitory, hostel)
    url = f"{base}/tables/residents/rows/{resident}/deletion"
    first = option(client, url, "delete")
    assert client.post(f"{base}/residents/{resident}/payments/advance").status_code == 201
    assert confirm(client, url, first) == 409
    manual = PaymentEntry(dormitory_id=dormitory, kind="advance", full_name="Иванов Иван")
    visit = ArrivalVisit(
        person_id="test-person",
        lineage_id="test-lineage",
        status="settled",
        resident_id=resident,
        arrived_on=date(2026, 10, 20),
    )
    arrival = ArrivalPlan(dormitory_id=dormitory, date=date(2026, 10, 20), count=1, visits=[visit])
    db_session.add_all([manual, arrival])
    db_session.commit()
    manual_id = manual.id
    preview = option(client, url, "delete")
    assert {item["table"] for item in preview["effects"] if item["operation"] == "delete"} == {
        "inflow",
        "residents",
        "advance",
        "resident_history",
    }
    assert any(
        item["table"] == "arrival_plan" and item["operation"] == "update"
        for item in preview["effects"]
    )
    assert confirm(client, url, preview) == 204
    db_session.expire_all()
    assert db_session.get(Resident, resident) is None
    assert db_session.get(PersonnelInflow, inflow) is None
    assert list(db_session.scalars(select(PaymentEntry.id))) == [manual_id]
    assert visit.status == "arrived" and visit.resident_id is None and arrival.revision == 1


@pytest.mark.parametrize("evidence", ["complete", "missing_event", "unlinked_occupancy"])
def test_deleting_inflow_after_manual_resident_removal_respects_linked_records(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    evidence: str,
) -> None:
    dormitory, hostel_id = setup(client, db_session)
    base = f"/api/dormitories/{dormitory}"
    today = date(2026, 10, 22)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: today)
    monkeypatch.setattr(personnel, "today", lambda: today)
    monkeypatch.setattr(resident_history, "occupancy_today", lambda: today)
    dorm = db_session.get(Dormitory, dormitory)
    hostel = db_session.get(Hostel, hostel_id)
    assert dorm and hostel
    dorm.resident_history_since = hostel.occupancy_since = date(2026, 10, 1)
    db_session.commit()
    configured = client.put(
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
    assert configured.status_code == 204, configured.text
    inflow, resident, employee_id = open_stay(client, dormitory, hostel_id)
    removed = client.delete(f"{base}/residents/{resident}")
    assert removed.status_code == 204, removed.text
    terminal = db_session.scalar(
        select(EmployeeEvent).where(
            EmployeeEvent.dormitory_id == dormitory,
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.source_id == resident,
            EmployeeEvent.kind == "deleted",
        )
    )
    assert terminal is not None
    if evidence == "missing_event":
        db_session.delete(terminal)
    if evidence == "unlinked_occupancy":
        db_session.execute(
            update(HostelOccupancyChange)
            .where(HostelOccupancyChange.resident_id == resident)
            .values(resident_id=None)
        )
    manual = PersonnelOutflow(
        dormitory_id=dormitory, employee_id=employee_id, notes="Ручная запись"
    )
    db_session.add(manual)
    db_session.commit()
    manual_id = manual.id

    today = date(2026, 10, 23)
    later_inflow, later_resident, later_employee = open_stay(
        client, dormitory, hostel_id, employee_id=employee_id, settlement_date=today.isoformat()
    )
    assert later_employee == employee_id and later_resident != resident

    def counts() -> dict[str, int]:
        result = client.get(f"{base}/hostels?from=2026-10-20&to=2026-10-23")
        assert result.status_code == 200, result.text
        return result.json()["months"][0]["hostels"][0]["values"]["residents_total"]

    def composition() -> list[int]:
        result = client.get(f"{base}/residents/history?day=2026-10-21")
        assert result.status_code == 200, result.text
        return [row["id"] for row in result.json()["rows"]]

    assert list(counts().values()) == [1, 1, 0, 1]
    assert composition() == [resident]
    url = f"{base}/tables/inflow/rows/{inflow}/deletion"
    response = client.get(url + "/preview")
    assert response.status_code == 200, response.text
    options = {item["mode"]: item for item in response.json()["options"]}
    full_delete = evidence == "complete"
    if full_delete:
        assert set(options) == {"delete"}
        selected = options["delete"]
        assert {(item["table"], item["operation"]) for item in selected["effects"]} == {
            ("inflow", "delete"),
            ("resident_history", "delete"),
            ("places", "update"),
        }
    else:
        assert set(options) == {"delete", "delete_inflow_only"}
        assert options["delete"]["blocked_reason"] and not options["delete"]["preview_token"]
        if evidence == "unlinked_occupancy":
            assert "историю размещения" in options["delete"]["blocked_reason"]
        selected = options["delete_inflow_only"]
        assert selected["warnings"]
        assert [(item["table"], item["operation"]) for item in selected["effects"]] == [
            ("inflow", "delete")
        ]
        assert confirm(client, url, {**selected, "mode": "delete"}) == 409
    assert selected["preview_token"] and not selected["blocked_reason"]
    assert confirm(client, url, selected) == 204
    db_session.expire_all()
    assert db_session.get(PersonnelInflow, inflow) is None
    assert db_session.get(PersonnelInflow, later_inflow) is not None
    assert db_session.get(Resident, later_resident) is not None
    assert db_session.get(PersonnelOutflow, manual_id) is not None
    assert db_session.get(Employee, employee_id) is not None
    linked_changes = select(HostelOccupancyChange.id).where(
        HostelOccupancyChange.resident_id == resident
    )
    assert bool(list(db_session.scalars(linked_changes))) is (evidence == "missing_event")
    assert composition() == ([] if full_delete else [resident])
    assert list(counts().values()) == ([0, 0, 0, 1] if full_delete else [1, 1, 0, 1])


def test_deleting_source_inflow_cannot_remove_a_linked_transfer(
    client: TestClient, db_session: Session
) -> None:
    dormitory, hostel = setup(client, db_session)
    inflow, resident, _ = open_stay(client, dormitory, hostel)
    target = create_dormitory(client, "Другое общежитие")
    plan = transfer_preview(client, dormitory, resident, target)
    url = f"/api/dormitories/{dormitory}/residents/{resident}/transfer"
    request = transfer_payload(target, plan, confirm=True)
    before_arrival = client.post(url, json={**request, "departure_date": "2026-10-19"})
    assert before_arrival.status_code == 422, before_arrival.text
    moved = client.post(url, json={**request, "departure_date": "2026-10-21"})
    assert moved.status_code == 200, moved.text
    target_inflow = moved.json()["inflow_id"]
    preview = client.get(
        f"/api/dormitories/{dormitory}/tables/inflow/rows/{inflow}/deletion/preview"
    )
    assert preview.status_code == 409, preview.text
    assert db_session.get(PersonnelInflow, inflow) is not None
    assert db_session.get(PersonnelInflow, target_inflow) is not None


@pytest.mark.parametrize("mode", ["cancel_departure", "delete_stay"])
def test_outflow_deletion_recalculates_occupancy_and_resident_history(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    dormitory, hostel_id = setup(client, db_session)
    base = f"/api/dormitories/{dormitory}"
    today = date(2026, 10, 23)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: today)
    monkeypatch.setattr(personnel, "today", lambda: today)
    dorm = db_session.get(Dormitory, dormitory)
    hostel = db_session.get(Hostel, hostel_id)
    assert dorm and hostel
    dorm.resident_history_since = hostel.occupancy_since = date(2026, 10, 1)
    db_session.commit()
    configured = client.put(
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
    assert configured.status_code == 204, configured.text
    inflow, resident, employee_id = open_stay(client, dormitory, hostel_id)
    move = f"{base}/residents/{resident}/outflow"
    preview = client.post(move + "/preview")
    assert preview.status_code == 200, preview.text
    moved = client.post(
        move,
        json={
            "preview_token": preview.json()["preview_token"],
            "confirm_loss": True,
            "reason": "Окончание вахты",
            "departure_date": "2026-10-22",
        },
    )
    assert moved.status_code == 201, moved.text
    outflow = moved.json()["id"]
    inflow_url = f"{base}/inflow?from=2026-10-20&to=2026-10-23"
    inflow_rows = client.get(inflow_url + "&page=1")
    assert inflow_rows.status_code == 200, inflow_rows.text
    [source] = inflow_rows.json()["rows"]
    assert (source["id"], source["processed_as"], source["processed_row_id"]) == (
        inflow,
        "residents",
        resident,
    )
    assert source["moved_to_outflow"] is True
    departure = next(
        column["id"]
        for column in client.get(f"{base}/tables/outflow/columns").json()
        if column["builtin_key"] == "departure_date"
    )
    report_row(
        client,
        dormitory,
        "Выезды по дате",
        {
            "table_key": "outflow",
            "column_id": departure,
            "operator": "not_empty",
            "date_column_id": departure,
        },
    )
    manual = PersonnelOutflow(
        dormitory_id=dormitory, employee_id=employee_id, notes="Ручная запись"
    )
    db_session.add(manual)
    db_session.commit()
    manual_id = manual.id
    url = f"{base}/tables/outflow/rows/{outflow}/deletion"
    shown = client.get(url + "/preview")
    assert shown.status_code == 200, shown.text
    assert {item["mode"] for item in shown.json()["options"]} == {"cancel_departure", "delete_stay"}
    assert all(
        any(item["table"] == "report" for item in result["effects"])
        for result in shown.json()["options"]
    )

    def counts() -> dict[str, int]:
        result = client.get(f"{base}/hostels?from=2026-10-20&to=2026-10-23")
        assert result.status_code == 200, result.text
        return result.json()["months"][0]["hostels"][0]["values"]["residents_total"]

    assert list(counts().values()) == [1, 1, 0, 0]
    assert report(client, dormitory, "2026-10-22", "2026-10-22")["Выезды по дате"]["values"] == {
        "2026-10-22": "1"
    }
    assert confirm(client, url, option(client, url, mode)) == 204
    db_session.expire_all()
    assert db_session.get(PersonnelOutflow, outflow) is None
    assert db_session.get(PersonnelOutflow, manual_id) is not None
    remains = mode == "cancel_departure"
    assert (db_session.get(Resident, resident) is not None) is remains
    assert (db_session.get(PersonnelInflow, inflow) is not None) is remains
    refreshed = client.get(inflow_url)
    assert refreshed.status_code == 200, refreshed.text
    assert [(row["id"], row["moved_to_outflow"]) for row in refreshed.json()] == (
        [(inflow, False)] if remains else []
    )
    assert (
        db_session.scalar(select(ResidentHistory).where(ResidentHistory.resident_id == resident))
        is None
    )
    assert list(counts().values()) == [int(remains)] * 4
    assert report(client, dormitory, "2026-10-22", "2026-10-22")["Выезды по дате"]["values"] == {
        "2026-10-22": "0"
    }
