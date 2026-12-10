"""Отчёт по legacy-строкам и backfill по табельному номеру (#348)."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.personnel import Employee, EmployeeEvent
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry
from tests.conftest import add_colleague, login, sign_in
from tests.test_reports import create_dormitory

API = "/api/personnel"


def card(client: TestClient, number: str, name: str = "Иванов Иван") -> str:
    response = client.post(f"{API}/employees", json={"full_name": name, "personnel_number": number})
    assert response.status_code == 201, response.text
    return response.json()["employee_id"]


def duplicated_number(db: Session, organization_id: int, number: str) -> None:
    """Две карточки с одним номером: backfill такой номер не выбирает."""
    db.add_all(
        [
            Employee(
                organization_id=organization_id,
                full_name="Дубль Один",
                personnel_number=number,
            ),
            Employee(
                organization_id=organization_id,
                full_name="Дубль Два",
                personnel_number=number,
            ),
        ]
    )
    db.commit()


def legacy_rows(db: Session, dorm: int) -> dict[str, int]:
    """Строки без `employee_id` во всех видах таблиц персонала."""
    tab = CustomTab(dormitory_id=dorm, name="Своя таблица")
    db.add(tab)
    db.flush()
    resident = Resident(dormitory_id=dorm, personnel_number="A-1", full_name="Иванов Иван")
    inflow = PersonnelInflow(dormitory_id=dorm, personnel_number=" a-1 ", full_name="Иванов")
    unknown = PersonnelOutflow(dormitory_id=dorm, personnel_number="ZZZ", full_name="Петров")
    ambiguous = PersonnelOutflow(dormitory_id=dorm, personnel_number="B-2", full_name="Дубль")
    archive = ArchiveEntry(dormitory_id=dorm, custom_values={})
    custom = CustomTabEntry(dormitory_id=dorm, tab_id=tab.id, custom_values={})
    db.add_all([resident, inflow, unknown, ambiguous, archive, custom])
    db.commit()
    return {
        "resident": resident.id,
        "inflow": inflow.id,
        "unknown": unknown.id,
        "ambiguous": ambiguous.id,
        "archive": archive.id,
        "custom": custom.id,
    }


def test_report_counts_numbered_and_unnumbered_rows(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    dorm = create_dormitory(client)
    card(client, "A-1")
    duplicated_number(db_session, user.active_organization_id, "B-2")
    legacy_rows(db_session, dorm)

    response = client.get(f"{API}/legacy")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 6
    summary = body["summary"]
    assert summary["total"] == 6
    assert summary["with_number"] == 4
    assert summary["without_number"] == 2
    assert summary["ready"] == 2
    assert summary["unknown_number"] == 1
    assert summary["ambiguous_number"] == 1
    assert summary["missing_number"] == 2
    statuses = {(item["table_key"], item["status"]) for item in body["items"]}
    assert ("residents", "ready") in statuses
    assert ("inflow", "ready") in statuses
    assert ("outflow", "unknown_number") in statuses
    assert ("outflow", "ambiguous_number") in statuses
    assert ("archive", "missing_number") in statuses
    custom = next(item for item in body["items"] if item["table_key"].startswith("custom_"))
    assert custom["status"] == "missing_number"
    ambiguous = next(item for item in body["items"] if item["status"] == "ambiguous_number")
    assert len(ambiguous["candidates"]) == 2

    # Страницы отчёта не теряют строки и открываются повторно после «перезагрузки».
    first = client.get(f"{API}/legacy?page=1&per_page=2").json()
    second = client.get(f"{API}/legacy?page=2&per_page=2").json()
    assert first["pages"] == 3 and second["pages"] == 3
    assert len(first["items"]) == 2 and len(second["items"]) == 2


def test_backfill_links_only_unambiguous_and_keeps_history(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    dorm = create_dormitory(client)
    employee_id = card(client, "A-1")
    duplicated_number(db_session, user.active_organization_id, "B-2")
    ids = legacy_rows(db_session, dorm)
    cards_before = db_session.scalar(select(func.count()).select_from(Employee))
    events_before = db_session.scalar(select(func.count()).select_from(EmployeeEvent))

    dry = client.post(f"{API}/legacy/backfill", json={"dry_run": True})
    assert dry.status_code == 200, dry.text
    assert dry.json()["linked"] == 2
    db_session.expire_all()
    assert db_session.get(Resident, ids["resident"]).employee_id is None
    assert db_session.get(PersonnelInflow, ids["inflow"]).employee_id is None

    applied = client.post(f"{API}/legacy/backfill", json={"dry_run": False})
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert result["linked"] == 2 and result["dry_run"] is False
    db_session.expire_all()
    assert db_session.get(Resident, ids["resident"]).employee_id == employee_id
    assert db_session.get(PersonnelInflow, ids["inflow"]).employee_id == employee_id
    # Неоднозначный, неизвестный и пустой номер остаются в отчёте.
    assert db_session.get(PersonnelOutflow, ids["ambiguous"]).employee_id is None
    assert db_session.get(PersonnelOutflow, ids["unknown"]).employee_id is None
    assert db_session.get(ArchiveEntry, ids["archive"]).employee_id is None
    assert db_session.get(CustomTabEntry, ids["custom"]).employee_id is None
    assert db_session.scalar(select(func.count()).select_from(Employee)) == cards_before
    assert db_session.scalar(select(func.count()).select_from(EmployeeEvent)) == events_before

    remaining = client.get(f"{API}/legacy").json()
    assert remaining["total"] == 4
    assert remaining["summary"]["ready"] == 0


def test_backfill_requires_owner_and_scopes_by_organization(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    assert owner.active_organization_id is not None
    dorm = create_dormitory(client)
    card(client, "A-1")
    legacy_rows(db_session, dorm)

    colleague = add_colleague(db_session, owner.active_organization_id, role="admin")
    login(client, colleague.email)
    assert client.post(f"{API}/legacy/backfill", json={"dry_run": False}).status_code == 403

    # Чужая организация не видит ни строк, ни карточек и не может их связать.
    sign_in(client, db_session, email="foreign-legacy@example.com")
    assert client.get(f"{API}/legacy").json()["total"] == 0

    login(client, owner.email)
    body = client.get(f"{API}/legacy").json()
    assert body["total"] == 6
