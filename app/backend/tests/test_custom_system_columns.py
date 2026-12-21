"""Системные столбцы новых пользовательских таблиц (#374)."""

from io import BytesIO
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.custom_tab import CustomTab
from app.models.dormitory import Dormitory
from app.models.personnel import Employee, PersonnelBinding
from app.models.table_column import TableColumn
from app.table_exchange import prepare_table
from tests.conftest import sign_in
from tests.test_reports import create_dormitory

API = "/api/personnel"
SYSTEM_NAMES = {"ФИО", "Т/н", "Телефон"}


def make_tab(client: TestClient, dorm: int, name: str = "Своя таблица", **extra: Any) -> dict:
    response = client.post(f"/api/dormitories/{dorm}/tabs", json={"name": name, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def make_table(
    client: TestClient,
    dorm: int,
    columns: list[dict[str, Any]] | None = None,
    *,
    tab_item: dict | None = None,
) -> tuple[dict, list[dict], str]:
    item = tab_item or make_tab(client, dorm)
    response = client.post(
        f"/api/dormitories/{dorm}/tabs/{item['id']}/table",
        json={"columns": columns or [{"name": "Заметка", "kind": "text"}]},
    )
    assert response.status_code == 201, response.text
    table = f"/api/dormitories/{dorm}/tables/{item['table_key']}"
    return item, client.get(table + "/columns").json(), table


def create_employee(client: TestClient, **fields: Any) -> str:
    payload = {
        "full_name": "Иванов Иван",
        "personnel_number": "SYS-1",
        "phone": "+7 900 000-00-01",
        **fields,
    }
    response = client.post(API + "/employees", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["employee_id"]


def test_new_list_table_creates_hidden_system_columns_and_binding(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item, columns, _table = make_table(client, dorm)
    by_name = {column["name"]: column for column in columns}
    assert set(by_name) == {"Заметка", "Удалить"} | SYSTEM_NAMES
    for name in SYSTEM_NAMES:
        assert by_name[name]["kind"] == "text"
        assert by_name[name]["archived"] is True
    binding = client.get(f"{API}/bindings/{dorm}/{item['table_key']}").json()
    assert binding["fields"] == {
        "full_name": by_name["ФИО"]["id"],
        "personnel_number": by_name["Т/н"]["id"],
        "phone": by_name["Телефон"]["id"],
    }
    settings = client.get(f"/api/dormitories/{dorm}/settings").json()
    shown = {column["name"]: column for column in settings["tables"][item["table_key"]]}
    for name in SYSTEM_NAMES:
        assert shown[name]["archived"] is True


def test_rows_without_employee_stay_empty_and_card_fills_visible_and_hidden(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item, columns, table = make_table(client, dorm)
    by_name = {column["name"]: column for column in columns}
    base = f"/api/dormitories/{dorm}/tabs/{item['id']}"
    blank = client.post(base + "/rows").json()
    assert client.get(API).json()["employees"] == []
    employee = create_employee(client)
    created = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "employee_id": employee,
            "values": {},
        },
    )
    assert created.status_code == 201, created.text
    db_session.expire_all()
    rows = {row["id"]: row for row in client.get(base + "/rows").json()}
    assert not any(
        str(by_name[name]["id"]) in rows[blank["id"]]["custom_values"] for name in SYSTEM_NAMES
    )
    values = rows[created.json()["row_id"]]["custom_values"]
    assert values[str(by_name["ФИО"]["id"])] == "Иванов Иван"
    assert values[str(by_name["Т/н"]["id"])] == "SYS-1"
    assert values[str(by_name["Телефон"]["id"])] == "+7 900 000-00-01"

    # После показа столбца значения уже на месте.
    assert client.post(f"{table}/columns/{by_name['Телефон']['id']}/restore").status_code == 200
    patched = client.patch(
        f"{API}/employees/{employee}",
        json={
            "full_name": "Петров Пётр",
            "personnel_number": "SYS-2",
            "phone": "+7 900 111-22-33",
        },
    )
    assert patched.status_code == 200, patched.text
    db_session.expire_all()
    row = next(
        row for row in client.get(base + "/rows").json() if row["id"] == created.json()["row_id"]
    )
    assert row["custom_values"][str(by_name["ФИО"]["id"])] == "Петров Пётр"
    assert row["custom_values"][str(by_name["Т/н"]["id"])] == "SYS-2"
    assert row["custom_values"][str(by_name["Телефон"]["id"])] == "+7 900 111-22-33"

    # Пустое значение карточки не затирает непустое табличное.
    cleared = client.patch(f"{API}/employees/{employee}", json={"full_name": None})
    assert cleared.status_code == 200, cleared.text
    db_session.expire_all()
    row = next(
        row for row in client.get(base + "/rows").json() if row["id"] == created.json()["row_id"]
    )
    assert row["custom_values"][str(by_name["ФИО"]["id"])] == "Петров Пётр"


def test_create_record_fills_hidden_system_columns(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item, columns, _table = make_table(client, dorm)
    by_name = {column["name"]: column for column in columns}
    employee = create_employee(client, full_name="Реестров Ростислав", personnel_number="REC-1")
    fields = {"full_name": "Реестров Ростислав", "personnel_number": "REC-1"}
    checked = client.post(API + "/check", json=fields).json()
    response = client.post(
        API + "/records",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "identity": {
                **fields,
                "mode": "existing",
                "employee_id": employee,
                "check_token": checked["check_token"],
            },
            "values": {},
        },
    )
    assert response.status_code == 201, response.text
    db_session.expire_all()
    rows = client.get(f"/api/dormitories/{dorm}/tabs/{item['id']}/rows").json()
    stored = next(row for row in rows if row["id"] == response.json()["row_id"])
    assert stored["custom_values"][str(by_name["ФИО"]["id"])] == "Реестров Ростислав"
    assert stored["custom_values"][str(by_name["Т/н"]["id"])] == "REC-1"
    assert stored["custom_values"][str(by_name["Телефон"]["id"])] == "+7 900 000-00-01"


def test_link_record_fills_bound_system_columns(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item, columns, _table = make_table(client, dorm)
    by_name = {column["name"]: column for column in columns}
    base = f"/api/dormitories/{dorm}/tabs/{item['id']}"
    row = client.post(base + "/rows").json()
    employee = create_employee(client, full_name="Сидоров Сидор", personnel_number="LINK-1")
    fields = {"full_name": "Сидоров Сидор", "personnel_number": "LINK-1"}
    checked = client.post(API + "/check", json=fields).json()
    response = client.post(
        API + "/link",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "row_id": row["id"],
            "identity": {
                **fields,
                "mode": "existing",
                "employee_id": employee,
                "check_token": checked["check_token"],
            },
        },
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    stored = next(r for r in client.get(base + "/rows").json() if r["id"] == row["id"])
    assert stored["custom_values"][str(by_name["ФИО"]["id"])] == "Сидоров Сидор"
    assert stored["custom_values"][str(by_name["Т/н"]["id"])] == "LINK-1"
    assert stored["custom_values"][str(by_name["Телефон"]["id"])] == "+7 900 000-00-01"


def test_collision_adopts_text_column_keeps_visibility_and_rejects_wrong_type(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item, columns, _table = make_table(
        client,
        dorm,
        [
            {"name": "ф и о", "kind": "text"},
            {"name": "Т-н", "kind": "text"},
            {"name": "телефон", "kind": "text"},
        ],
    )
    assert [column["name"] for column in columns] == ["ф и о", "Т-н", "телефон", "Удалить"]
    assert all(not column["archived"] for column in columns)
    binding = client.get(f"{API}/bindings/{dorm}/{item['table_key']}").json()
    by_name = {column["name"]: column for column in columns}
    assert binding["fields"] == {
        "full_name": by_name["ф и о"]["id"],
        "personnel_number": by_name["Т-н"]["id"],
        "phone": by_name["телефон"]["id"],
    }

    # Неверный тип столбца с зарезервированным именем — 422 без создания таблицы.
    bad_tab = make_tab(client, dorm, "С ошибкой")
    bad = client.post(
        f"/api/dormitories/{dorm}/tabs/{bad_tab['id']}/table",
        json={"columns": [{"name": "ФИО", "kind": "number"}]},
    )
    assert bad.status_code == 422
    assert "текстовым" in bad.json()["detail"]
    assert not client.get(f"/api/dormitories/{dorm}/tabs").json()[1]["table_created"]

    # Несколько совпадений: усыновляется первый по позиции, дубль не создаётся.
    many_tab = make_tab(client, dorm, "Дубли")
    response = client.post(
        f"/api/dormitories/{dorm}/tabs/{many_tab['id']}/table",
        json={
            "columns": [
                {"name": "Ф.И.О.", "kind": "text"},
                {"name": "ФИО", "kind": "text"},
            ]
        },
    )
    assert response.status_code == 201, response.text
    many_columns = client.get(
        f"/api/dormitories/{dorm}/tables/{many_tab['table_key']}/columns"
    ).json()
    fio_columns = [column for column in many_columns if column["name"] in ("Ф.И.О.", "ФИО")]
    assert len(fio_columns) == 2
    binding = client.get(f"{API}/bindings/{dorm}/{many_tab['table_key']}").json()
    assert binding["fields"]["full_name"] == fio_columns[0]["id"]
    assert len([column for column in many_columns if column["name"] == "Т/н"]) == 1
    assert len([column for column in many_columns if column["name"] == "Телефон"]) == 1


def test_copy_and_template_keep_binding_but_old_copy_does_not(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    first, second = create_dormitory(client), create_dormitory(client, "Южное")
    root = make_tab(client, first, "Документы")
    make_table(client, first, tab_item=root)
    child = make_tab(client, first, "Паспорта", parent_id=root["id"])
    _child_item, child_columns, _ = make_table(client, first, tab_item=child)
    copy = client.post(
        f"/api/dormitories/{second}/tabs",
        json={"name": "Копия", "source_tab_id": root["id"]},
    )
    assert copy.status_code == 201, copy.text
    copied_root = copy.json()
    binding = client.get(f"{API}/bindings/{second}/{copied_root['table_key']}").json()
    copied_columns = client.get(
        f"/api/dormitories/{second}/tables/{copied_root['table_key']}/columns"
    ).json()
    copied_by_name = {column["name"]: column for column in copied_columns}
    assert binding["fields"] == {
        "full_name": copied_by_name["ФИО"]["id"],
        "personnel_number": copied_by_name["Т/н"]["id"],
        "phone": copied_by_name["Телефон"]["id"],
    }
    tabs = client.get(f"/api/dormitories/{second}/tabs").json()
    copied_child = next(tab for tab in tabs if tab["name"] == "Паспорта")
    child_binding = client.get(f"{API}/bindings/{second}/{copied_child['table_key']}").json()
    child_copy_columns = client.get(
        f"/api/dormitories/{second}/tables/{copied_child['table_key']}/columns"
    ).json()
    assert child_binding["fields"]["full_name"] == next(
        column["id"] for column in child_copy_columns if column["name"] == "ФИО"
    )
    assert len(child_copy_columns) == len(child_columns)

    # Старая таблица без binding копируется без системности и без новых столбцов.
    legacy_tab = make_tab(client, second, "Старая")
    _legacy_item, legacy_columns, _ = make_table(client, second, tab_item=legacy_tab)
    legacy_binding = db_session.scalar(
        select(PersonnelBinding).where(
            PersonnelBinding.dormitory_id == second,
            PersonnelBinding.table_key == legacy_tab["table_key"],
        )
    )
    assert legacy_binding is not None
    db_session.delete(legacy_binding)
    db_session.execute(
        delete(TableColumn).where(
            TableColumn.dormitory_id == second,
            TableColumn.table_key == legacy_tab["table_key"],
            TableColumn.name.in_(SYSTEM_NAMES),
        )
    )
    db_session.commit()
    legacy_copy = client.post(
        f"/api/dormitories/{second}/tabs",
        json={"name": "Старая копия", "source_tab_id": legacy_tab["id"]},
    )
    assert legacy_copy.status_code == 201, legacy_copy.text
    legacy_copy_key = legacy_copy.json()["table_key"]
    legacy_copy_columns = client.get(
        f"/api/dormitories/{second}/tables/{legacy_copy_key}/columns"
    ).json()
    assert [column["name"] for column in legacy_copy_columns] == [
        column["name"] for column in legacy_columns if column["name"] not in SYSTEM_NAMES
    ]
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == second,
                PersonnelBinding.table_key == legacy_copy_key,
            )
        )
        is None
    )

    # Шаблон общежития переносит binding на новые ID столбцов.
    template = client.post(
        "/api/dormitory-templates", json={"dormitory_id": first, "name": "Образец"}
    )
    assert template.status_code == 201, template.text
    restored = client.post(
        "/api/dormitories",
        json={
            "name": "Из шаблона",
            "client_name": "Клиент",
            "structure_template_id": template.json()["id"],
        },
    )
    assert restored.status_code == 201, restored.text
    new_dorm = restored.json()["id"]
    new_tab = next(
        tab
        for tab in client.get(f"/api/dormitories/{new_dorm}/tabs").json()
        if tab["name"] == "Документы"
    )
    new_binding = client.get(f"{API}/bindings/{new_dorm}/{new_tab['table_key']}").json()
    new_columns = client.get(
        f"/api/dormitories/{new_dorm}/tables/{new_tab['table_key']}/columns"
    ).json()
    new_by_name = {column["name"]: column for column in new_columns}
    assert new_binding["fields"] == {
        "full_name": new_by_name["ФИО"]["id"],
        "personnel_number": new_by_name["Т/н"]["id"],
        "phone": new_by_name["Телефон"]["id"],
    }
    assert new_binding["fields"]["full_name"] != copied_root["id"]


def test_old_table_without_binding_is_not_changed_on_open(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item = make_tab(client, dorm, "Старая")
    response = client.post(
        f"/api/dormitories/{dorm}/tabs/{item['id']}/table",
        json={"columns": [{"name": "Поле", "kind": "text"}]},
    )
    assert response.status_code == 201, response.text
    db_session.execute(
        delete(PersonnelBinding).where(
            PersonnelBinding.dormitory_id == dorm,
            PersonnelBinding.table_key == item["table_key"],
        )
    )
    db_session.execute(
        delete(TableColumn).where(
            TableColumn.dormitory_id == dorm,
            TableColumn.table_key == item["table_key"],
            TableColumn.name.in_(SYSTEM_NAMES),
        )
    )
    db_session.commit()
    columns = client.get(f"/api/dormitories/{dorm}/tables/{item['table_key']}/columns").json()
    assert [column["name"] for column in columns] == ["Поле", "Удалить"]
    settings = client.get(f"/api/dormitories/{dorm}/settings").json()
    assert [column["name"] for column in settings["tables"][item["table_key"]]] == [
        "Поле",
        "Удалить",
    ]
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == dorm,
                PersonnelBinding.table_key == item["table_key"],
            )
        )
        is None
    )


def test_archive_arrival_plan_and_calendar_are_skipped_and_list_options_create_columns(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    archive = make_tab(client, dorm, "История", kind="archive")
    calendar = make_tab(
        client, dorm, "Календарь", options={"table_format": "calendar", "period_mode": "month"}
    )
    plan = make_tab(client, dorm, "План", options={"data_source": "arrival_plan"})
    period = make_tab(client, dorm, "Период", options={"period_mode": "month"})
    for key in (archive["table_key"], calendar["table_key"], plan["table_key"]):
        db_session.expire_all()
        binding = db_session.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == dorm, PersonnelBinding.table_key == key
            )
        )
        assert binding is None
    period_columns = client.get(
        f"/api/dormitories/{dorm}/tables/{period['table_key']}/columns"
    ).json()
    period_by_name = {column["name"]: column for column in period_columns}
    assert set(period_by_name) >= SYSTEM_NAMES
    assert all(period_by_name[name]["archived"] for name in SYSTEM_NAMES)
    binding = client.get(f"{API}/bindings/{dorm}/{period['table_key']}").json()
    assert set(binding["fields"]) == {"full_name", "personnel_number", "phone"}


def test_export_includes_shown_system_columns_and_import_excludes_bound_columns(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item, columns, table = make_table(client, dorm)
    by_name = {column["name"]: column for column in columns}
    employee = create_employee(client)
    created = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "employee_id": employee,
            "values": {},
        },
    )
    assert created.status_code == 201, created.text
    path = f"/api/dormitories/{dorm}/data-transfer/{item['table_key']}"

    def exported_sheet() -> Any:
        response = client.get(path + "/export")
        assert response.status_code == 200, response.text
        workbook = load_workbook(BytesIO(response.content))
        sheet = workbook["Данные"]
        return workbook, sheet

    workbook, sheet = exported_sheet()
    assert [cell.value for cell in sheet[1]] == ["Заметка"]
    workbook.close()
    assert client.post(f"{table}/columns/{by_name['Телефон']['id']}/restore").status_code == 200
    workbook, sheet = exported_sheet()
    names = [cell.value for cell in sheet[1]]
    assert names == ["Заметка", "Телефон"]
    assert sheet.cell(2, names.index("Телефон") + 1).value == "+7 900 000-00-01"
    workbook.close()

    dorm_row = db_session.get(Dormitory, dorm)
    assert dorm_row is not None
    importing = prepare_table(db_session, dorm_row, item["table_key"], None, None, importing=True)
    import_names = [column.name for column in importing.columns]
    assert "Заметка" in import_names
    assert "Телефон" not in import_names
    assert "ФИО" not in import_names
    assert "Т/н" not in import_names
    db_session.rollback()


def test_apply_binding_preserves_existing_custom_values_when_card_has_other_columns(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item = make_tab(client, dorm, "Своя")
    response = client.post(
        f"/api/dormitories/{dorm}/tabs/{item['id']}/table",
        json={"columns": [{"name": "Заметка", "kind": "text"}]},
    )
    assert response.status_code == 201, response.text
    columns = client.get(f"/api/dormitories/{dorm}/tables/{item['table_key']}/columns").json()
    by_name = {column["name"]: column for column in columns}
    employee = create_employee(client, full_name="Первый Вариант", personnel_number="KEEP-1")
    row = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "employee_id": employee,
            "values": {str(by_name["Заметка"]["id"]): "Моя заметка"},
        },
    )
    assert row.status_code == 201, row.text
    db_session.expire_all()
    stored = db_session.get(CustomTab, item["id"])
    assert stored is not None
    entry_row = next(
        r
        for r in client.get(f"/api/dormitories/{dorm}/tabs/{item['id']}/rows").json()
        if r["id"] == row.json()["row_id"]
    )
    assert entry_row["custom_values"][str(by_name["ФИО"]["id"])] == "Первый Вариант"
    assert entry_row["custom_values"][str(by_name["Телефон"]["id"])] == "+7 900 000-00-01"
    # Роль binding сохраняется после правки карточки; чужая заметка не затирается.
    patched = client.patch(f"{API}/employees/{employee}", json={"personnel_number": "KEEP-2"})
    assert patched.status_code == 200, patched.text
    db_session.expire_all()
    entry_row = next(
        r
        for r in client.get(f"/api/dormitories/{dorm}/tabs/{item['id']}/rows").json()
        if r["id"] == row.json()["row_id"]
    )
    assert entry_row["custom_values"][str(by_name["Т/н"]["id"])] == "KEEP-2"
    assert entry_row["custom_values"][str(by_name["Заметка"]["id"])] == "Моя заметка"
    card = db_session.get(Employee, employee)
    assert card is not None


def test_bound_identity_columns_are_read_only_in_row(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item, columns, table = make_table(client, dorm)
    by_name = {column["name"]: column for column in columns}
    employee = create_employee(client, phone="+7 900 374-00-02")
    row = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "employee_id": employee,
            "values": {},
        },
    )
    assert row.status_code == 201, row.text
    row_id = row.json()["row_id"]
    phone_id = by_name["Телефон"]["id"]

    # Скрытый системный столбец тоже недоступен для записи.
    hidden = client.put(f"{table}/rows/{row_id}/cells/{phone_id}", json={"value": "ЧУЖОЕ"})
    assert hidden.status_code == 409, hidden.text

    # После показа столбец остаётся read-only: значение приходит из карточки.
    assert client.post(f"{table}/columns/{phone_id}/restore").status_code == 200
    shown = client.put(f"{table}/rows/{row_id}/cells/{phone_id}", json={"value": "ЧУЖОЕ"})
    assert shown.status_code == 409, shown.text
    db_session.expire_all()
    stored = next(
        r
        for r in client.get(f"/api/dormitories/{dorm}/tabs/{item['id']}/rows").json()
        if r["id"] == row_id
    )
    assert stored["custom_values"][str(phone_id)] == "+7 900 374-00-02"

    # Обычный пользовательский столбец по-прежнему редактируется.
    note = client.put(
        f"{table}/rows/{row_id}/cells/{by_name['Заметка']['id']}", json={"value": "Правка"}
    )
    assert note.status_code == 200, note.text

    # Усыновлённый видимый столбец «ФИО» тоже read-only.
    adopted_tab = make_tab(client, dorm, "Усыновлённая")
    adopted_item, adopted_columns, adopted_table = make_table(
        client, dorm, [{"name": "ФИО", "kind": "text"}], tab_item=adopted_tab
    )
    adopted_by_name = {column["name"]: column for column in adopted_columns}
    adopted_row = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": adopted_item["table_key"],
            "employee_id": employee,
            "values": {},
        },
    )
    assert adopted_row.status_code == 201, adopted_row.text
    name_id = adopted_by_name["ФИО"]["id"]
    edited = client.put(
        f"{adopted_table}/rows/{adopted_row.json()['row_id']}/cells/{name_id}",
        json={"value": "Подмена"},
    )
    assert edited.status_code == 409, edited.text


def put_settings(
    client: TestClient,
    dorm: int,
    *,
    tables: list[dict[str, Any]] | None = None,
) -> Any:
    snapshot = client.get(f"/api/dormitories/{dorm}/settings").json()
    payload: dict[str, Any] = {"revision": snapshot["revision"]}
    if tables is not None:
        payload["tables"] = tables
    return client.put(f"/api/dormitories/{dorm}/settings", json=payload)


def test_settings_save_creates_system_columns_binding_and_fills_from_card(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item = make_tab(
        client,
        dorm,
        "Из настроек",
        options={"table_format": "list", "period_mode": "none", "data_source": "manual"},
    )
    assert item["table_created"] is False
    response = put_settings(
        client,
        dorm,
        tables=[
            {
                "key": item["table_key"],
                "columns": [{"name": "Заметка", "kind": "text", "options": [], "archived": False}],
            }
        ],
    )
    assert response.status_code == 200, response.text
    table = f"/api/dormitories/{dorm}/tables/{item['table_key']}"
    columns = client.get(table + "/columns").json()
    by_name = {column["name"]: column for column in columns}
    assert set(by_name) == {"Заметка", "Удалить"} | SYSTEM_NAMES
    for name in SYSTEM_NAMES:
        assert by_name[name]["kind"] == "text"
        assert by_name[name]["archived"] is True
    binding = client.get(f"{API}/bindings/{dorm}/{item['table_key']}").json()
    assert binding["fields"] == {
        "full_name": by_name["ФИО"]["id"],
        "personnel_number": by_name["Т/н"]["id"],
        "phone": by_name["Телефон"]["id"],
    }
    tabs = client.get(f"/api/dormitories/{dorm}/tabs").json()
    assert next(tab for tab in tabs if tab["id"] == item["id"])["table_created"] is True

    employee = create_employee(client)
    created = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "employee_id": employee,
            "values": {},
        },
    )
    assert created.status_code == 201, created.text
    db_session.expire_all()
    row = next(
        row
        for row in client.get(f"/api/dormitories/{dorm}/tabs/{item['id']}/rows").json()
        if row["id"] == created.json()["row_id"]
    )
    assert row["custom_values"][str(by_name["ФИО"]["id"])] == "Иванов Иван"
    assert row["custom_values"][str(by_name["Т/н"]["id"])] == "SYS-1"
    assert row["custom_values"][str(by_name["Телефон"]["id"])] == "+7 900 000-00-01"


def test_settings_save_adopts_collision_and_rejects_wrong_type(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    adopted = make_tab(
        client, dorm, "Усыновление", options={"table_format": "list", "period_mode": "none"}
    )
    response = put_settings(
        client,
        dorm,
        tables=[
            {
                "key": adopted["table_key"],
                "columns": [
                    {"name": "ф и о", "kind": "text", "options": [], "archived": False},
                    {"name": "Заметка", "kind": "text", "options": [], "archived": False},
                ],
            }
        ],
    )
    assert response.status_code == 200, response.text
    columns = client.get(f"/api/dormitories/{dorm}/tables/{adopted['table_key']}/columns").json()
    by_name = {column["name"]: column for column in columns}
    assert set(by_name) == {"ф и о", "Заметка", "Удалить", "Т/н", "Телефон"}
    assert by_name["ф и о"]["archived"] is False
    assert by_name["Т/н"]["archived"] is True and by_name["Телефон"]["archived"] is True
    binding = client.get(f"{API}/bindings/{dorm}/{adopted['table_key']}").json()
    assert binding["fields"] == {
        "full_name": by_name["ф и о"]["id"],
        "personnel_number": by_name["Т/н"]["id"],
        "phone": by_name["Телефон"]["id"],
    }

    bad = make_tab(
        client, dorm, "Плохой тип", options={"table_format": "list", "period_mode": "none"}
    )
    rejected = put_settings(
        client,
        dorm,
        tables=[
            {
                "key": bad["table_key"],
                "columns": [{"name": "ФИО", "kind": "number", "options": [], "archived": False}],
            }
        ],
    )
    assert rejected.status_code == 422
    assert "текстовым" in rejected.json()["detail"]
    db_session.expire_all()
    tabs = client.get(f"/api/dormitories/{dorm}/tabs").json()
    assert next(tab for tab in tabs if tab["id"] == bad["id"])["table_created"] is False
    assert (
        db_session.scalars(
            select(TableColumn).where(
                TableColumn.dormitory_id == dorm,
                TableColumn.table_key == bad["table_key"],
            )
        ).all()
        == []
    )
    assert (
        db_session.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == dorm,
                PersonnelBinding.table_key == bad["table_key"],
            )
        )
        is None
    )


def test_settings_save_keeps_period_calendar_and_arrival_plan_without_extra_systems(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    calendar = make_tab(
        client, dorm, "Календарь", options={"table_format": "calendar", "period_mode": "month"}
    )
    plan = make_tab(client, dorm, "План", options={"data_source": "arrival_plan"})
    period = make_tab(client, dorm, "Период", options={"period_mode": "month"})
    snapshot = client.get(f"/api/dormitories/{dorm}/settings").json()
    tables_payload = [
        {
            "key": key,
            "columns": [
                {field: column[field] for field in ("id", "name", "kind", "options", "archived")}
                for column in snapshot["tables"][key]
            ],
        }
        for key in (calendar["table_key"], plan["table_key"], period["table_key"])
    ]
    response = client.put(
        f"/api/dormitories/{dorm}/settings",
        json={"revision": snapshot["revision"], "tables": tables_payload},
    )
    assert response.status_code == 200, response.text
    calendar_columns = client.get(
        f"/api/dormitories/{dorm}/tables/{calendar['table_key']}/columns"
    ).json()
    assert [column["name"] for column in calendar_columns] == ["Показатель", "Удалить"]
    plan_columns = client.get(f"/api/dormitories/{dorm}/tables/{plan['table_key']}/columns").json()
    fields = client.get(f"/api/dormitories/{dorm}/arrival-fields").json()
    assert [column["name"] for column in plan_columns] == [field["label"] for field in fields]
    period_columns = client.get(
        f"/api/dormitories/{dorm}/tables/{period['table_key']}/columns"
    ).json()
    period_names = [column["name"] for column in period_columns]
    for name in SYSTEM_NAMES:
        assert period_names.count(name) == 1
    for item in (calendar, plan):
        db_session.expire_all()
        assert (
            db_session.scalar(
                select(PersonnelBinding).where(
                    PersonnelBinding.dormitory_id == dorm,
                    PersonnelBinding.table_key == item["table_key"],
                )
            )
            is None
        )
    period_binding = client.get(f"{API}/bindings/{dorm}/{period['table_key']}").json()
    assert set(period_binding["fields"]) == {"full_name", "personnel_number", "phone"}


def test_settings_save_uses_options_from_same_request_for_calendar(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item = make_tab(client, dorm, "Календарь из диалога")
    assert item["table_created"] is False
    snapshot = client.get(f"/api/dormitories/{dorm}/settings").json()
    response = client.put(
        f"/api/dormitories/{dorm}/settings",
        json={
            "revision": snapshot["revision"],
            "tabs": [
                {
                    "key": item["table_key"],
                    "name": item["name"],
                    "options": {"table_format": "calendar", "period_mode": "month"},
                }
            ],
            "tables": [
                {
                    "key": item["table_key"],
                    "columns": [
                        {"name": "Показатель", "kind": "text", "options": [], "archived": False}
                    ],
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    columns = client.get(f"/api/dormitories/{dorm}/tables/{item['table_key']}/columns").json()
    assert [column["name"] for column in columns] == ["Показатель", "Удалить"]
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == dorm,
                PersonnelBinding.table_key == item["table_key"],
            )
        )
        is None
    )
    tab = next(tab for tab in response.json()["tabs"] if tab["table_key"] == item["table_key"])
    assert tab["table_created"] is True
    assert tab["options"]["table_format"] == "calendar"
    assert tab["options"]["period_mode"] == "month"


def test_report_link_snapshot_restores_binding_for_new_table(
    client: TestClient, db_session: Session
) -> None:
    from app.models.report import ReportRow
    from app.table_data import restore_link, snapshot_link

    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item, columns, _table = make_table(client, dorm)
    by_name = {column["name"]: column for column in columns}
    report_row = ReportRow(
        dormitory_id=dorm,
        name="Связанный отчёт",
        position=1,
        link={
            "table_key": item["table_key"],
            "column_id": by_name["Заметка"]["id"],
            "operator": "not_empty",
            "value": None,
            "date_column_id": None,
        },
    )
    db_session.add(report_row)
    db_session.flush()
    snapshot = snapshot_link(db_session, report_row)
    assert snapshot and snapshot.get("binding")
    original = db_session.get(Dormitory, dorm)
    assert original is not None
    target = Dormitory(
        name="Копия отчёта",
        client_name="Клиент",
        organization_id=original.organization_id,
        created_by_id=original.created_by_id,
    )
    db_session.add(target)
    db_session.flush()
    mapping: dict[int, int] = {}
    sources: dict[str, int] = {}
    restored = restore_link(db_session, target.id, snapshot, mapping, sources)
    assert restored
    key = restored["table_key"]
    target_columns = db_session.scalars(
        select(TableColumn).where(
            TableColumn.dormitory_id == target.id, TableColumn.table_key == key
        )
    ).all()
    target_by_name = {column.name: column.id for column in target_columns}
    binding = db_session.scalar(
        select(PersonnelBinding).where(
            PersonnelBinding.dormitory_id == target.id, PersonnelBinding.table_key == key
        )
    )
    assert binding is not None
    assert binding.fields == {
        "full_name": target_by_name["ФИО"],
        "personnel_number": target_by_name["Т/н"],
        "phone": target_by_name["Телефон"],
    }
    db_session.commit()
