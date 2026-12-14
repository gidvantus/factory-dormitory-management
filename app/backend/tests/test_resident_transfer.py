"""Предварительное сравнение, подтверждение потерь и атомарный перевод."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import EmployeeEvent
from app.models.resident import Resident
from tests.test_reports import create_dormitory
from tests.test_resident_payments import cell, column, setup


def preview(client: TestClient, source: int, resident: int, target: int) -> dict[str, Any]:
    response = client.post(
        f"/api/dormitories/{source}/residents/{resident}/transfer/preview",
        json={"target_dormitory_id": target, "month": "2026-10-01"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def payload(target: int, plan: dict[str, Any], confirm: bool = False) -> dict[str, Any]:
    return {
        "target_dormitory_id": target,
        "month": "2026-10-01",
        "preview_token": plan["preview_token"],
        "confirm_loss": confirm,
        "reason": "Перевод",
        "departure_date": "2026-10-15",
    }


def test_transfer_copies_fields_and_creates_pending_inflow_and_source_outflow(
    client: TestClient, db_session: Session
) -> None:
    source, resident = setup(client, db_session)
    original = db_session.get(Resident, resident)
    assert original is not None
    employee_id = original.employee_id
    target = create_dormitory(client, "Новое")
    custom_values: dict[str, Any] = {}
    for kind, value in [
        ("text", "Примечание"),
        ("number", "12.5"),
        ("date", "2026-10-15"),
        ("checkbox", False),
        ("select", "Есть"),
    ]:
        source_col = column(client, source, "residents", f"Данные {kind}", kind)
        target_col = column(client, target, "residents", f"данные {kind}", kind)
        if kind == "select":
            value = source_col["options"][0]["id"]
            custom_values[str(target_col["id"])] = target_col["options"][0]["id"]
        else:
            custom_values[str(target_col["id"])] = value
        cell(client, source, resident, source_col, value)
    for kind in ("advance", "settlement"):
        assert (
            client.post(
                f"/api/dormitories/{source}/residents/{resident}/payments/{kind}"
            ).status_code
            == 201
        )
    # Ручная выплата по карточке относится к исходному общежитию, а выплата
    # по другому проживанию этой же карточки и запись в принимающем остаются.
    another_residence = Resident(dormitory_id=source, employee_id=employee_id)
    db_session.add(another_residence)
    db_session.flush()
    preserved = (
        PaymentEntry(dormitory_id=target, kind="advance", employee_id=employee_id),
        PaymentEntry(
            dormitory_id=source,
            kind="advance",
            employee_id=employee_id,
            source_resident_id=another_residence.id,
        ),
    )
    db_session.add_all(
        [*preserved, PaymentEntry(dormitory_id=source, kind="advance", employee_id=employee_id)]
    )
    db_session.commit()
    preserved_ids = {row.id for row in preserved}
    plan = preview(client, source, resident, target)
    assert not plan["warnings"] and not plan["empty_columns"]
    assert plan["outflow"]["payments_to_delete"] == {"advance": 2, "settlement": 1}
    assert client.get(f"/api/dormitories/{source}/residents?month=2026-10-01").json()["residents"]
    assert not client.get(f"/api/dormitories/{target}/residents?month=2026-10-01").json()[
        "residents"
    ]
    url = f"/api/dormitories/{source}/residents/{resident}/transfer"
    assert client.post(url, json=payload(target, plan)).status_code == 409
    invalid = {**payload(target, plan, True), "reason": "   "}
    assert client.post(url, json=invalid).status_code == 422
    response = client.post(url, json=payload(target, plan, True))
    assert response.status_code == 200, response.text
    ids = response.json()
    assert set(ids) == {"outflow_id", "inflow_id"}
    inflow = db_session.get(PersonnelInflow, ids["inflow_id"])
    outflow = db_session.get(PersonnelOutflow, ids["outflow_id"])
    assert inflow is not None and outflow is not None
    assert inflow.employee_id == outflow.employee_id == employee_id
    assert inflow.dormitory_id == target and outflow.dormitory_id == source
    assert inflow.full_name == outflow.full_name == "Иванов Иван"
    assert inflow.personnel_number == outflow.personnel_number == "123"
    assert inflow.settlement_date is None and inflow.processed_as is None
    assert outflow.reason == "Перевод" and str(outflow.departure_date) == "2026-10-15"
    assert outflow.evicted_at is None
    assert inflow.resident_values["transfer"] == {
        "source_dormitory_id": source,
        "source_resident_id": resident,
        "source_outflow_id": outflow.id,
        "departure_date": "2026-10-15",
    }
    assert inflow.resident_values["month"] == "2026-10-01"
    assert {
        col_id: inflow.resident_values["columns"][col_id]["value"] for col_id in custom_values
    } == custom_values
    remaining = client.get(f"/api/dormitories/{source}/residents?month=2026-10-01").json()
    assert [row["id"] for row in remaining["residents"]] == [another_residence.id]
    assert not client.get(f"/api/dormitories/{target}/residents?month=2026-10-01").json()[
        "residents"
    ]
    assert set(db_session.scalars(select(PaymentEntry.id))) == preserved_ids
    closure = db_session.scalar(
        select(EmployeeEvent).where(
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.source_id == resident,
            EmployeeEvent.kind == "outflow",
        )
    )
    assert closure is not None and str(closure.happened_on) == "2026-10-15"
    assert closure.snapshot["transfer_inflow_id"] == inflow.id
    assert closure.snapshot["departure_inclusive"] is True
    assert client.post(url, json=payload(target, plan, True)).status_code == 404
    assert len(list(db_session.scalars(select(PersonnelInflow)))) == 1
    assert len(list(db_session.scalars(select(PersonnelOutflow)))) == 1
    outflow_url = f"/api/dormitories/{source}/outflow"
    manual = client.post(outflow_url)
    assert manual.status_code == 201, manual.text
    for query in ("", "&page=1"):
        listed = client.get(f"{outflow_url}?from=2026-10-01&to=2026-10-31{query}")
        assert listed.status_code == 200, listed.text
        rows = listed.json()["rows"] if query else listed.json()
        assert {row["id"]: row["is_transfer_departure"] for row in rows} == {
            outflow.id: True,
            manual.json()["id"]: False,
        }


def test_missing_deleted_and_mismatched_fields_require_confirmation(
    client: TestClient, db_session: Session
) -> None:
    source, resident = setup(client, db_session)
    target = create_dormitory(client, "Новое")
    targets = client.get(f"/api/dormitories/{target}/tables/residents/columns").json()
    number = next(col for col in targets if col["builtin_key"] == "personnel_number")
    assert (
        client.delete(
            f"/api/dormitories/{target}/tables/residents/columns/{number['id']}"
        ).status_code
        == 204
    )
    source_col = column(client, source, "residents", "Комментарий", "text")
    target_col = column(client, target, "residents", "Комментарий", "number")
    cell(client, source, resident, source_col, "Текст")
    hidden = column(client, source, "residents", "Скрытые данные", "text")
    cell(client, source, resident, hidden, "История")
    assert (
        client.delete(
            f"/api/dormitories/{source}/tables/residents/columns/{hidden['id']}"
        ).status_code
        == 204
    )
    plan = preview(client, source, resident, target)
    assert {warning["column"] for warning in plan["warnings"]} == {
        "Т/н",
        "Комментарий",
        "Скрытые данные",
    }
    url = f"/api/dormitories/{source}/residents/{resident}/transfer"
    assert client.post(url, json=payload(target, plan)).status_code == 409
    original = client.get(f"/api/dormitories/{source}/residents?month=2026-10-01").json()[
        "residents"
    ][0]
    assert original["personnel_number"] == "123"
    assert original["custom_values"][str(source_col["id"])] == "Текст"
    result = client.post(url, json=payload(target, plan, True))
    assert result.status_code == 200, result.text
    inflow = db_session.get(PersonnelInflow, result.json()["inflow_id"])
    assert inflow is not None and inflow.full_name == "Иванов Иван"
    assert str(number["id"]) not in inflow.resident_values["columns"]
    assert str(target_col["id"]) not in inflow.resident_values["columns"]


@pytest.mark.parametrize(
    "change", ["source_value", "source_column", "target_column", "target_archive", "payment"]
)
def test_changes_after_preview_do_not_move_or_lose_the_source(
    client: TestClient, db_session: Session, change: str
) -> None:
    source, resident = setup(client, db_session)
    target = create_dormitory(client, "Новое")
    plan = preview(client, source, resident, target)
    if change == "source_value":
        assert (
            client.patch(
                f"/api/dormitories/{source}/residents/{resident}?month=2026-10-01",
                json={"full_name": "Изменённый человек"},
            ).status_code
            == 200
        )
    elif change == "target_archive":
        assert (
            client.patch(f"/api/dormitories/{target}", json={"is_archived": True}).status_code
            == 200
        )
    elif change == "payment":
        assert (
            client.post(
                f"/api/dormitories/{source}/residents/{resident}/payments/advance"
            ).status_code
            == 201
        )
    else:
        dorm = source if change == "source_column" else target
        column(client, dorm, "residents", "Добавлено после сравнения", "text")
    response = client.post(
        f"/api/dormitories/{source}/residents/{resident}/transfer",
        json=payload(target, plan, True),
    )
    assert response.status_code == 409, response.text
    assert client.get(f"/api/dormitories/{source}/residents?month=2026-10-01").json()["residents"]
    assert not client.get(f"/api/dormitories/{target}/residents?month=2026-10-01").json()[
        "residents"
    ]


@pytest.mark.parametrize("matching_hostel", [True, False])
def test_hostel_is_mapped_by_active_name_or_requires_confirmation(
    client: TestClient, db_session: Session, matching_hostel: bool
) -> None:
    source, resident = setup(client, db_session)
    target = create_dormitory(client, "Новое")
    source_hostel = client.post(
        f"/api/dormitories/{source}/hostels", json={"name": "Хостел 1", "month": "2026-10-01"}
    ).json()["id"]
    target_hostel = client.post(
        f"/api/dormitories/{target}/hostels",
        json={"name": "Хостел 1" if matching_hostel else "Хостел 2", "month": "2026-10-01"},
    ).json()["id"]
    assert (
        client.patch(
            f"/api/dormitories/{source}/residents/{resident}?month=2026-10-01",
            json={"hostel_id": source_hostel},
        ).status_code
        == 200
    )
    plan = preview(client, source, resident, target)
    assert bool(plan["warnings"]) != matching_hostel
    if not matching_hostel:
        assert plan["warnings"][0]["column"] == "Место проживания"
    result = client.post(
        f"/api/dormitories/{source}/residents/{resident}/transfer",
        json=payload(target, plan, True),
    )
    assert result.status_code == 200, result.text
    hostel_column = next(
        col["id"]
        for col in client.get(f"/api/dormitories/{target}/tables/residents/columns").json()
        if col["builtin_key"] == "hostel_id"
    )
    inflow = db_session.get(PersonnelInflow, result.json()["inflow_id"])
    assert inflow is not None
    saved = inflow.resident_values["columns"].get(str(hostel_column))
    assert saved == ({"kind": "hostel", "value": target_hostel} if matching_hostel else None)


def test_select_missing_option_and_custom_to_builtin_validation_are_reported(
    client: TestClient,
    db_session: Session,
) -> None:
    source, resident = setup(client, db_session)
    target = create_dormitory(client, "Новое")
    selected = column(client, source, "residents", "Статус", "select")
    target_selected = column(client, target, "residents", "Статус", "select")
    cell(client, source, resident, selected, selected["options"][0]["id"])
    target_selected["options"][0]["archived"] = True
    assert (
        client.patch(
            f"/api/dormitories/{target}/tables/residents/columns/{target_selected['id']}",
            json={"name": "Статус", "kind": "select", "options": target_selected["options"]},
        ).status_code
        == 200
    )
    source_columns = client.get(f"/api/dormitories/{source}/tables/residents/columns").json()
    count = next(col for col in source_columns if col["builtin_key"] == "shift_count")
    assert (
        client.patch(
            f"/api/dormitories/{source}/tables/residents/columns/{count['id']}",
            json={"name": "Иное количество", "kind": "number", "options": []},
        ).status_code
        == 200
    )
    custom_count = column(client, source, "residents", "Кол-во смен", "number")
    cell(client, source, resident, custom_count, "1.5")
    plan = preview(client, source, resident, target)
    assert {item["column"] for item in plan["warnings"]} == {
        "Статус",
        "Иное количество",
        "Кол-во смен",
    }
    moved = client.post(
        f"/api/dormitories/{source}/residents/{resident}/transfer", json=payload(target, plan, True)
    )
    assert moved.status_code == 200, moved.text
    inflow = db_session.get(PersonnelInflow, moved.json()["inflow_id"])
    assert inflow is not None and inflow.shift_count is None
    assert str(target_selected["id"]) not in inflow.resident_values["columns"]


def test_preview_auth_scope_duplicate_and_invalid_destination(
    client: TestClient, db_session: Session
) -> None:
    assert (
        client.post(
            "/api/dormitories/1/residents/1/transfer/preview",
            json={"target_dormitory_id": 2, "month": "2026-10-01"},
        ).status_code
        == 401
    )
    source, resident = setup(client, db_session)
    target = create_dormitory(client, "Новое")
    url = f"/api/dormitories/{source}/residents/{resident}/transfer/preview"
    for destination, month, expected in [
        (source, "2026-10-01", 422),
        (99999, "2026-10-01", 404),
        (target, "2026-10-02", 422),
    ]:
        assert (
            client.post(url, json={"target_dormitory_id": destination, "month": month}).status_code
            == expected
        )
    duplicate_row = Resident(dormitory_id=target, personnel_number="123")
    db_session.add(duplicate_row)
    db_session.commit()
    # Тот же номер у другой карточки перевод не блокирует: с #348 человек
    # определяется карточкой, а не изменяемым номером.
    assert (
        client.post(url, json={"target_dormitory_id": target, "month": "2026-10-01"}).status_code
        == 200
    )
    source_row = db_session.get(Resident, resident)
    assert source_row and source_row.employee_id
    duplicate_row.employee_id = source_row.employee_id
    db_session.commit()
    assert (
        client.post(url, json={"target_dormitory_id": target, "month": "2026-10-01"}).status_code
        == 409
    )
    # Legacy-строка без карточки: ключа, кроме номера, нет — дубль Т/н снова блокирует.
    duplicate_row.employee_id = None
    source_row.employee_id = None
    db_session.commit()
    assert (
        client.post(url, json={"target_dormitory_id": target, "month": "2026-10-01"}).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/dormitories/{target}/residents/{resident}/transfer/preview",
            json={"target_dormitory_id": source, "month": "2026-10-01"},
        ).status_code
        == 404
    )
