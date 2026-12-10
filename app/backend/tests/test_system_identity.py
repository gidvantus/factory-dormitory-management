"""Системные ФИО, Т·н и телефон из карточки и старых столбцов (#366)."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.personnel import Employee
from app.models.resident import Resident
from app.models.table_column import TableColumn
from app.table_data import ensure_columns
from tests.conftest import sign_in
from tests.test_reports import create_dormitory


def legacy(db_session: Session, dorm: int, table: str, name: str) -> TableColumn:
    column = TableColumn(
        dormitory_id=dorm,
        table_key=table,
        name=name,
        kind="text",
        position=90,
    )
    db_session.add(column)
    db_session.flush()
    return column


def employee(client: TestClient, **fields: str) -> str:
    response = client.post("/api/personnel/employees", json=fields)
    assert response.status_code == 201, response.text
    return response.json()["employee_id"]


def test_ensure_columns_fills_identity_from_card_and_old_columns(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    carded = employee(
        client,
        full_name="Карточка Имя",
        personnel_number="CARD-1",
        phone="+7 900 000-00-01",
    )
    # Карточка без номера и ФИО — как историческая: номер должен прийти из «Т/Н».
    blank = "blank-card"
    db_session.add(Employee(id=blank, full_name=None, personnel_number=None))
    db_session.flush()
    fallback = employee(client, personnel_number="CARD-3")
    legacy_full = {
        table: legacy(db_session, dorm, table, "ФИО") for table in ("residents", "inflow", "outflow")
    }
    legacy_number = {
        table: legacy(db_session, dorm, table, "Т/Н") for table in ("residents", "inflow", "outflow")
    }
    legacy_phone = legacy(db_session, dorm, "residents", "Телефон")

    db_session.add_all(
        [
            Resident(
                dormitory_id=dorm,
                employee_id=carded,
                custom_values={
                    str(legacy_full["residents"].id): "Старое Имя",
                    str(legacy_number["residents"].id): "OLD-1",
                    str(legacy_phone.id): "+7 900 111-11-11",
                },
            ),
            Resident(
                dormitory_id=dorm,
                employee_id=blank,
                full_name="Текущее Имя",
                personnel_number="CUR-2",
                custom_values={
                    str(legacy_full["residents"].id): "Второе Имя",
                    str(legacy_number["residents"].id): "OLD-2",
                },
            ),
            Resident(
                dormitory_id=dorm,
                employee_id=fallback,
                custom_values={str(legacy_phone.id): "+7 900 333-33-33"},
            ),
            PersonnelInflow(
                dormitory_id=dorm,
                employee_id=carded,
                custom_values={str(legacy_full["inflow"].id): "Старый Приток"},
            ),
            PersonnelInflow(
                dormitory_id=dorm,
                employee_id=blank,
                custom_values={
                    str(legacy_full["inflow"].id): "Приток Без Номера",
                    str(legacy_number["inflow"].id): "IN-B",
                },
            ),
            PersonnelInflow(
                dormitory_id=dorm,
                employee_id=fallback,
                custom_values={
                    str(legacy_full["inflow"].id): "Приток Второй",
                    str(legacy_number["inflow"].id): "IN-2",
                },
            ),
            PersonnelOutflow(
                dormitory_id=dorm,
                employee_id=fallback,
                custom_values={str(legacy_full["outflow"].id): "Отток Третий"},
            ),
        ]
    )
    db_session.flush()

    for table in ("residents", "inflow", "outflow"):
        ensure_columns(db_session, dorm, table)
    db_session.flush()
    db_session.expire_all()

    residents = {
        row.employee_id: row for row in db_session.query(Resident).filter_by(dormitory_id=dorm)
    }
    assert residents[carded].full_name == "Карточка Имя"
    assert residents[carded].personnel_number == "CARD-1"
    assert residents[carded].phone == "+7 900 000-00-01"
    assert residents[blank].full_name == "Второе Имя"
    assert residents[blank].personnel_number == "OLD-2"
    assert residents[fallback].phone == "+7 900 333-33-33"

    inflows = {
        row.employee_id: row for row in db_session.query(PersonnelInflow).filter_by(dormitory_id=dorm)
    }
    phone_column = next(
        column
        for column in ensure_columns(db_session, dorm, "inflow")
        if column.name == "Телефон"
    )
    assert inflows[carded].full_name == "Карточка Имя"
    assert inflows[carded].custom_values[str(phone_column.id)] == "+7 900 000-00-01"
    assert inflows[blank].full_name == "Приток Без Номера"
    assert inflows[blank].personnel_number == "IN-B"
    assert inflows[fallback].full_name == "Приток Второй"
    assert inflows[fallback].personnel_number == "CARD-3"
    # Телефон проживающих того же employee_id и общежития.
    assert inflows[fallback].custom_values[str(phone_column.id)] == "+7 900 333-33-33"

    outflows = {
        row.employee_id: row for row in db_session.query(PersonnelOutflow).filter_by(dormitory_id=dorm)
    }
    outflow_phone = next(
        column
        for column in ensure_columns(db_session, dorm, "outflow")
        if column.name == "Телефон"
    )
    assert outflows[fallback].full_name == "Отток Третий"
    assert outflows[fallback].custom_values[str(outflow_phone.id)] == "+7 900 333-33-33"


def test_empty_card_values_do_not_clear_rows(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    person = employee(
        client,
        full_name="Неочищаемый Иван",
        personnel_number="KEEP-1",
        phone="+7 900 222-22-22",
    )
    created = client.post(
        "/api/personnel/rows",
        json={"dormitory_id": dorm, "table_key": "residents", "employee_id": person, "values": {}},
    )
    assert created.status_code == 201, created.text

    cleared = client.patch(
        f"/api/personnel/employees/{person}", json={"full_name": None, "phone": None}
    )
    assert cleared.status_code == 200, cleared.text
    db_session.expire_all()
    resident = db_session.get(Resident, created.json()["row_id"])
    assert resident is not None
    assert resident.full_name == "Неочищаемый Иван"
    assert resident.phone == "+7 900 222-22-22"


def test_card_phone_overrides_hidden_named_phone(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    person = employee(
        client,
        full_name="Скрытый Телефон",
        personnel_number="HIDE-1",
        phone="+7 900 444-44-44",
    )
    created = client.post(
        "/api/personnel/rows",
        json={"dormitory_id": dorm, "table_key": "inflow", "employee_id": person, "values": {}},
    )
    assert created.status_code == 201, created.text
    phone_column = next(
        column
        for column in client.get(f"/api/dormitories/{dorm}/tables/inflow/columns").json()
        if column["name"] == "Телефон"
    )
    hidden = client.delete(f"/api/dormitories/{dorm}/tables/inflow/columns/{phone_column['id']}")
    assert hidden.status_code == 204, hidden.text

    updated = client.patch(f"/api/personnel/employees/{person}", json={"phone": "+7 900 555-55-55"})
    assert updated.status_code == 200, updated.text
    db_session.expire_all()
    row = db_session.get(PersonnelInflow, created.json()["row_id"])
    assert row is not None
    assert row.custom_values[str(phone_column["id"])] == "+7 900 555-55-55"


def test_mapped_phone_cell_edit_does_not_change_card(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    phone = "+7 900 666-66-66"
    person = employee(client, full_name="Строкин Иван", personnel_number="EDIT-1", phone=phone)
    inflow_row = client.post(
        "/api/personnel/rows",
        json={"dormitory_id": dorm, "table_key": "inflow", "employee_id": person, "values": {}},
    )
    assert inflow_row.status_code == 201, inflow_row.text
    mobile = client.post(
        f"/api/dormitories/{dorm}/tables/inflow/columns",
        json={"name": "Мобильный", "kind": "text"},
    ).json()
    dormitory = db_session.get(Dormitory, dorm)
    assert dormitory is not None
    dormitory.transfer_column_mappings = {
        **dormitory.transfer_column_mappings,
        "employee_card:inflow": {"phone": mobile["id"]},
    }
    db_session.flush()

    edited = client.put(
        f"/api/dormitories/{dorm}/tables/inflow/rows/{inflow_row.json()['row_id']}"
        f"/cells/{mobile['id']}",
        json={"value": "+7 900 888-88-88"},
    )
    assert edited.status_code == 200, edited.text
    db_session.expire_all()
    row = db_session.get(PersonnelInflow, inflow_row.json()["row_id"])
    assert row is not None
    assert row.custom_values[str(mobile["id"])] == "+7 900 888-88-88"
    careful = client.get(f"/api/personnel/employees/{person}/profile").json()["employee"]
    assert careful["phone"] == phone


def test_link_syncs_card_into_row_without_reverse_write(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    person = employee(client, personnel_number="LINK-1", phone="+7 900 999-99-99")
    row = Resident(
        dormitory_id=dorm,
        employee_id=None,
        full_name="Легаси Имя",
        personnel_number="LEGACY-1",
        phone="+7 900 101-01-01",
    )
    db_session.add(row)
    db_session.commit()

    checked = client.post(
        "/api/personnel/check",
        json={"personnel_number": "LINK-1", "phone": "+7 900 999-99-99"},
    )
    assert checked.status_code == 200, checked.text
    linked = client.post(
        "/api/personnel/link",
        json={
            "dormitory_id": dorm,
            "table_key": "residents",
            "row_id": row.id,
            "identity": {
                "mode": "existing",
                "employee_id": person,
                "personnel_number": "LINK-1",
                "phone": "+7 900 999-99-99",
                "check_token": checked.json()["check_token"],
            },
        },
    )
    assert linked.status_code == 200, linked.text
    db_session.expire_all()
    stored = db_session.get(Resident, row.id)
    assert stored is not None
    assert stored.phone == "+7 900 999-99-99"
    # Пустое ФИО карточки не затирает строку и не заполняется из неё.
    assert stored.full_name == "Легаси Имя"
    card = client.get(f"/api/personnel/employees/{person}/profile").json()["employee"]
    assert card["full_name"] is None
