"""Карточка — источник ФИО/номера/телефона для строк общежития (#350)."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.resident import Resident
from tests.test_inflow_actions import column
from tests.test_inflow_entry import form, payload, setup
from tests.test_reports import create_dormitory

SETTINGS = "/api/personnel/card-columns"


def test_new_row_keeps_card_values_from_inflow(client: TestClient, db_session: Session) -> None:
    dorm, _ = setup(client, db_session)
    values: dict[str, object] = {}
    for name, kind, value in (
        ("Имя для карточки", "text", "Макаров Андрей"),
        ("Табельный № клиента", "number", "1245"),
        ("Контактный телефон", "text", "+79001234567"),
    ):
        resident_column = column(client, dorm, "residents", name, kind)
        column(client, dorm, "inflow", name, kind)
        values[str(resident_column["id"])] = value
    employee = client.post(
        "/api/personnel/employees",
        json={
            "full_name": "Макаров Андрей",
            "personnel_number": "CARD-1",
            "phone": "+79001234567",
        },
    )
    assert employee.status_code == 201, employee.text
    created = client.post(
        f"/api/dormitories/{dorm}/inflow/entries",
        json=payload(client, form(client, dorm), values, employee.json()["employee_id"]),
    )
    assert created.is_success, created.text
    profile = client.get(f"/api/personnel/employees/{created.json()['employee_id']}/profile").json()
    assert profile["employee"]["full_name"] == "Макаров Андрей"
    assert profile["employee"]["personnel_number"] == "CARD-1"
    assert profile["employee"]["phone"] == "+79001234567"
    assert created.json()["full_name"] == "Макаров Андрей"
    assert not profile["detail"].get("card_field_conflicts")


def test_card_columns_setting_does_not_overwrite_card(
    client: TestClient, db_session: Session
) -> None:
    dorm, _ = setup(client, db_session)
    inflow_column = column(client, dorm, "inflow", "Табельный № клиента", "text")
    employee = client.post(
        "/api/personnel/employees",
        json={"full_name": "Иванов Иван", "personnel_number": "CARD-2"},
    )
    assert employee.status_code == 201, employee.text
    created = client.post(
        f"/api/dormitories/{dorm}/inflow/entries",
        json=payload(client, form(client, dorm), {}, employee.json()["employee_id"]),
    )
    assert created.is_success, created.text
    saved = client.put(
        SETTINGS,
        json={
            "mappings": [
                {
                    "dormitory_id": dorm,
                    "table_key": "inflow",
                    "fields": {"personnel_number": inflow_column["id"]},
                },
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["updated_cards"] == 0
    profile = client.get(
        f"/api/personnel/employees/{employee.json()['employee_id']}/profile"
    ).json()
    assert profile["employee"]["personnel_number"] == "CARD-2"


def test_inflow_entry_fills_system_phone_from_card(client: TestClient, db_session: Session) -> None:
    dorm, _ = setup(client, db_session)
    employee = client.post(
        "/api/personnel/employees",
        json={
            "full_name": "Петров Пётр",
            "personnel_number": "PHONE-E",
            "phone": "+79007654321",
        },
    )
    assert employee.status_code == 201, employee.text
    created = client.post(
        f"/api/dormitories/{dorm}/inflow/entries",
        json=payload(client, form(client, dorm), {}, employee.json()["employee_id"]),
    )
    assert created.is_success, created.text
    columns = client.get(f"/api/dormitories/{dorm}/tables/inflow/columns").json()
    phone = next(column for column in columns if column["name"] == "Телефон")
    assert phone["builtin_key"] is None
    assert phone["system_named"] is True
    assert created.json()["custom_values"][str(phone["id"])] == "+79007654321"


def test_card_field_choice_syncs_row_and_empty_does_not_clear(
    client: TestClient, db_session: Session
) -> None:
    dorm, _ = setup(client, db_session)
    employee = client.post(
        "/api/personnel/employees",
        json={"full_name": "Текущее Имя", "personnel_number": "CHOICE-1"},
    )
    assert employee.status_code == 201, employee.text
    employee_id = employee.json()["employee_id"]
    created = client.post(
        "/api/personnel/rows",
        json={
            "dormitory_id": dorm,
            "table_key": "residents",
            "employee_id": employee_id,
            "values": {},
        },
    )
    assert created.status_code == 201, created.text
    row_id = created.json()["row_id"]
    full_name_column = next(
        item
        for item in client.get(f"/api/dormitories/{dorm}/tables/residents/columns").json()
        if item["builtin_key"] == "full_name"
    )
    dormitory = db_session.get(Dormitory, dorm)
    assert dormitory is not None
    dormitory.transfer_column_mappings = {
        **(dormitory.transfer_column_mappings or {}),
        "employee_card:residents": {"full_name": full_name_column["id"]},
    }
    row = db_session.get(Resident, row_id)
    assert row is not None
    row.full_name = "Старое Имя"
    db_session.flush()
    db_session.expire_all()

    conflicts = client.get(f"/api/personnel/employees/{employee_id}/profile").json()["detail"][
        "card_field_conflicts"
    ]
    conflict = next(item for item in conflicts if item["field"] == "full_name")
    assert conflict["current"] == "Текущее Имя"

    chosen = client.post(
        f"/api/personnel/employees/{employee_id}/card-field-choice",
        json={"field": "full_name", "value": "Текущее Имя", "token": conflict["token"]},
    )
    assert chosen.status_code == 200, chosen.text
    db_session.expire_all()
    row = db_session.get(Resident, row_id)
    assert row is not None
    assert row.full_name == "Текущее Имя"

    cleared = client.patch(f"/api/personnel/employees/{employee_id}", json={"full_name": None})
    assert cleared.status_code == 200, cleared.text
    db_session.expire_all()
    conflicts = client.get(f"/api/personnel/employees/{employee_id}/profile").json()["detail"][
        "card_field_conflicts"
    ]
    empty_conflict = next(item for item in conflicts if item["field"] == "full_name")
    assert empty_conflict["current"] is None
    # Выбор пустого значения не чистит непустое значение строки.
    kept = client.post(
        f"/api/personnel/employees/{employee_id}/card-field-choice",
        json={"field": "full_name", "value": None, "token": empty_conflict["token"]},
    )
    assert kept.status_code == 200, kept.text
    db_session.expire_all()
    row = db_session.get(Resident, row_id)
    assert row is not None
    assert row.full_name == "Текущее Имя"


def test_bulk_settings_leave_card_values_untouched(client: TestClient, db_session: Session) -> None:
    first, _ = setup(client, db_session)
    second = create_dormitory(client, "Второе общежитие")
    employee = client.post(
        "/api/personnel/employees",
        json={"full_name": "Лебедев Иван", "personnel_number": "CARD-3"},
    )
    assert employee.status_code == 201, employee.text
    mappings = []
    for dorm, name in ((first, "Номер клиента"), (second, "Табельный №")):
        resident_column = column(client, dorm, "residents", name, "text")
        inflow_column = column(client, dorm, "inflow", name, "text")
        created = client.post(
            f"/api/dormitories/{dorm}/inflow/entries",
            json=payload(
                client,
                form(client, dorm),
                {str(resident_column["id"]): "001"},
                employee.json()["employee_id"],
            ),
        )
        assert created.is_success, created.text
        # Второе общежитие заполняем только после обработки первого притока:
        # необработанный приток в другом доме делает сотрудника занятым (#422).
        if dorm == first:
            from app.models.inflow import PersonnelInflow

            first_row = db_session.get(PersonnelInflow, created.json()["id"])
            assert first_row is not None
            first_row.processed_as = "outflow"
            first_row.processed_row_id = 999
            db_session.commit()
        mappings.append(
            {
                "dormitory_id": dorm,
                "table_key": "inflow",
                "fields": {"personnel_number": inflow_column["id"]},
            }
        )
    saved = client.put(SETTINGS, json={"mappings": mappings})
    assert saved.is_success and saved.json()["updated_cards"] == 0, saved.text
    profile = client.get(
        f"/api/personnel/employees/{employee.json()['employee_id']}/profile"
    ).json()
    assert profile["employee"]["personnel_number"] == "CARD-3"
    # Строки со старым «001» могут остаться источником расхождения, но карточка не меняется.
    for conflict in profile["detail"].get("card_field_conflicts", []):
        assert conflict["current"] == "CARD-3"
