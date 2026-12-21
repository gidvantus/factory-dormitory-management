"""Автоматические столбцы предприезда в общежитиях."""

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.arrival_columns import ensure_arrival_columns
from app.models.custom_tab import CustomTab
from app.models.dormitory import Dormitory
from app.models.table_column import TableColumn
from tests.conftest import sign_in
from tests.test_arrival_fields import API, body, config, save_config
from tests.test_custom_tab_options import configure, create
from tests.test_reports import create_dormitory


def test_empty_manual_tab_follows_plan_fields_and_keeps_stable_ids(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    base = f"/api/dormitories/{dorm}"
    tab = create(client, dorm, period_mode="month")
    tab = configure(client, dorm, tab, data_source="arrival_plan")
    assert tab["table_created"]
    table = f"{base}/tables/{tab['table_key']}/columns"
    columns = [c for c in client.get(table).json() if not c["archived"]]
    definitions = client.get(base + "/arrival-fields").json()
    assert [c["name"] for c in columns] == [f["label"] for f in definitions]
    assert [c["name"] for c in columns[:4]] == ["Дата заезда", "ФИО", "Т/н", "Номер телефона"]
    assert [c["name"] for c in columns[-2:]] == ["Менеджер", "Статус"]
    ids = {source: key for key, source in tab["options"]["arrival_columns"].items()}
    assert set(ids) == {f["id"] for f in definitions}
    settings = config(client)
    settings["display"]["namesInForm"] = False
    for field in settings["fields"]:
        if field["id"] == "shifts":
            field["label"] = "Смены в заезде"
        if field.get("employeeField") == "phone":
            field["inForm"] = False
    assert save_config(client, settings).status_code == 200
    snapshot = client.get(base + "/settings").json()
    updated = next(t for t in snapshot["tabs"] if t["id"] == tab["id"])
    fields = updated["options"]["arrival_columns"]
    assert fields[ids["person:shifts"]] == "person:shifts"
    assert "full_name" not in fields.values() and "person:phone" not in fields.values()
    visible = [c["name"] for c in snapshot["tables"][tab["table_key"]] if not c["archived"]]
    assert "Смены в заезде" in visible
    assert "ФИО" not in visible and "Номер телефона" not in visible

    settings = config(client)
    settings["display"]["namesInForm"] = True
    for field in settings["fields"]:
        if field.get("employeeField") == "phone":
            field["inForm"] = True
    assert save_config(client, settings).status_code == 200
    current = client.get(table).json()
    assert [c["id"] for c in current if not c["archived"]] == [c["id"] for c in columns]
    assert client.delete(f"{table}/{ids['full_name']}").status_code == 409
    configure(client, dorm, tab, data_source="manual", period_mode="none")
    linked = configure(client, dorm, tab, data_source="arrival_plan")
    assert linked["options"]["arrival_columns"] == tab["options"]["arrival_columns"]
    assert len(client.get(table).json()) == len(current)


@pytest.mark.parametrize("endpoint", ["tabs", "settings"])
def test_old_tab_updates_on_first_open_only_and_only_for_its_dormitory(
    client: TestClient, db_session: Session, endpoint: str
) -> None:
    sign_in(client, db_session)
    first = create_dormitory(client)
    second = create_dormitory(client, "Второй")
    legacy = CustomTab(dormitory_id=first, name="Предприезд", table_created=True)
    other = CustomTab(
        dormitory_id=second,
        name="Предприезд",
        table_created=True,
        options={"data_source": "arrival_plan"},
    )
    db_session.add_all([legacy, other])
    db_session.flush()
    column = TableColumn(
        dormitory_id=first, table_key=legacy.table_key, name="Дата", kind="date", position=0
    )
    db_session.add(column)
    db_session.flush()
    legacy.options = {"data_source": "arrival_plan", "arrival_columns": {str(column.id): "date"}}
    db_session.commit()
    url = f"/api/dormitories/{first}/{endpoint}"
    result = client.get(url).json()
    if endpoint == "settings":
        # Настройки можно открыть напрямую, не загружая предварительно список вкладок.
        original = next(t for t in result["tabs"] if t["id"] == legacy.id)
        settings = {
            "key": legacy.table_key,
            "name": legacy.name,
            "options": {**original["options"], "period_mode": "month"},
        }
        response = client.put(url, json={"revision": result["revision"], "tabs": [settings]})
        assert response.status_code == 200, response.text
        tabs = response.json()["tabs"]
        updated = next(t for t in tabs if t["id"] == legacy.id)
        assert updated["options"]["period_mode"] == "month"
        assert updated["options"]["arrival_columns"] == original["options"]["arrival_columns"]
    else:
        tabs = result
    saved = next(t["options"] for t in tabs if t["id"] == legacy.id)
    mapping = saved["arrival_columns"]
    assert mapping[str(column.id)] == "date" and column.name == "Дата заезда"
    assert {"full_name", "person:shifts", "manager", "status"} <= set(mapping.values())
    assert "arrival_schema_revision" not in other.options
    dorm = db_session.get(Dormitory, first)
    assert dorm is not None
    assert not ensure_arrival_columns(db_session, [legacy, other], dorm)
    assert not db_session.dirty
    assert not db_session.new
    saved = db_session.scalars(select(TableColumn).where(TableColumn.table_key == legacy.table_key))
    assert len(mapping) == len(list(saved))


def test_plan_fields_are_sortable_and_exported_from_current_values(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    dorm = create_dormitory(client)
    base = f"/api/dormitories/{dorm}"
    tab = create(client, dorm, data_source="arrival_plan", period_mode="month")
    ids = {source: key for key, source in tab["options"]["arrival_columns"].items()}
    payload = body(dorm)
    payload["custom_values"]["transport"] = "Автобус"
    payload["people"][0]["custom_values"]["shifts"] = "9"
    plan = client.post(API, json=payload).json()
    query = "?from=2026-10-01&to=2026-10-31"
    url = f"{base}/tabs/{tab['id']}/arrival-rows{query}"
    response = client.get(f"{url}&page=1&sort_column={ids['person:shifts']}&direction=descending")
    assert response.status_code == 200, response.text
    first, second = response.json()["rows"]
    assert first["plan_id"] == plan["id"] and first["person_id"] == plan["people"][1]["id"]
    assert first["revision"] == plan["revision"] and first["status"] == "expected"
    assert first["has_name"] and not second["has_name"]
    values = first["custom_values"]
    assert values[ids["manager"]] == user.full_name
    assert values[ids["arrival:transport"]] == "Автобус"
    assert values[ids["arrival:transfer"]] is False
    assert values[ids["arrival:comment"]] == payload["custom_values"]["comment"]
    assert values[ids["person:shifts"]] == "30"
    response = client.get(f"{base}/data-transfer/{tab['table_key']}/export{query}")
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.content)).active
    assert sheet is not None
    header, row, _ = list(sheet.values)
    exported = dict(zip(header, row, strict=True))
    assert exported["Транспорт"] == "Автобус"
    assert exported["Трансфер заказан"] == "Нет"
    assert exported["Статус"] == "Ожидается"
    assert exported["Менеджер"] == user.full_name
