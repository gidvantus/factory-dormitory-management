"""Соответствия по идентификаторам применяются во всех действиях переноса."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.resident import Resident
from app.models.table_column import TableColumn
from tests.conftest import sign_in
from tests.test_inflow_actions import column
from tests.test_reports import create_dormitory


@pytest.mark.parametrize(
    ("source", "target", "action"),
    [
        ("residents", "outflow", "outflow"),
        ("residents", "advance", "payments/advance"),
        ("residents", "settlement", "payments/settlement"),
        ("residents", "residents", "transfer"),
        ("inflow", "residents", "settle"),
        ("inflow", "outflow", "outflow"),
    ],
)
def test_saved_mapping_copies_renamed_name(
    client: TestClient, db_session: Session, source: str, target: str, action: str
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    destination = create_dormitory(client, "Новое общежитие") if action == "transfer" else dorm
    url = f"/api/dormitories/{dorm}"
    source_columns = f"{url}/tables/{source}/columns"
    target_columns = f"/api/dormitories/{destination}/tables/{target}/columns"
    source_id = next(
        col["id"] for col in client.get(source_columns).json() if col["builtin_key"] == "full_name"
    )
    target_id = next(
        col["id"] for col in client.get(target_columns).json() if col["builtin_key"] == "full_name"
    )
    assert (
        client.patch(
            f"{source_columns}/{source_id}", json={"name": "Фамилия Имя Отчество", "kind": "text"}
        ).status_code
        == 200
    )
    name = "Иванов Иван Иванович"
    employee = client.post(
        "/api/personnel/employees",
        json={"full_name": name, "personnel_number": f"TR-{source}-{target}-{action}"[:40]},
    )
    assert employee.status_code == 201, employee.text
    created = client.post(
        "/api/personnel/rows",
        json={
            "dormitory_id": dorm,
            "table_key": source,
            "employee_id": employee.json()["employee_id"],
            "values": {"full_name": name},
        },
    )
    assert created.status_code == 201, created.text
    row = created.json()["row_id"]

    movement = f"{url}/{source}/{row}/{action}"
    mapping_url = f"{url}/settings/transfer-columns?source={source}&target={target}"
    body = {}
    if action == "transfer":
        mapping_url += f"&target_dormitory_id={destination}"
        body = {"target_dormitory_id": destination, "month": "2026-11-01"}
    payment = action.startswith("payments/")
    initial = client.post(
        movement if payment else movement + "/preview",
        json={"check_columns": True} if payment else body,
    )
    assert initial.status_code == 200, initial.text
    choice = next(
        item for item in initial.json()["column_choices"] if item["source"]["id"] == source_id
    )
    assert {"id": target_id, "name": "ФИО"} in choice["targets"]
    assert (
        client.put(mapping_url, json={"mappings": {str(source_id): source_id}}).status_code == 422
    )
    assert (
        client.put(mapping_url, json={"mappings": {str(source_id): target_id}}).status_code == 204
    )
    assert (
        client.patch(
            f"{target_columns}/{target_id}", json={"name": "Полное имя", "kind": "text"}
        ).status_code
        == 200
    )
    settings = client.get(mapping_url).json()
    assert (
        next(item for item in settings if item["source"]["id"] == source_id)["target_id"]
        == target_id
    )

    if payment:
        latest = client.post(movement, json={"preview_only": True})
        assert latest.status_code == 200, latest.text
        assert latest.json() == {"column_choices": [], "can_continue": True}
        assert db_session.scalar(select(PaymentEntry.id)) is None
        written = client.post(movement, json={"check_columns": True})
        assert written.status_code == 201, written.text
        assert written.json()["payment"]["full_name"] == name
    else:
        latest = client.post(movement + "/preview", json=body)
        assert latest.status_code == 200, latest.text
        assert not any(
            item["source"]["id"] == source_id for item in latest.json()["column_choices"]
        )
        confirmation = {**body, "preview_token": latest.json()["preview_token"]}
        if source == "residents":
            confirmation["confirm_loss"] = True
        if action == "transfer":
            confirmation.update(reason="Перевод", departure_date="2026-11-24")
        elif action == "outflow" and source == "inflow":
            confirmation.update(reason="Не заехал", departure_date="2026-11-24")
        written = client.post(movement, json=confirmation)
        assert written.status_code == (200 if action == "transfer" else 201), written.text
        if action == "transfer":
            draft = db_session.get(PersonnelInflow, written.json()["inflow_id"])
            assert draft is not None and draft.full_name == name
            assert draft.resident_values["columns"][str(target_id)] == {
                "kind": "text",
                "value": name,
            }
        elif source == "inflow":
            db_session.expire_all()
            model = Resident if target == "residents" else PersonnelOutflow
            result = db_session.get(model, written.json()["row_id"])
            assert isinstance(result, (Resident, PersonnelOutflow)) and result.full_name == name
        else:
            assert written.json()["full_name"] == name

    assert client.put(mapping_url, json={"mappings": {str(source_id): None}}).status_code == 204
    cleared = client.get(mapping_url).json()
    assert next(item for item in cleared if item["source"]["id"] == source_id)["target_id"] is None


@pytest.mark.parametrize("target", ["advance", "settlement"])
def test_payment_asks_for_a_choice_when_two_targets_match(
    client: TestClient, db_session: Session, target: str
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    base = f"/api/dormitories/{dorm}"
    source = column(client, dorm, "residents", "Личный комментарий", "text")
    preferred = column(client, dorm, target, "Личный комментарий", "text")
    duplicate = column(client, dorm, target, "Комментарий прежней версии", "text")
    legacy_column = db_session.get(TableColumn, duplicate["id"])
    assert legacy_column is not None
    legacy_column.name = "Личный  комментарий"
    db_session.commit()

    row_id = client.post(f"{base}/residents").json()["id"]
    value = "Передать в бухгалтерию"
    saved_value = client.put(
        f"{base}/tables/residents/rows/{row_id}/cells/{source['id']}", json={"value": value}
    )
    assert saved_value.status_code == 200, saved_value.text

    action = f"{base}/residents/{row_id}/payments/{target}"
    preview = client.post(action, json={"check_columns": True})
    assert preview.status_code == 200, preview.text
    assert not preview.json()["can_continue"]
    choice = next(
        item for item in preview.json()["column_choices"] if item["source"]["id"] == source["id"]
    )
    assert {preferred["id"], duplicate["id"]} <= {item["id"] for item in choice["targets"]}
    saved_mapping = client.put(
        f"{base}/settings/transfer-columns?source=residents&target={target}",
        json={"mappings": {str(source["id"]): preferred["id"]}},
    )
    assert saved_mapping.status_code == 204, saved_mapping.text
    result = client.post(action, json={"check_columns": True})
    assert result.status_code == 201, result.text
    assert result.json()["payment"]["custom_values"] == {str(preferred["id"]): value}
