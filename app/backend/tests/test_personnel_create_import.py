"""Создание карточки по табельному номеру и импорт персонала (#339)."""

from io import BytesIO
from uuid import UUID

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import personnel_import_queue
from app.models.personnel import Employee
from app.models.personnel_import_job import PersonnelImportJob, PersonnelImportProgress
from app.models.resident import Resident
from app.personnel_import import apply_personnel_import, build_template, read_rows
from tests.conftest import add_colleague, login, sign_in
from tests.test_personnel import legacy_merge
from tests.test_reports import create_dormitory

API = "/api/personnel"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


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
    sheet = load_workbook(BytesIO(content)).active
    # Номер и телефон — текстовый формат, иначе Excel съедает ведущие нули и `+`.
    assert sheet.cell(2, 2).number_format == "@"
    assert sheet.cell(2, 3).number_format == "@"
    assert sheet.cell(2, 1).number_format != "@"


def test_template_keeps_leading_zeros_when_filled(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    workbook = load_workbook(BytesIO(build_template()))
    sheet = workbook.active
    sheet.cell(2, 1, "Иванов")
    sheet.cell(2, 2, "007")
    sheet.cell(2, 3, "+7 900 000-00-00")
    buffer = BytesIO()
    workbook.save(buffer)
    rows = read_rows(buffer.getvalue())
    assert rows[0].personnel_number == "007"
    assert rows[0].phone == "+7 900 000-00-00"


def test_foreign_organization_card_with_local_row_is_hidden(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    dorm = create_dormitory(client)
    other = sign_in(client, db_session, email="foreign-339-row@example.com")
    assert other.active_organization_id is not None
    foreign = Employee(
        organization_id=other.active_organization_id,
        full_name="Чужой Сотрудник",
        personnel_number="B-1",
    )
    db_session.add(foreign)
    db_session.flush()
    # Строка-источник в общежитии чужой организации — повод для утечки.
    db_session.add(Resident(dormitory_id=dorm, employee_id=foreign.id, full_name="Чужой Сотрудник"))
    db_session.commit()

    login(client, owner.email)
    assert foreign.id not in {item["id"] for item in client.get(f"{API}/cards").json()["employees"]}
    full = client.get(API).json()
    assert foreign.id not in {item["id"] for item in full["employees"]}
    frame = client.get(f"{API}?employees=none").json()
    assert frame["counts"]["all"] == 0
    export = client.post(
        f"{API}/export",
        json={"name": "Проверка", "employee_ids": [foreign.id], "columns": []},
    )
    assert export.status_code == 404, export.text


def enqueue(client: TestClient, content: bytes, key: str) -> dict:
    response = client.post(
        f"{API}/import/jobs",
        files={"file": ("employees.xlsx", content, XLSX)},
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    return response.json()


def test_patch_changes_personnel_number(client: TestClient, db_session: Session) -> None:
    owner = sign_in(client, db_session)
    first = card(client, personnel_number="T-1", full_name="Первый")
    second = card(client, personnel_number="T-2", full_name="Второй")

    conflict = client.patch(
        f"{API}/employees/{second['employee_id']}", json={"personnel_number": " t-1 "}
    )
    assert conflict.status_code == 409, conflict.text
    detail = conflict.json()["detail"]
    assert detail["message"] == "Сотрудник с таким табельным номером уже есть"
    assert detail["employee"]["id"] == first["employee_id"]
    db_session.expire_all()
    assert db_session.get(Employee, second["employee_id"]).personnel_number == "T-2"

    changed = client.patch(
        f"{API}/employees/{second['employee_id']}",
        json={"personnel_number": " T-3 ", "full_name": "Второй Второй"},
    )
    assert changed.status_code == 200, changed.text
    db_session.expire_all()
    employee = db_session.get(Employee, second["employee_id"])
    assert employee.personnel_number == "T-3"
    assert employee.personnel_number_norm == "t-3"
    assert employee.full_name == "Второй Второй"
    history = client.get(f"{API}/employees/{second['employee_id']}").json()
    assert any(
        item["title"] == "Исправлен табельный номер"
        and item["snapshot"]["before"] == "T-2"
        and item["snapshot"]["after"] == "T-3"
        for item in history["events"]
    )

    # Смену делает любой, кто уже видит карточку: роли больше не проверяются.
    assert owner.active_organization_id is not None
    add_colleague(db_session, owner.active_organization_id, email="manager-368@example.com")
    login(client, "manager-368@example.com")
    by_colleague = client.patch(
        f"{API}/employees/{second['employee_id']}", json={"personnel_number": "T-4"}
    )
    assert by_colleague.status_code == 200, by_colleague.text
    db_session.expire_all()
    assert db_session.get(Employee, second["employee_id"]).personnel_number == "T-4"

    # Очистка номера у карточки, где он был, не сохраняется.
    cleared = client.patch(
        f"{API}/employees/{second['employee_id']}", json={"personnel_number": None}
    )
    assert cleared.status_code == 422, cleared.text
    assert cleared.json()["detail"] == "Укажите табельный номер"
    db_session.expire_all()
    assert db_session.get(Employee, second["employee_id"]).personnel_number == "T-4"

    # Уникальность — в пределах организации: чужой номер не конфликтует и чужую
    # карточку не затрагивает.
    sign_in(client, db_session, email="foreign-368@example.com")
    foreign = card(client, personnel_number="F-1", full_name="Чужой")
    login(client, owner.email)
    across_organizations = client.patch(
        f"{API}/employees/{second['employee_id']}", json={"personnel_number": "F-1"}
    )
    assert across_organizations.status_code == 200, across_organizations.text
    db_session.expire_all()
    assert db_session.get(Employee, foreign["employee_id"]).personnel_number == "F-1"
    assert db_session.get(Employee, second["employee_id"]).personnel_number == "F-1"

    # Карточка без номера: форма присылает `null`, сохранение не блокируется.
    nameless = card(client, personnel_number="T-9", full_name="Без номера")
    db_session.expire_all()
    stored = db_session.get(Employee, nameless["employee_id"])
    stored.personnel_number = None
    stored.personnel_number_norm = ""
    db_session.commit()
    null_number = client.patch(
        f"{API}/employees/{nameless['employee_id']}",
        json={"personnel_number": None, "phone": "+7 900 111-22-33"},
    )
    assert null_number.status_code == 200, null_number.text
    db_session.expire_all()
    stored = db_session.get(Employee, nameless["employee_id"])
    assert stored.personnel_number is None
    assert stored.phone == "+7 900 111-22-33"

    renamed = client.patch(
        f"{API}/employees/{second['employee_id']}", json={"full_name": "Второй Второй"}
    )
    assert renamed.status_code == 200, renamed.text
    db_session.expire_all()
    employee = db_session.get(Employee, second["employee_id"])
    assert employee.personnel_number == "F-1"
    assert first["employee_id"] != second["employee_id"]


def test_patch_accepts_number_shown_from_a_merged_member(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    member = card(client, personnel_number="007", full_name="Участник")
    root = card(client, personnel_number="R-1", full_name="Корень")
    db_session.expire_all()
    # Корень без своего номера: карточка показывает номер присоединённого участника.
    stored_root = db_session.get(Employee, root["employee_id"])
    stored_root.personnel_number = None
    stored_root.personnel_number_norm = ""
    db_session.commit()
    legacy_merge(db_session, member["employee_id"], root["employee_id"], owner.id)

    saved = client.patch(
        f"{API}/employees/{root['employee_id']}",
        json={"personnel_number": " 007 ", "phone": "+7 900 555-44-33"},
    )
    assert saved.status_code == 200, saved.text
    db_session.expire_all()
    stored_root = db_session.get(Employee, root["employee_id"])
    assert stored_root.phone == "+7 900 555-44-33"
    # Номер не переписывается в корень: значение остаётся у участника.
    assert stored_root.personnel_number is None
    assert db_session.get(Employee, member["employee_id"]).personnel_number == "007"

    # Настоящая смена пишется в корень; номер участника не считается конфликтом.
    renamed = client.patch(
        f"{API}/employees/{root['employee_id']}", json={"personnel_number": "008"}
    )
    assert renamed.status_code == 200, renamed.text
    db_session.expire_all()
    assert db_session.get(Employee, root["employee_id"]).personnel_number == "008"
    assert db_session.get(Employee, member["employee_id"]).personnel_number == "007"

    # Очистка номера у объединённой карточки, где свой номер был, — `422`,
    # даже если у присоединённого участника номера нет.
    bare_member = card(client, personnel_number="009", full_name="Участник без номера")
    numbered_root = card(client, personnel_number="R-2", full_name="Корень с номером")
    db_session.expire_all()
    stored_member = db_session.get(Employee, bare_member["employee_id"])
    stored_member.personnel_number = None
    stored_member.personnel_number_norm = ""
    db_session.commit()
    legacy_merge(db_session, bare_member["employee_id"], numbered_root["employee_id"], owner.id)

    cleared = client.patch(
        f"{API}/employees/{numbered_root['employee_id']}", json={"personnel_number": None}
    )
    assert cleared.status_code == 422, cleared.text
    assert cleared.json()["detail"] == "Укажите табельный номер"
    db_session.expire_all()
    assert db_session.get(Employee, numbered_root["employee_id"]).personnel_number == "R-2"


def test_personnel_number_endpoint_keeps_working_without_owner_role(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    assert owner.active_organization_id is not None
    first = card(client, personnel_number="T-1", full_name="Первый")
    second = card(client, personnel_number="T-2", full_name="Второй")

    add_colleague(
        db_session, owner.active_organization_id, email="manager-368@example.com", role="admin"
    )
    login(client, "manager-368@example.com")
    changed = client.post(
        f"{API}/employees/{second['employee_id']}/personnel-number",
        json={"personnel_number": "T-3"},
    )
    assert changed.status_code == 200, changed.text
    db_session.expire_all()
    assert db_session.get(Employee, second["employee_id"]).personnel_number == "T-3"

    login(client, owner.email)
    conflict = client.post(
        f"{API}/employees/{second['employee_id']}/personnel-number",
        json={"personnel_number": " t-1 "},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["employee"]["id"] == first["employee_id"]

    empty = client.post(
        f"{API}/employees/{second['employee_id']}/personnel-number",
        json={"personnel_number": "   "},
    )
    assert empty.status_code == 422, empty.text

    same = client.post(
        f"{API}/employees/{second['employee_id']}/personnel-number",
        json={"personnel_number": " 007 "},
    )
    assert same.status_code == 200, same.text
    db_session.expire_all()
    employee = db_session.get(Employee, second["employee_id"])
    assert employee.personnel_number == "007"
    assert employee.personnel_number_norm == "007"


def test_import_reports_too_long_row_and_keeps_the_rest(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    content = workbook(
        [
            ("Слишком длинный", "X" * 41, ""),
            ("Валидный", "L-1", ""),
        ]
    )
    outcome = apply_personnel_import(
        db_session, user.active_organization_id, content, actor_id=user.id
    )
    db_session.commit()
    assert outcome.errors == 1
    assert outcome.created == 1
    reason = next(item for item in outcome.report if item["kind"] == "error")["reason"]
    assert "длиннее" in reason
    assert db_session.scalar(select(Employee).where(Employee.personnel_number == "L-1"))


def test_import_worker_applies_job(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    queued = enqueue(
        client,
        workbook([("Работник", "W-1", "")]),
        "00000000-0000-0000-0000-000000000601",
    )
    db_session.commit()
    assert personnel_import_queue.run_next_personnel_import() is True
    db_session.expire_all()
    job = db_session.get(PersonnelImportJob, UUID(queued["id"]))
    assert job is not None and job.status == "completed"
    assert (job.total_rows, job.created, job.errors) == (1, 1, 0)
    assert db_session.scalar(select(Employee).where(Employee.personnel_number == "W-1"))

    status = client.get(f"{API}/import/jobs/{queued['id']}")
    assert status.status_code == 200, status.text
    assert status.json()["status"] == "completed"


def test_import_worker_cancels_without_creating_rows(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    queued = enqueue(
        client,
        workbook([("Отменённый", "C-1", "")]),
        "00000000-0000-0000-0000-000000000602",
    )
    db_session.expire_all()
    progress = db_session.get(PersonnelImportProgress, UUID(queued["id"]))
    assert progress is not None
    progress.cancel_requested = True
    db_session.commit()

    assert personnel_import_queue.run_next_personnel_import() is True
    db_session.expire_all()
    job = db_session.get(PersonnelImportJob, UUID(queued["id"]))
    assert job is not None and job.status == "cancelled"
    assert db_session.scalar(select(Employee).where(Employee.personnel_number == "C-1")) is None


def test_import_worker_cancels_midway_and_rolls_back(
    client: TestClient, db_session: Session, monkeypatch
) -> None:
    """Отмена посреди файла: savepoint откатывает уже созданные строки.

    Задание остаётся `cancelled`, карточек по обработанным и необработанным
    строкам не остаётся — частичного «полуимпорта» нет.
    """
    sign_in(client, db_session)
    queued = enqueue(
        client,
        workbook(
            [("Раз", "M-1", ""), ("Два", "M-2", ""), ("Три", "M-3", ""), ("Четыре", "M-4", "")]
        ),
        "00000000-0000-0000-0000-000000000604",
    )
    real = personnel_import_queue.apply_personnel_import

    def partial(
        db: Session,
        organization_id: int,
        content: bytes,
        actor_id: int | None = None,
        on_progress: object = None,
    ) -> object:
        del on_progress

        def progress(processed: int, _total: int) -> None:
            if processed == 2:
                raise personnel_import_queue.ImportCancelled

        return real(db, organization_id, content, actor_id, on_progress=progress)

    monkeypatch.setattr(personnel_import_queue, "apply_personnel_import", partial)
    db_session.commit()
    assert personnel_import_queue.run_next_personnel_import() is True

    db_session.expire_all()
    job = db_session.get(PersonnelImportJob, UUID(queued["id"]))
    assert job is not None and job.status == "cancelled"
    assert job.created == 0
    numbers = set(db_session.scalars(select(Employee.personnel_number)))
    assert not {"M-1", "M-2", "M-3", "M-4"} & numbers


def test_import_worker_marks_failed_without_hanging(
    client: TestClient, db_session: Session, monkeypatch
) -> None:
    sign_in(client, db_session)
    queued = enqueue(
        client,
        workbook([("Сломанный", "F-1", "")]),
        "00000000-0000-0000-0000-000000000603",
    )

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(personnel_import_queue, "apply_personnel_import", broken)
    db_session.commit()
    assert personnel_import_queue.run_next_personnel_import() is True
    db_session.expire_all()
    job = db_session.get(PersonnelImportJob, UUID(queued["id"]))
    assert job is not None and job.status == "failed"
    assert job.detail
    assert db_session.scalar(select(Employee).where(Employee.personnel_number == "F-1")) is None
