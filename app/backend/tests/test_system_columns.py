"""Скрытие столбцов и постоянные системные поля жителей, притока и оттока (#349)."""

from io import BytesIO
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.models.resident import Resident
from app.models.table_column import TableColumn
from tests.conftest import sign_in
from tests.test_reports import create_dormitory

TABLES = ("residents", "inflow", "outflow")
SYSTEM_KEYS = {
    "residents": ("personnel_number", "full_name", "phone"),
    "inflow": ("personnel_number", "full_name"),
    "outflow": ("personnel_number", "full_name"),
}


def setup(client: TestClient, db: Session) -> tuple[int, dict[str, str]]:
    sign_in(client, db)
    dormitory_id = create_dormitory(client)
    bases = {table: f"/api/dormitories/{dormitory_id}/tables/{table}" for table in TABLES}
    return dormitory_id, bases


def columns(client: TestClient, base: str) -> list[dict[str, Any]]:
    response = client.get(f"{base}/columns")
    assert response.status_code == 200, response.text
    return response.json()


def test_standard_tables_always_have_identity_columns(
    client: TestClient, db_session: Session
) -> None:
    _dorm, bases = setup(client, db_session)
    for table in TABLES:
        items = columns(client, bases[table])
        names = {item["name"] for item in items}
        assert "Т/н" in names and "ФИО" in names
        # У жителей телефон — поле модели, у притока и оттока — обычный столбец
        # «Телефон», который хранится в дополнительных значениях записи.
        assert ("Номер телефона" in names) if table == "residents" else ("Телефон" in names)
        present = {item["builtin_key"] for item in items}
        assert set(SYSTEM_KEYS[table]) <= present


def test_hidden_system_column_keeps_value_and_is_not_recreated(
    client: TestClient, db_session: Session
) -> None:
    dormitory_id, bases = setup(client, db_session)
    row = client.post(f"/api/dormitories/{dormitory_id}/residents").json()
    phone = next(
        item for item in columns(client, bases["residents"]) if item["builtin_key"] == "phone"
    )
    value = "+7 (900) 123-45-67"
    assert (
        client.patch(
            f"/api/dormitories/{dormitory_id}/residents/{row['id']}?month=2026-10-01",
            json={"phone": value},
        ).status_code
        == 200
    )

    assert client.delete(f"{bases['residents']}/columns/{phone['id']}").status_code == 204
    hidden = columns(client, bases["residents"])
    assert [item["id"] for item in hidden if item["builtin_key"] == "phone"] == [phone["id"]]
    assert next(item for item in hidden if item["id"] == phone["id"])["archived"]

    # Повторное открытие таблицы не создаёт второй столбец и не показывает скрытый.
    again = columns(client, bases["residents"])
    assert len([item for item in again if item["builtin_key"] == "phone"]) == 1
    assert next(item for item in again if item["id"] == phone["id"])["archived"]

    db_session.expire_all()
    stored = db_session.get(Resident, row["id"])
    assert stored is not None and stored.phone == value

    restored = client.post(f"{bases['residents']}/columns/{phone['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["archived"] is False
    assert (
        next(
            item for item in columns(client, bases["residents"]) if item["builtin_key"] == "phone"
        )["id"]
        == phone["id"]
    )
    db_session.expire_all()
    stored = db_session.get(Resident, row["id"])
    assert stored is not None and stored.phone == value


def test_absent_system_columns_are_restored_with_kind_and_key(
    client: TestClient, db_session: Session
) -> None:
    dormitory_id, bases = setup(client, db_session)
    for table in TABLES:
        assert columns(client, bases[table])  # столбцы созданы при открытии
    db_session.query(TableColumn).filter(
        TableColumn.dormitory_id == dormitory_id,
        TableColumn.builtin_key.in_([key for keys in SYSTEM_KEYS.values() for key in keys]),
    ).delete(synchronize_session=False)
    db_session.query(TableColumn).filter(
        TableColumn.dormitory_id == dormitory_id,
        TableColumn.table_key.in_(("inflow", "outflow")),
        TableColumn.name == "Телефон",
    ).delete(synchronize_session=False)
    db_session.commit()

    for table in TABLES:
        items = columns(client, bases[table])
        present = {item["builtin_key"]: item for item in items if item["builtin_key"]}
        for key in SYSTEM_KEYS[table]:
            assert present[key]["kind"] == "text"
            assert not present[key]["archived"]
        if table != "residents":
            phone = next(item for item in items if item["name"] == "Телефон")
            assert phone["builtin_key"] is None
            assert phone["kind"] == "text"
            assert not phone["archived"]


def test_system_named_phone_rejects_rename_and_kind_change(
    client: TestClient, db_session: Session
) -> None:
    _dorm, bases = setup(client, db_session)
    for table in ("inflow", "outflow"):
        phone = next(item for item in columns(client, bases[table]) if item["name"] == "Телефон")
        renamed = client.patch(
            f"{bases[table]}/columns/{phone['id']}", json={"name": "Мобильный", "kind": "text"}
        )
        assert renamed.status_code == 409, renamed.text
        assert "нельзя переименовать" in renamed.json()["detail"]

        retyped = client.patch(
            f"{bases[table]}/columns/{phone['id']}", json={"name": "Телефон", "kind": "number"}
        )
        assert retyped.status_code == 409, retyped.text
        assert "изменить нельзя" in retyped.json()["detail"]

        again = columns(client, bases[table])
        assert [item["id"] for item in again if item["name"] == "Телефон"] == [phone["id"]]
        assert next(item for item in again if item["id"] == phone["id"])["kind"] == "text"


def test_export_skips_hidden_system_column(client: TestClient, db_session: Session) -> None:
    dormitory_id, bases = setup(client, db_session)
    phone = next(
        item for item in columns(client, bases["residents"]) if item["builtin_key"] == "phone"
    )
    assert client.delete(f"{bases['residents']}/columns/{phone['id']}").status_code == 204

    response = client.get(f"/api/dormitories/{dormitory_id}/data-transfer/residents/export")
    assert response.status_code == 200, response.text
    workbook = load_workbook(BytesIO(response.content), data_only=False)
    headers = list(next(workbook["Данные"].iter_rows(values_only=True)))
    workbook.close()
    assert "ФИО" in headers and "Т/н" in headers
    assert "Номер телефона" not in headers

    for table in ("inflow", "outflow"):
        phone_column = next(
            item for item in columns(client, bases[table]) if item["name"] == "Телефон"
        )
        assert client.delete(f"{bases[table]}/columns/{phone_column['id']}").status_code == 204
        exported = client.get(f"/api/dormitories/{dormitory_id}/data-transfer/{table}/export")
        assert exported.status_code == 200, exported.text
        workbook = load_workbook(BytesIO(exported.content), data_only=False)
        headers = list(next(workbook["Данные"].iter_rows(values_only=True)))
        workbook.close()
        assert "ФИО" in headers and "Т/н" in headers
        assert "Телефон" not in headers
