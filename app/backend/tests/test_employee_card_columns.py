"""Назначенные столбцы заполняют основные данные и сохраняют явный выбор."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.test_inflow_actions import column
from tests.test_inflow_entry import form, payload, setup
from tests.test_reports import create_dormitory

SETTINGS = "/api/personnel/card-columns"


def test_new_employee_uses_configured_columns_from_inflow(
    client: TestClient, db_session: Session
) -> None:
    dorm, _ = setup(client, db_session)
    fields = [
        ("full_name", "Имя для карточки", "text", "Макаров Андрей"),
        ("personnel_number", "Табельный № клиента", "number", "1245"),
        ("phone", "Контактный телефон", "text", "+79001234567"),
    ]
    values = {"full_name": "Андрей Макаров"}
    mapping = {}
    for field, name, kind, value in fields:
        resident_column = column(client, dorm, "residents", name, kind)
        inflow_column = column(client, dorm, "inflow", name, kind)
        mapping[field] = inflow_column["id"]
        values[str(resident_column["id"])] = value
    saved = client.put(
        SETTINGS,
        json={
            "mappings": [
                {"dormitory_id": dorm, "table_key": "inflow", "fields": mapping},
            ]
        },
    )
    assert saved.is_success, saved.text
    created = client.post(
        f"/api/dormitories/{dorm}/inflow/entries", json=payload(client, form(client, dorm), values)
    )
    assert created.is_success, created.text
    profile = client.get(f"/api/personnel/employees/{created.json()['employee_id']}/profile").json()
    assert {key: profile["employee"][key] for key, _, _, _ in fields} == {
        key: value for key, _, _, value in fields
    }
    assert not profile["detail"].get("card_field_conflicts")


def test_existing_card_reuses_saved_value_and_conflict_choices_are_persistent(
    client: TestClient, db_session: Session
) -> None:
    dorm, _ = setup(client, db_session)
    for key in ("residents", "inflow"):
        columns_url = f"/api/dormitories/{dorm}/tables/{key}/columns"
        default = next(
            item
            for item in client.get(columns_url).json()
            if item["builtin_key"] == "personnel_number"
        )
        assert client.delete(f"{columns_url}/{default['id']}").status_code == 204
    resident_column = column(client, dorm, "residents", "Т/Н", "number")
    inflow_column = column(client, dorm, "inflow", "Т/Н", "number")
    definition = form(client, dorm)
    created = client.post(
        f"/api/dormitories/{dorm}/inflow/entries",
        json=payload(
            client, definition, {"full_name": "АА Макаров", str(resident_column["id"]): "102"}
        ),
    )
    assert created.is_success, created.text
    row = created.json()
    base = f"/api/personnel/employees/{row['employee_id']}"
    profile_url = base + "/profile"
    assert client.get(profile_url).json()["employee"]["personnel_number"] is None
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
    assert saved.status_code == 200 and saved.json()["updated_cards"] == 1, saved.text
    assert client.get(profile_url).json()["employee"]["personnel_number"] == "102"
    columns_url = f"/api/dormitories/{dorm}/tables/inflow"
    renamed = client.patch(
        f"{columns_url}/columns/{inflow_column['id']}",
        json={"name": "Табельный номер в договоре", "kind": "number", "options": []},
    )
    assert renamed.is_success, renamed.text
    cell = f"{columns_url}/rows/{row['id']}/cells/{inflow_column['id']}"
    assert client.put(cell, json={"value": "104"}).is_success
    data = client.get(profile_url).json()
    conflict = data["detail"]["card_field_conflicts"][0]
    assert conflict["current"] == data["employee"]["personnel_number"] == "102"
    assert conflict["options"][0]["value"] == "104"
    assert "Табельный номер в договоре" in conflict["options"][0]["sources"][0]
    assert client.get(base).json()["card_field_conflicts"] == [conflict]
    choice_url = base + "/card-field-choice"
    choice = {"field": "personnel_number", "value": "102", "token": conflict["token"]}
    assert client.post(choice_url, json=choice).is_success
    assert not client.get(profile_url).json()["detail"].get("card_field_conflicts")

    assert client.put(cell, json={"value": "106"}).is_success
    assert client.post(choice_url, json=choice).status_code == 409
    new_conflict = client.get(profile_url).json()["detail"]["card_field_conflicts"][0]
    assert client.post(
        choice_url, json={**choice, "value": "106", "token": new_conflict["token"]}
    ).is_success
    value = client.get(profile_url).json()
    assert value["employee"]["personnel_number"] == "106"
    assert not value["detail"].get("card_field_conflicts")


def test_bulk_settings_leave_disagreeing_values_for_employee_choice(
    client: TestClient, db_session: Session
) -> None:
    first, _ = setup(client, db_session)
    second = create_dormitory(client, "Второе общежитие")
    employee_id = None
    mappings = []
    inflow_rows: dict[int, int] = {}
    for dorm, name, number in [(first, "Номер клиента", "001"), (second, "Табельный №", "002")]:
        resident_column = column(client, dorm, "residents", name, "text")
        inflow_column = column(client, dorm, "inflow", name, "text")
        data = payload(
            client,
            form(client, dorm),
            {"full_name": "Лебедев Иван", str(resident_column["id"]): number},
            employee_id,
        )
        created = client.post(f"/api/dormitories/{dorm}/inflow/entries", json=data)
        assert created.is_success, created.text
        employee_id = created.json()["employee_id"]
        inflow_rows[dorm] = created.json()["id"]
        mappings.append(
            {
                "dormitory_id": dorm,
                "table_key": "inflow",
                "fields": {
                    "personnel_number": inflow_column["id"],
                },
            }
        )
    saved = client.put(SETTINGS, json={"mappings": mappings})
    assert saved.is_success and saved.json()["updated_cards"] == 0, saved.text
    base = f"/api/personnel/employees/{employee_id}"
    profile = client.get(base + "/profile").json()
    conflict = profile["detail"]["card_field_conflicts"][0]
    assert profile["employee"]["personnel_number"] is None
    assert [option["value"] for option in conflict["options"]] == ["001", "002"]
    kept = client.post(
        base + "/card-field-choice",
        json={
            "field": "personnel_number",
            "value": None,
            "token": conflict["token"],
        },
    )
    assert kept.is_success, kept.text
    changed = client.patch(
        f"/api/dormitories/{first}/inflow/{inflow_rows[first]}", json={"notes": "Проверено"}
    )
    assert changed.is_success, changed.text
    refreshed = client.get(base + "/profile").json()
    assert refreshed["employee"]["personnel_number"] is None
    assert not refreshed["detail"].get("card_field_conflicts")
