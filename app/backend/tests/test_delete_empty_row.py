from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.payment import PaymentEntry
from app.models.resident import Resident
from tests.conftest import sign_in
from tests.test_custom_tab_options import create
from tests.test_reports import create_dormitory


def enable(client: TestClient, base: str, table: str) -> None:
    settings = client.get(base + "/settings").json()
    response = client.put(
        base + "/settings",
        json={"revision": settings["revision"], "standard_delete_empty_row": {table: True}},
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("table", "path"),
    [
        ("residents", "/residents"),
        ("inflow", "/inflow"),
        ("outflow", "/outflow"),
        ("advance", "/payments/advance"),
        ("settlement", "/payments/settlement"),
        ("archive", "/tables/archive/rows"),
    ],
)
def test_delete_empty_standard_row_requires_enabled_setting(
    client: TestClient, db_session: Session, table: str, path: str
) -> None:
    sign_in(client, db_session)
    base = f"/api/dormitories/{create_dormitory(client)}"
    created = client.post(base + path)
    assert created.status_code == 201, created.text
    url = f"{base}/tables/{table}/rows/{created.json()['id']}/empty"

    assert client.delete(url).status_code == 409
    enable(client, base, table)
    assert client.delete(url).status_code == 204
    assert client.delete(url).status_code == 404


@pytest.mark.parametrize("value", [0, False])
def test_empty_delete_checks_hidden_values_and_linked_residents(
    client: TestClient, db_session: Session, value: Any
) -> None:
    sign_in(client, db_session)
    dormitory = create_dormitory(client)
    base = f"/api/dormitories/{dormitory}"
    enable(client, base, "residents")
    column = client.post(
        base + "/tables/residents/columns",
        json={"name": "Дополнительное поле", "kind": "checkbox" if value is False else "number"},
    ).json()
    row = Resident(dormitory_id=dormitory, custom_values={str(column["id"]): value})
    linked = Resident(dormitory_id=dormitory)
    db_session.add_all([row, linked])
    db_session.flush()
    db_session.add(
        PaymentEntry(dormitory_id=dormitory, kind="advance", source_resident_id=linked.id)
    )
    db_session.commit()
    assert client.delete(f"{base}/tables/residents/columns/{column['id']}").status_code == 204

    for row_id in (row.id, linked.id):
        response = client.delete(f"{base}/tables/residents/rows/{row_id}/empty")
        assert response.status_code == 409, response.text
        db_session.expire_all()
        assert db_session.get(Resident, row_id) is not None


def test_delete_empty_calendar_row_checks_all_days_independently_of_regular_actions(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dormitory = create_dormitory(client)
    tab = create(
        client,
        dormitory,
        table_format="calendar",
        period_mode="month",
        delete_empty_row=True,
        row_actions=False,
    )
    base = f"/api/dormitories/{dormitory}"
    rows = f"{base}/tabs/{tab['id']}/rows"
    created = client.post(rows)
    assert created.status_code == 201, created.text
    row_id = created.json()["id"]
    day = f"{rows}/{row_id}/days/2027-01-15"
    url = f"{base}/tables/{tab['table_key']}/rows/{row_id}/empty"
    assert client.put(day, json={"value": "0"}).status_code == 200
    assert client.delete(url).status_code == 409
    assert client.put(day, json={"value": ""}).status_code == 200
    assert client.delete(f"{rows}/{row_id}").status_code == 409
    assert client.delete(url).status_code == 204
