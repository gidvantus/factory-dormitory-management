"""Настройки источников карточки изолированы по организации и таблице."""

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from tests.conftest import login, sign_in
from tests.test_inflow_actions import column
from tests.test_reports import create_dormitory

PATH = "/api/personnel/card-columns"


def catalog_table(client: TestClient, dormitory_id: int, key: str) -> dict[str, Any]:
    response = client.get(PATH)
    assert response.status_code == 200, response.text
    tables = next(
        item["tables"] for item in response.json()["dormitories"] if item["id"] == dormitory_id
    )
    return next(table for table in tables if table["key"] == key)


def test_card_columns_keep_stable_ids_and_independent_transfer_routes(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dormitory_id = create_dormitory(client)
    existing_route = f"inflow:residents:{dormitory_id}"
    dormitory = db_session.get(Dormitory, dormitory_id)
    assert dormitory is not None
    dormitory.transfer_column_mappings = {existing_route: {"1": 2}}
    db_session.commit()
    number = column(client, dormitory_id, "inflow", "Номер сотрудника", "number")
    fields = {"personnel_number": number["id"]}
    mapping = {"dormitory_id": dormitory_id, "table_key": "inflow", "fields": fields}
    response = client.put(PATH, json={"mappings": [mapping]})
    assert response.status_code == 200, response.text
    assert response.json() == {"updated_cards": 0}

    renamed = client.patch(
        f"/api/dormitories/{dormitory_id}/tables/inflow/columns/{number['id']}",
        json={"name": "Табельный № клиента", "kind": "number"},
    )
    assert renamed.status_code == 200, renamed.text
    table = catalog_table(client, dormitory_id, "inflow")
    assert table["fields"] == fields
    assert {"id": number["id"], "name": "Табельный № клиента", "kind": "number"} in table["columns"]
    assert catalog_table(client, dormitory_id, "residents")["fields"] == {}

    archived = client.delete(
        f"/api/dormitories/{dormitory_id}/tables/inflow/columns/{number['id']}"
    )
    assert archived.status_code == 204, archived.text
    phone = column(client, dormitory_id, "inflow", "Мобильный", "text")
    new_fields = {**fields, "phone": phone["id"]}
    saved = client.put(PATH, json={"mappings": [{**mapping, "fields": new_fields}]})
    assert saved.status_code == 200, saved.text
    table = catalog_table(client, dormitory_id, "inflow")
    assert table["fields"] == new_fields
    assert all(item["id"] != number["id"] for item in table["columns"])

    cleared = client.put(PATH, json={"mappings": [{**mapping, "fields": {}}]})
    assert cleared.status_code == 200, cleared.text
    assert catalog_table(client, dormitory_id, "inflow")["fields"] == {}
    db_session.refresh(dormitory)
    assert dormitory.transfer_column_mappings == {existing_route: {"1": 2}}


def test_card_columns_reject_foreign_tables_and_incompatible_mappings(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    local = create_dormitory(client)
    number = column(client, local, "residents", "Мой номер", "number")["id"]
    sign_in(client, db_session, email="other-card-columns@example.com")
    foreign = create_dormitory(client, "Другое общежитие")
    foreign_number = column(client, foreign, "residents", "Чужой номер", "number")["id"]
    assert login(client, owner.email).status_code == 200
    catalog = client.get(PATH)
    assert catalog.status_code == 200, catalog.text
    assert [item["id"] for item in catalog.json()["dormitories"]] == [local]

    def save(dormitory_id: int, table_key: str, fields: dict[str, int]) -> int:
        return client.put(
            PATH,
            json={
                "mappings": [
                    {"dormitory_id": dormitory_id, "table_key": table_key, "fields": fields}
                ]
            },
        ).status_code

    assert save(foreign, "residents", {"personnel_number": foreign_number}) == 404
    assert save(local, "residents", {"personnel_number": foreign_number}) == 422
    assert save(local, "inflow", {"personnel_number": number}) == 422
    assert save(local, "residents", {"full_name": number}) == 422
    assert save(local, "residents", {"personnel_number": number, "phone": number}) == 422
    assert catalog_table(client, local, "residents")["fields"] == {}
