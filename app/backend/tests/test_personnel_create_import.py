"""Создание карточки по табельному номеру и импорт персонала (#339)."""

from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.personnel import Employee
from app.personnel_import import apply_personnel_import, build_template, read_rows
from tests.conftest import login, sign_in
from tests.test_reports import create_dormitory

API = "/api/personnel"


def card(client: TestClient, **values: object) -> dict:
    payload = {"full_name": "Иванов Иван", "phone": "+7 900 000-00-00", **values}
    return client.post(f"{API}/employees", json=payload).json()


def workbook(rows: list[tuple[object, object, object]]) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.append(["ФИО", "Табельный номер", "Телефон"])
    for row in rows:
        sheet.append(list(row))
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def all_employees(client: TestClient, filter: str = "all") -> dict:
    response = client.get(f"{API}/employees?filter={filter}")
    assert response.status_code == 200, response.text
    return response.json()


def test_create_card_requires_number_and_rejects_duplicate(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)

    created = client.post(
        f"{API}/employees",
        json={"full_name": "Петров Пётр", "personnel_number": " 007 ", "phone": None},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["employee"]["personnel_number"] == "007"
    assert body["employee"]["full_name"] == "Петров Пётр"

    duplicate = client.post(
        f"{API}/employees", json={"full_name": "Другой", "personnel_number": "007"}
    )
    assert duplicate.status_code == 409, duplicate.text
    detail = duplicate.json()["detail"]
    assert detail["employee"]["id"] == body["employee_id"]
    assert detail["employee"]["personnel_number"] == "007"
    assert db_session.scalar(select(Employee).where(Employee.full_name == "Другой")) is None

    # Ведущий ноль значим: `7` — другой номер.
    other = client.post(f"{API}/employees", json={"personnel_number": "7"})
    assert other.status_code == 201, other.text

    empty = client.post(f"{API}/employees", json={"personnel_number": "   "})
    assert empty.status_code == 422

    assert user.active_organization_id is not None
    numbers = set(
        db_session.scalars(
            select(Employee.personnel_number).where(
                Employee.organization_id == user.active_organization_id
            )
        )
    )
    assert {"007", "7"} <= numbers


def test_new_card_is_visible_in_all_and_outside_dormitories(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    dorm = create_dormitory(client)
    assert dorm
    created = card(client, personnel_number="T-100")
    assert created["employee_id"]

    everyone = all_employees(client)
    assert everyone["total"] == 1
    assert everyone["items"][0]["id"] == created["employee_id"]
    assert everyone["items"][0]["current"] == []

    assert all_employees(client, "current")["total"] == 0
    assert all_employees(client, "ending")["total"] == 0

    workspace = client.get(f"{API}?employees=none")
    assert workspace.status_code == 200, workspace.text
    assert workspace.json()["counts"]["all"] == 1
    assert workspace.json()["counts"]["current"] == 0

    assert user.active_organization_id is not None


def test_card_of_another_organization_is_not_visible(
    client: TestClient, db_session: Session
) -> None:
    first = sign_in(client, db_session)
    card(client, personnel_number="A-1")
    assert first.active_organization_id is not None

    sign_in(client, db_session, email="foreign-339@example.com")
    assert all_employees(client)["total"] == 0

    login(client, first.email)
    assert all_employees(client)["total"] == 1


def test_import_partial_report(client: TestClient, db_session: Session) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    organization_id = user.active_organization_id

    db_session.add(
        Employee(
            organization_id=organization_id,
            full_name="Старый Сотрудник",
            personnel_number="T-10",
        )
    )
    for suffix in ("1", "2"):
        db_session.add(
            Employee(
                organization_id=organization_id,
                full_name=f"Конфликт {suffix}",
                personnel_number="DUP",
            )
        )
    db_session.commit()

    content = workbook(
        [
            ("Иванов", "007", "+7 900 000-00-01"),
            ("Петров", "007", "+7 900 000-00-02"),  # дубль в файле
            ("Сидоров", "", ""),  # пустой номер
            ("Кузнецов", "T-10", ""),  # номер уже есть в базе
            ("Неоднозначный", "dup", ""),  # конфликт: две карточки
            ("Новый", "8", ""),  # валидная строка
        ]
    )

    outcome = apply_personnel_import(db_session, organization_id, content, actor_id=user.id)
    db_session.commit()

    assert outcome.total_rows == 6
    assert outcome.created == 2
    assert outcome.skipped_existing == 1
    assert outcome.skipped_duplicate == 1
    assert outcome.errors == 1
    assert outcome.conflicts == 1
    reasons = {item["kind"]: item["reason"] for item in outcome.report}
    assert "Не заполнен табельный номер" in reasons["error"]
    assert reasons["duplicate"].startswith("Дубль в файле")
    assert reasons["conflict"].startswith("Конфликт")
    existing = next(item for item in outcome.report if item["kind"] == "existing")
    assert existing["employee_id"] is not None

    numbers = list(
        db_session.scalars(
            select(Employee.personnel_number).where(Employee.organization_id == organization_id)
        )
    )
    assert numbers.count("007") == 1
    assert "8" in numbers

    # Нормализация: пробелы не делают новый номер, ведущий ноль значим.
    assert read_rows(workbook([(" X ", " 007 ", " 1 ")]))[0].personnel_number == "007"
    again = apply_personnel_import(db_session, organization_id, workbook([("Ещё", "007", "")]))
    assert again.created == 0
    assert again.skipped_existing == 1


def test_import_template_and_endpoint(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    template = client.get(f"{API}/import/template")
    assert template.status_code == 200, template.text
    sheet = load_workbook(BytesIO(template.content)).active
    assert [cell.value for cell in next(sheet.iter_rows(max_row=1))] == [
        "ФИО",
        "Табельный номер",
        "Телефон",
    ]

    files = {
        "file": (
            "employees.xlsx",
            workbook([("Импорт", "I-1", "")]),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    }
    queued = client.post(
        f"{API}/import/jobs",
        files=files,
        headers={"Idempotency-Key": "00000000-0000-0000-0000-000000000339"},
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["status"] == "pending"
    job_id = queued.json()["id"]

    status = client.get(f"{API}/import/jobs/{job_id}")
    assert status.status_code == 200, status.text
    cancelled = client.post(f"{API}/import/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"


def test_template_builds_and_reads_back() -> None:
    content = build_template()
    assert read_rows(content) == []
