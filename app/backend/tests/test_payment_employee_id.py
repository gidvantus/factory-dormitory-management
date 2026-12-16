"""Карточка в выплатах: сверка по employee_id и смена номера владельцем (#348)."""

from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import Employee
from app.models.resident import Resident
from tests.conftest import sign_in
from tests.test_reports import create_dormitory


def resident_with_card(
    client: TestClient, db: Session, number: str = "123"
) -> tuple[int, int, str]:
    dorm = create_dormitory(client)
    employee = client.post(
        "/api/personnel/employees",
        json={"full_name": "Иванов Иван", "personnel_number": number},
    )
    assert employee.status_code == 201, employee.text
    employee_id = employee.json()["employee_id"]
    row = client.post(
        "/api/personnel/rows",
        json={
            "dormitory_id": dorm,
            "table_key": "residents",
            "employee_id": employee_id,
            "values": {},
        },
    )
    assert row.status_code == 201, row.text
    resident_id = row.json()["row_id"]
    resident = db.get(Resident, resident_id)
    assert resident and resident.employee_id == employee_id
    return dorm, resident_id, employee_id


def test_manual_payment_follows_card_after_owner_changes_number(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, resident_id, employee_id = resident_with_card(client, db_session)

    manual_id = client.post(f"/api/dormitories/{dorm}/payments/advance").json()["id"]
    saved = client.patch(
        f"/api/dormitories/{dorm}/payments/advance/{manual_id}",
        json={"personnel_number": "123", "advance_amount": "500"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["employee_id"] == employee_id

    changed = client.post(
        f"/api/personnel/employees/{employee_id}/personnel-number",
        json={"personnel_number": "456"},
    )
    assert changed.status_code == 200, changed.text

    # Номер карточки изменился, но выплата находится по `employee_id`, а не по номеру.
    repeated = client.post(f"/api/dormitories/{dorm}/residents/{resident_id}/payments/advance")
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["created"] is False
    assert repeated.json()["payment"]["id"] == manual_id

    detail = client.get(f"/api/personnel/employees/{employee_id}").json()
    assert any(
        item["title"] == "Исправлен табельный номер"
        and item["snapshot"]["before"] == "123"
        and item["snapshot"]["after"] == "456"
        for item in detail["events"]
    )

    # Неизвестный номер не отвязывает уже найденную карточку.
    unknown = client.patch(
        f"/api/dormitories/{dorm}/payments/advance/{manual_id}",
        json={"personnel_number": "ZZZ"},
    )
    assert unknown.status_code == 200, unknown.text
    assert unknown.json()["employee_id"] == employee_id
    # Явная очистка номера снимает и связь с карточкой.
    cleared = client.patch(
        f"/api/dormitories/{dorm}/payments/advance/{manual_id}",
        json={"personnel_number": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["employee_id"] is None


def test_eviction_uses_card_and_deletes_manual_payment_after_number_change(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, _resident_id, employee_id = resident_with_card(client, db_session)
    manual = PaymentEntry(
        dormitory_id=dorm,
        kind="advance",
        employee_id=employee_id,
        personnel_number="123",
        advance_amount=Decimal("500"),
    )
    outflow = PersonnelOutflow(
        dormitory_id=dorm,
        employee_id=employee_id,
        full_name="Иванов Иван",
        personnel_number="123",
    )
    db_session.add_all([manual, outflow])
    db_session.commit()
    assert (
        client.post(
            f"/api/personnel/employees/{employee_id}/personnel-number",
            json={"personnel_number": "456"},
        ).status_code
        == 200
    )

    preview = client.post(f"/api/dormitories/{dorm}/outflow/{outflow.id}/evict/preview")
    assert preview.status_code == 200, preview.text
    result = client.post(
        f"/api/dormitories/{dorm}/outflow/{outflow.id}/evict",
        json={"preview_token": preview.json()["preview_token"]},
    )
    assert result.status_code == 200, result.text
    db_session.expire_all()
    assert db_session.get(PaymentEntry, manual.id) is None


def test_eviction_keeps_manual_payment_when_number_duplicated_among_residents(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, resident_id, employee_id = resident_with_card(client, db_session)
    same_number = Resident(dormitory_id=dorm, full_name="Другой человек", personnel_number="123")
    manual = PaymentEntry(dormitory_id=dorm, kind="advance", personnel_number="123")
    outflow = PersonnelOutflow(dormitory_id=dorm, employee_id=employee_id)
    db_session.add_all([same_number, manual, outflow])
    db_session.commit()
    assert db_session.get(Resident, resident_id)

    preview = client.post(f"/api/dormitories/{dorm}/outflow/{outflow.id}/evict/preview")
    assert preview.status_code == 200, preview.text
    result = client.post(
        f"/api/dormitories/{dorm}/outflow/{outflow.id}/evict",
        json={"preview_token": preview.json()["preview_token"]},
    )
    assert result.status_code == 200, result.text
    db_session.expire_all()
    # Номер дублируется среди проживающих — ручная выплата не принадлежит
    # выселяемому и остаётся на месте.
    assert db_session.get(PaymentEntry, manual.id) is not None


def test_eviction_matches_legacy_number_ignoring_inner_spaces(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, _resident_id, employee_id = resident_with_card(client, db_session, number="A 1")
    manual = PaymentEntry(
        dormitory_id=dorm,
        kind="advance",
        personnel_number=" a   1 ",
        advance_amount=Decimal("500"),
    )
    outflow = PersonnelOutflow(dormitory_id=dorm, employee_id=employee_id)
    db_session.add_all([manual, outflow])
    db_session.commit()

    preview = client.post(f"/api/dormitories/{dorm}/outflow/{outflow.id}/evict/preview")
    assert preview.status_code == 200, preview.text
    result = client.post(
        f"/api/dormitories/{dorm}/outflow/{outflow.id}/evict",
        json={"preview_token": preview.json()["preview_token"]},
    )
    assert result.status_code == 200, result.text
    db_session.expire_all()
    # Единственный проживающий с этим номером — выселяемый, поэтому старая
    # ручная строка с тем же номером в другом регистре/с пробелами удаляется.
    assert db_session.get(PaymentEntry, manual.id) is None


def test_ambiguous_number_leaves_manual_payment_without_card(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    dorm = create_dormitory(client)
    for name in ("Первый", "Второй"):
        db_session.add(
            Employee(
                organization_id=user.active_organization_id,
                full_name=name,
                personnel_number="777",
            )
        )
    db_session.commit()
    manual_id = client.post(f"/api/dormitories/{dorm}/payments/advance").json()["id"]
    saved = client.patch(
        f"/api/dormitories/{dorm}/payments/advance/{manual_id}",
        json={"personnel_number": "777"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["employee_id"] is None


def add_same_number_resident(db: Session, dorm: int, number: str = "123") -> Resident:
    """Проживающий без карточки с тем же номером — один дубль, не два."""
    row = Resident(dormitory_id=dorm, full_name="Другой человек", personnel_number=number)
    db.add(row)
    db.commit()
    return row


def test_register_payment_ignores_foreign_manual_payment_with_one_duplicate(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, resident_id, _employee_id = resident_with_card(client, db_session)
    add_same_number_resident(db_session, dorm)
    manual = PaymentEntry(dormitory_id=dorm, kind="advance", personnel_number="123")
    db_session.add(manual)
    db_session.commit()

    response = client.post(f"/api/dormitories/{dorm}/residents/{resident_id}/payments/advance")
    assert response.status_code == 201, response.text
    body = response.json()
    # Один дубль номера уже делает номер неоднозначным: чужая ручная выплата
    # не считается выплатой этого проживающего.
    assert body["created"] is True
    assert body["payment"]["id"] != manual.id
    db_session.expire_all()
    assert db_session.get(PaymentEntry, manual.id) is not None


def test_prepare_outflow_keeps_foreign_manual_payment_with_one_duplicate(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, resident_id, _employee_id = resident_with_card(client, db_session)
    add_same_number_resident(db_session, dorm)
    manual = PaymentEntry(dormitory_id=dorm, kind="advance", personnel_number="123")
    db_session.add(manual)
    db_session.commit()

    preview = client.post(f"/api/dormitories/{dorm}/residents/{resident_id}/outflow/preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["payments_to_delete"]["advance"] == 0
    moved = client.post(
        f"/api/dormitories/{dorm}/residents/{resident_id}/outflow",
        json={"preview_token": preview.json()["preview_token"], "confirm_loss": True},
    )
    assert moved.status_code == 201, moved.text
    db_session.expire_all()
    assert db_session.get(PaymentEntry, manual.id) is not None


def test_register_payment_matches_legacy_number_ignoring_inner_spaces(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, resident_id, _employee_id = resident_with_card(client, db_session, number="A 1")
    manual = PaymentEntry(
        dormitory_id=dorm,
        kind="advance",
        personnel_number="  a   1 ",
        advance_amount=Decimal("500"),
    )
    db_session.add(manual)
    db_session.commit()

    response = client.post(f"/api/dormitories/{dorm}/residents/{resident_id}/payments/advance")
    assert response.status_code == 200, response.text
    body = response.json()
    # Регистр и внутренние пробелы не разделяют один табельный номер: старая
    # ручная строка считается выплатой этого проживания, новой не создаётся.
    assert body["created"] is False
    assert body["payment"]["id"] == manual.id


def test_patch_payment_does_not_link_when_number_duplicated_among_residents(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, _resident_id, _employee_id = resident_with_card(client, db_session)
    add_same_number_resident(db_session, dorm)
    manual_id = client.post(f"/api/dormitories/{dorm}/payments/advance").json()["id"]

    saved = client.patch(
        f"/api/dormitories/{dorm}/payments/advance/{manual_id}",
        json={"personnel_number": "123"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["employee_id"] is None


def _migration():
    path = Path(__file__).resolve().parents[1] / "alembic/versions/0095_payment_employee_id.py"
    spec = spec_from_file_location("payment_employee_id_migration", path)
    assert spec and spec.loader
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_migration_backfills_source_and_unique_manual_payments() -> None:
    migration = _migration()
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "CREATE TABLE employees (id VARCHAR PRIMARY KEY, organization_id INTEGER, "
                "personnel_number_norm VARCHAR, merged_into_id VARCHAR)"
            )
        )
        connection.execute(
            sa.text("CREATE TABLE dormitories (id INTEGER PRIMARY KEY, organization_id INTEGER)")
        )
        connection.execute(
            sa.text(
                "CREATE TABLE residents (id INTEGER PRIMARY KEY, dormitory_id INTEGER, "
                "employee_id VARCHAR, personnel_number VARCHAR)"
            )
        )
        connection.execute(
            sa.text(
                "CREATE TABLE payment_entries (id INTEGER PRIMARY KEY, dormitory_id INTEGER, "
                "source_resident_id INTEGER, personnel_number VARCHAR, employee_id VARCHAR)"
            )
        )
        connection.execute(sa.text("INSERT INTO dormitories VALUES (1, 10)"))
        connection.execute(sa.text("INSERT INTO employees VALUES ('src', 10, '123', NULL)"))
        connection.execute(sa.text("INSERT INTO employees VALUES ('one', 10, '555', NULL)"))
        connection.execute(sa.text("INSERT INTO employees VALUES ('two', 10, '999', NULL)"))
        connection.execute(sa.text("INSERT INTO employees VALUES ('three', 10, '999', NULL)"))
        # Два проживающих с номером «123»: номер не определяет человека, поэтому
        # ручная выплата по нему не привязывается (ревью #348).
        connection.execute(
            sa.text("INSERT INTO residents VALUES (7, 1, 'src', '123'), (8, 1, NULL, ' 123 ')")
        )
        connection.execute(
            sa.text(
                "INSERT INTO payment_entries VALUES "
                "(1, 1, 7, '123', NULL), (2, 1, NULL, ' 555 ', NULL), "
                "(3, 1, NULL, '999', NULL), (4, 1, NULL, '000', NULL), "
                "(5, 1, NULL, '123', NULL)"
            )
        )
        migration._link_source_payments(connection)
        migration._link_manual_payments(connection)
        rows = dict(
            connection.execute(sa.text("SELECT id, employee_id FROM payment_entries")).all()
        )
        assert rows == {1: "src", 2: "one", 3: None, 4: None, 5: None}
