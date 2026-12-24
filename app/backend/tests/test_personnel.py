"""Связь независимых таблиц, ручная идентификация и сохранность истории."""

from datetime import timedelta
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.custom_tab import CustomTabEntry
from app.models.inflow import PersonnelInflow
from app.models.organization import Organization
from app.models.outflow import PersonnelOutflow
from app.models.personnel import Employee, EmployeeMerge, EmployeePlan
from app.models.resident import Resident
from app.personnel import (
    EmployeeRef,
    event,
    get_employee,
    group_ids,
    today,
    workspace_context,
)
from tests.conftest import add_colleague, login, sign_in
from tests.test_custom_tabs import create_table, tab
from tests.test_reports import create_dormitory
from tests.test_resident_outflow import move, preview
from tests.test_resident_transfer import payload as transfer_payload
from tests.test_resident_transfer import preview as transfer_preview

API = "/api/personnel"
FIELDS = {
    "full_name": "Семёнов Иван Иванович",
    "personnel_number": "Т-10",
    "phone": "+7 912 000 00 01",
}


def check(client: TestClient, fields: dict[str, Any]) -> dict[str, Any]:
    response = client.post(API + "/check", json=fields)
    assert response.status_code == 200, response.text
    return response.json()


def create(
    client: TestClient,
    dorm: int,
    *,
    fields: dict[str, Any] | None = None,
    employee: str | None = None,
    table: str = "residents",
    values: dict[str, Any] | None = None,
    mode: str = "new",
) -> dict[str, Any]:
    fields = dict(FIELDS if fields is None else fields)
    employee_id = employee
    if employee_id is None:
        # Карточки создаются в «Персонале» (#339, #350), строка — только ссылка.
        payload = {key: fields.get(key) for key in ("full_name", "personnel_number", "phone")}
        if payload["personnel_number"] in (FIELDS["personnel_number"], None):
            payload["personnel_number"] = f"Т-{create.counter}"
            create.counter += 1
        created = client.post(API + "/employees", json=payload)
        assert created.status_code == 201, created.text
        employee_id = created.json()["employee_id"]
    response = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": table,
            "employee_id": employee_id,
            "values": values or {},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


create.counter = 1


def workspace(client: TestClient) -> dict[str, Any]:
    response = client.get(API)
    assert response.status_code == 200, response.text
    return response.json()


def legacy_merge(db: Session, source_id: str, target_id: str, actor_id: int) -> str:
    """Состояние базы с объединением, выполненным до удаления вкладки."""
    source, target = db.get(Employee, source_id), db.get(Employee, target_id)
    assert source is not None and target is not None
    source.merged_into_id = target_id
    target.identity_status = "confirmed"
    operation = EmployeeMerge(
        source_id=source_id, target_id=target_id, actor_id=actor_id, reason="Проверены контакты"
    )
    db.add(operation)
    db.flush()
    event(
        db,
        source_id,
        "identity",
        "Карточки связаны в общую историю",
        actor_id,
        snapshot={"merge_id": operation.id, "source_id": source_id, "target_id": target_id},
    )
    db.commit()
    return operation.id


def test_profile_returns_one_scoped_card_by_id_or_exact_name(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    dorm = create_dormitory(client)
    source = create(client, dorm)["employee_id"]
    target = create(client, dorm, fields={**FIELDS, "full_name": "Семёнов Иван"})["employee_id"]
    legacy_merge(db_session, source, target, owner.id)
    note = client.post(f"{API}/employees/{target}/notes", json={"text": "Контроль"})
    assert note.status_code == 201
    route = f"{API}/employees/{source}/profile"
    lookup = f"{API}/employee-profile/by-name"
    name = {"full_name": "  СЕМЕНОВ   Иван Иванович "}
    result = client.get(route)
    assert result.status_code == 200, result.text
    profile = result.json()
    assert profile["employee"]["id"] == target
    assert set(profile["employee"]["member_ids"]) == {source, target}
    assert len(profile["employee"]["current"]) == 2
    assert profile["detail"]["notes"][0]["text"] == "Контроль"
    assert set(profile) == {"employee", "detail", "dormitories", "arrival_settings"}
    assert client.post(lookup, json=name).json() == profile

    sign_in(client, db_session, email="profile-foreign@example.com")
    foreign = create(client, create_dormitory(client, "Другое общежитие"))["employee_id"]
    assert client.get(route).status_code == 404
    assert client.post(lookup, json=name).json()["employee"]["id"] == foreign
    login(client, owner.email)
    assert client.post(lookup, json=name).json() == profile

    create(client, dorm, fields={**FIELDS, "phone": None, "personnel_number": None})
    assert client.post(lookup, json=name).status_code == 409
    assert client.post(lookup, json={"full_name": "Семёнов"}).status_code == 404


def test_all_cards_and_employee_by_source_avoid_the_full_workspace(
    client: TestClient, db_session: Session
) -> None:
    """Конструктор и ячейка таблицы не тянут полный ответ поверхности (#261)."""
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    created = create(client, dorm)
    cards = client.get(f"{API}/cards")
    assert cards.status_code == 200, cards.text
    body = cards.json()
    assert set(body) == {"employees"}
    [card] = body["employees"]
    assert card["id"] == created["employee_id"]
    assert card["sources"][0]["row_id"] == created["row_id"]

    route = f"{API}/employees/by-source"
    params = {"dormitory_id": dorm, "table_key": "residents", "row_id": created["row_id"]}
    response = client.get(route, params=params)
    assert response.status_code == 200, response.text
    assert response.json() == {"employee_id": created["employee_id"]}
    assert client.get(route, params={**params, "row_id": 999999}).status_code == 404
    other = create_dormitory(client, "Другое общежитие")
    assert client.get(route, params={**params, "dormitory_id": other}).status_code == 404

    # Ячейка пользовательской вкладки ищет карточку по `custom_<tab_id>`.
    item = tab(client, dorm)
    base, _table = create_table(client, dorm, item)
    custom_row = client.post(base + "/rows").json()
    entry = db_session.get(CustomTabEntry, custom_row["id"])
    assert entry is not None
    entry.employee_id = created["employee_id"]
    db_session.commit()
    custom = {"dormitory_id": dorm, "table_key": item["table_key"], "row_id": custom_row["id"]}
    found = client.get(route, params=custom)
    assert found.status_code == 200, found.text
    assert found.json() == {"employee_id": created["employee_id"]}
    foreign_tab = tab(client, dorm, "Другая")
    assert (
        client.get(route, params={**custom, "table_key": foreign_tab["table_key"]}).status_code
        == 404
    )


def test_tasks_are_removed_and_employee_notes_remain(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    employee = create(client, create_dormitory(client))["employee_id"]
    assert client.post(f"{API}/employees/{employee}/tasks", json={}).status_code == 404
    assert client.patch(f"{API}/tasks/removed", json={"done": True}).status_code == 404
    paths = client.get("/openapi.json").json()["paths"]
    assert not any(path.startswith(API) and "/tasks" in path for path in paths)
    assert "employee_tasks" not in Employee.metadata.tables
    data = workspace(client)
    assert "tasks" not in data
    assert "users" not in data  # Список ответственных больше не нужен в сводке.
    block = {
        "id": "old-tasks",
        "kind": "tasks",
        "title": "Задачи",
        "scope": [],
        "days": 5,
        "limit": 4,
        "wide": False,
        "saved_list_id": None,
    }
    assert (
        client.put(
            API + "/preferences", json={**data["preferences"], "blocks": [block]}
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{API}/employees/{employee}/notes", json={"text": "Обсудили следующую вахту"}
        ).status_code
        == 201
    )
    detail = client.get(f"{API}/employees/{employee}").json()
    assert [note["text"] for note in detail["notes"]] == ["Обсудили следующую вахту"]
    assert any(event["kind"] == "note" for event in detail["events"])


def test_requires_active_login(client: TestClient, db_session: Session) -> None:
    assert client.get(API).status_code == 401
    sign_in(client, db_session, is_active=False)
    assert client.get(API).status_code == 403


def test_check_precedes_creation_and_same_number_never_auto_merges(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    a, b = create_dormitory(client), create_dormitory(client, "Южное")
    fields = {"full_name": "Семенов Иван Иванович", "phone": "8 (912) 000-00-01"}
    stale = check(client, fields)
    first = create(
        client,
        a,
        fields={**FIELDS, "full_name": "Семенов Иван Иванович", "phone": "8 (912) 000-00-01"},
    )
    rejected = client.post(
        API + "/records",
        json={
            "dormitory_id": b,
            "table_key": "residents",
            "identity": {**fields, "mode": "new", "check_token": stale["check_token"]},
        },
    )
    # Карточку из таблицы создать нельзя (#350), даже по непросроченному check_token.
    assert rejected.status_code == 422
    candidates = check(client, fields)["candidates"]
    assert candidates[0]["id"] == first["employee_id"]
    assert len(candidates[0]["evidence"]) >= 2
    assert not candidates[0]["differences"]  # отсутствие т/н не считается противоречием
    second = create(client, b, fields={"personnel_number": "Т-11", "full_name": "Петров Пётр"})
    assert second["employee_id"] != first["employee_id"]
    assert len(workspace(client)["employees"]) == 2
    assert {
        candidate["id"] for candidate in check(client, {"personnel_number": "Т-11"})["candidates"]
    } == {second["employee_id"]}


def test_explicit_existing_preserves_source_variants_and_deletion_history(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    a = create_dormitory(client)
    first = create(client, a)
    second = create(
        client,
        a,
        employee=first["employee_id"],
        table="inflow",
        fields={"full_name": "Семенов И. И.", "personnel_number": "Т-10"},
    )
    assert second["employee_id"] == first["employee_id"]
    person = workspace(client)["employees"][0]
    assert len(person["sources"]) == 2
    # ФИО в строке — из карточки, а не из присланных полей строки (#350).
    assert person["full_name"] == FIELDS["full_name"]
    assert client.delete(f"/api/dormitories/{a}/residents/{first['row_id']}").status_code == 204
    detail = client.get(f"{API}/employees/{first['employee_id']}").json()
    assert any(
        event["kind"] == "deleted" and event["snapshot"]["full_name"] == FIELDS["full_name"]
        for event in detail["events"]
    )
    assert not workspace(client)["employees"][0]["current"]


def test_blank_rows_do_not_create_people_and_correction_keeps_alias(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    # Legacy-строка без карточки остаётся до релиза 5, но людей не создаёт (#350).
    created = client.post(f"/api/dormitories/{dorm}/residents")
    assert created.status_code == 201, created.text
    assert created.json()["employee_id"] is None
    assert workspace(client)["employees"] == []


def test_transfer_outflow_and_reentry_keep_one_identity_and_close_departure_plan(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    a, b = create_dormitory(client), create_dormitory(client, "Южное")
    row = create(
        client,
        a,
        values={
            "shift_start": str(today() - timedelta(days=10)),
            "shift_end": str(today() + timedelta(days=3)),
        },
    )
    employee, resident = row["employee_id"], row["row_id"]
    plan = transfer_preview(client, a, resident, b)
    result = client.post(
        f"/api/dormitories/{a}/residents/{resident}/transfer",
        json={**transfer_payload(b, plan, True), "departure_date": today().isoformat()},
    )
    assert result.status_code == 200, result.text
    transferred = result.json()
    source_outflow = db_session.get(PersonnelOutflow, transferred["outflow_id"])
    target_inflow = db_session.get(PersonnelInflow, transferred["inflow_id"])
    assert source_outflow is not None and target_inflow is not None
    assert source_outflow.employee_id == target_inflow.employee_id == employee
    assert target_inflow.settlement_date is None
    assert db_session.get(Resident, resident) is None
    settlement = f"/api/dormitories/{b}/inflow/{target_inflow.id}/settle"
    checked = client.post(settlement + "/preview")
    assert checked.status_code == 200, checked.text
    checked_body = checked.json()
    settled = client.post(
        settlement,
        json={
            "preview_token": checked_body["preview_token"],
            "settlement_date": today().isoformat(),
        },
    )
    assert settled.status_code == 201, settled.text
    target_resident = settled.json()["row_id"]
    assert target_resident != resident
    result = move(client, b, target_resident, preview(client, b, target_resident))
    assert result.status_code == 201, result.text
    assert result.json()["employee_id"] == employee
    assert db_session.get(Resident, target_resident) is None
    assert not workspace(client)["plans"]
    arrival = client.put(
        f"{API}/employees/{employee}/next-shift",
        json={
            "date": str(today()),
            "end": str(today() + timedelta(days=30)),
            "dormitory_id": a,
            "confirmed": True,
        },
    )
    assert arrival.status_code == 200, arrival.text
    again = create(client, a, employee=employee)
    assert again["employee_id"] == employee
    person = workspace(client)["employees"][0]
    assert len(person["current"]) == 1
    assert not workspace(client)["plans"]
    detail = client.get(f"{API}/employees/{employee}").json()
    assert any(event["kind"] == "outflow" for event in detail["events"])
    assert {a, b} <= {event["dormitory_id"] for event in detail["events"]}
    assert all(event["actor"] == user.full_name for event in detail["events"])


def test_existing_merge_undo_retains_original_sources_notes_and_plans(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    dorm = create_dormitory(client)
    a = create(client, dorm)["employee_id"]
    b = create(client, dorm, table="outflow")["employee_id"]
    assert (
        client.post(
            f"{API}/employees/{a}/notes", json={"text": "Проверено по первичному документу"}
        ).status_code
        == 201
    )
    assert (
        client.put(
            f"{API}/employees/{a}/next-shift",
            json={
                "date": str(today() + timedelta(days=60)),
                "end": str(today() + timedelta(days=90)),
                "dormitory_id": dorm,
            },
        ).status_code
        == 200
    )
    operation = legacy_merge(db_session, a, b, user.id)
    data = workspace(client)
    assert len(data["employees"]) == 1
    assert len(data["employees"][0]["sources"]) == 2
    assert data["plans"][0]["employee_id"] == b
    detail = client.get(f"{API}/employees/{b}").json()
    assert len(detail["notes"]) == 1
    assert detail["merges"][0]["id"] == operation
    assert any(entry["title"] == "Карточки связаны в общую историю" for entry in detail["events"])
    assert [item["id"] for item in check(client, FIELDS)["candidates"]] == [b]
    assert client.post(f"{API}/merges/{operation}/undo").status_code == 200
    data = workspace(client)
    assert len(data["employees"]) == 2
    assert db_session.scalar(select(EmployeePlan)).employee_id == a
    assert len(client.get(f"{API}/employees/{a}").json()["notes"]) == 1
    assert not client.get(f"{API}/employees/{b}").json()["notes"]
    assert client.post(f"{API}/merges/{operation}/undo").status_code == 409


def test_bulk_matches_removed_but_identity_check_remains(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    a = create(client, dorm)["employee_id"]
    b = create(client, dorm)["employee_id"]
    payload = {
        "source_id": a,
        "target_id": b,
        "signature": "a" * 64,
        "reason": "Разные сотрудники",
    }
    assert client.post(API + "/separate", json=payload).status_code == 404
    assert client.post(API + "/merge", json=payload).status_code == 404
    paths = client.get("/openapi.json").json()["paths"]
    assert API + "/merge" not in paths and API + "/separate" not in paths
    data = workspace(client)
    assert "matches" not in data and len(data["employees"]) == 2
    assert {item["id"] for item in check(client, FIELDS)["candidates"]} == {a, b}


def test_decisions_removed_but_residence_dates_and_history_remain_editable(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    end = today() + timedelta(days=3)
    row = create(client, dorm, values={"shift_end": str(end)})
    employee, resident = row["employee_id"], row["row_id"]
    assert (
        client.put(
            f"{API}/employees/{employee}/decision",
            json={
                "resident_id": resident,
                "status": "extend",
                "date": str(end + timedelta(days=5)),
            },
        ).status_code
        == 404
    )
    assert "employee_decisions" not in Employee.metadata.tables
    assert "decisions" not in workspace(client)
    paths = client.get("/openapi.json").json()["paths"]
    assert f"{API}/employees/{{employee_id}}/decision" not in paths
    assert db_session.get(Resident, resident).shift_end == end
    response = client.patch(
        f"/api/dormitories/{dorm}/residents/{resident}?month={today().replace(day=1)}",
        json={"shift_end": str(end + timedelta(days=5))},
    )
    assert response.status_code == 200, response.text
    person = workspace(client)["employees"][0]
    assert person["current"][0]["values"]["shift_end"] == str(end + timedelta(days=5))
    assert person["sources"][0]["row_id"] == resident
    detail = client.get(f"{API}/employees/{employee}").json()
    assert any(
        item["snapshot"].get("shift_end") == str(end + timedelta(days=5))
        for item in detail["events"]
    )
    assert (
        client.put(
            API + "/preferences",
            json={
                "revision": 0,
                "blocks": [],
                "lists": [
                    {
                        "id": "old",
                        "name": "Продления",
                        "column_filters": [
                            {
                                "field": "shift_decision",
                                "operator": "equals",
                                "value": "Продление согласовано",
                            }
                        ],
                    }
                ],
            },
        ).status_code
        == 422
    )


def test_preferences_are_personal_and_use_revision_check(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="first@example.com")
    dorm = create_dormitory(client)
    employee = create(client, dorm)["employee_id"]
    period = {"from": "2026-10-01", "to": "2026-10-31"}
    lists = [{"id": "current", "name": "Проживающие", "filter": "current", "period": period}]
    prefs = {"revision": 0, "blocks": [], "lists": lists}
    reversed_period = {"from": period["to"], "to": period["from"]}
    invalid = {**prefs, "lists": [{**lists[0], "period": reversed_period}]}
    assert client.put(API + "/preferences", json=invalid).status_code == 422
    response = client.put(API + "/preferences", json=prefs)
    assert response.status_code == 200, response.text
    assert response.json()["lists"][0]["period"] == period
    assert client.put(API + "/preferences", json=prefs).status_code == 409
    # Второй участник — коллега по организации: карточки общие, настройки личные.
    colleague = add_colleague(db_session, owner.active_organization_id or 0, "second@example.com")
    assert login(client, colleague.email).status_code == 200
    assert workspace(client)["preferences"]["revision"] == 0
    assert workspace(client)["preferences"]["lists"] == []
    assert "favorites" not in workspace(client)["preferences"]
    assert workspace(client)["employees"][0]["id"] == employee
    assert login(client, "first@example.com").status_code == 200
    saved = workspace(client)["preferences"]["lists"][0]
    assert saved["id"] == "current" and saved["period"] == period


@pytest.mark.parametrize(
    "removed", ["overdue", "missing", "history", "mine", "returned", "no-phone", "pending"]
)
def test_removed_personnel_filters_cannot_be_saved(
    client: TestClient, db_session: Session, removed: str
) -> None:
    sign_in(client, db_session)
    response = client.put(
        API + "/preferences",
        json={
            "revision": 0,
            "blocks": [],
            "lists": [{"id": "old", "name": "Удалённый фильтр", "filter": removed}],
        },
    )
    assert response.status_code == 422, response.text
    assert workspace(client)["preferences"] == {"revision": 0, "blocks": None, "lists": []}


def test_removed_personnel_blocks_and_favorites_cannot_be_saved(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    for kind in ("outflow", "missing"):
        response = client.put(
            API + "/preferences",
            json={
                "revision": 0,
                "blocks": [{"id": "old", "kind": kind, "title": "Удалённый блок"}],
                "lists": [],
            },
        )
        assert response.status_code == 422, response.text
    assert (
        client.put(
            API + "/preferences", json={"revision": 0, "blocks": [], "lists": [], "favorites": []}
        ).status_code
        == 422
    )


def test_custom_binding_uses_column_id_and_does_not_merge(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    existing = create(client, dorm)["employee_id"]
    item = tab(client, dorm)
    base, table = create_table(client, dorm, item)
    column = next(col for col in client.get(table + "/columns").json() if col["name"] == "Текст")
    row = client.post(base + "/rows").json()
    assert (
        client.put(
            f"{table}/rows/{row['id']}/cells/{column['id']}", json={"value": FIELDS["full_name"]}
        ).status_code
        == 200
    )
    assert len(workspace(client)["employees"]) == 1
    binding = f"{API}/bindings/{dorm}/{item['table_key']}"
    assert client.put(binding, json={"fields": {"full_name": column["id"]}}).status_code == 200
    people = workspace(client)["employees"]
    # Заполнение связанной ячейки не создаёт вторую карточку (#350).
    assert len(people) == 1
    assert len(check(client, {"full_name": FIELDS["full_name"]})["candidates"]) == 1
    assert (
        client.patch(
            f"{table}/columns/{column['id']}", json={"name": "Фамилия и имя", "kind": "text"}
        ).status_code
        == 200
    )
    assert client.get(binding).json()["fields"] == {"full_name": column["id"]}
    fields = {"full_name": FIELDS["full_name"]}
    linked = client.post(
        API + "/link",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "row_id": row["id"],
            "identity": {
                **fields,
                "mode": "existing",
                "employee_id": existing,
                "check_token": check(client, fields)["check_token"],
            },
        },
    )
    assert linked.status_code == 200, linked.text
    assert len(workspace(client)["employees"]) == 1


def test_row_by_card_fills_bound_identity_columns(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    item = tab(client, dorm)
    _base, table = create_table(client, dorm, item)
    column = next(col for col in client.get(table + "/columns").json() if col["name"] == "Текст")
    binding = f"{API}/bindings/{dorm}/{item['table_key']}"
    assert client.put(binding, json={"fields": {"full_name": column["id"]}}).status_code == 200
    created = client.post(
        "/api/personnel/employees",
        json={"full_name": "Связанный Сотрудник", "personnel_number": "BIND-1"},
    )
    assert created.status_code == 201, created.text
    response = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "employee_id": created.json()["employee_id"],
            "values": {},
        },
    )
    assert response.status_code == 201, response.text
    db_session.expire_all()
    row = db_session.get(CustomTabEntry, response.json()["row_id"])
    assert row is not None
    assert row.custom_values[str(column["id"])] == "Связанный Сотрудник"


def test_lookup_returns_empty_for_blank_query_and_finds_card(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    create(client, dorm)
    assert client.get(API + "/lookup?query=").json() == {"items": []}
    found = client.get(API + "/lookup?query=Семёнов").json()["items"]
    assert [item["full_name"] for item in found] == ["Семёнов Иван Иванович"]
    assert client.get(API + "/lookup?query=Семёнов&limit=21").status_code == 422


def test_card_edit_syncs_rows_and_bound_identity_columns(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    columns_path = f"/api/dormitories/{dorm}/tables/residents/columns"
    name_column = client.post(columns_path, json={"name": "ФИО из карточки", "kind": "text"}).json()
    phone_column = client.post(
        columns_path, json={"name": "Телефон из карточки", "kind": "text"}
    ).json()
    binding = f"{API}/bindings/{dorm}/residents"
    assert (
        client.put(
            binding,
            json={"fields": {"full_name": name_column["id"], "phone": phone_column["id"]}},
        ).status_code
        == 200
    )
    created = client.post(
        "/api/personnel/employees",
        json={
            "full_name": "Старое Имя",
            "personnel_number": "SYNC-1",
            "phone": "+7 900 111-11-11",
        },
    )
    assert created.status_code == 201, created.text
    employee_id = created.json()["employee_id"]
    rows: dict[str, int] = {}
    for table in ("residents", "inflow", "outflow"):
        response = client.post(
            API + "/rows",
            json={
                "dormitory_id": dorm,
                "table_key": table,
                "employee_id": employee_id,
                "values": {},
            },
        )
        assert response.status_code == 201, response.text
        rows[table] = response.json()["row_id"]

    item = tab(client, dorm)
    _base, custom_table = create_table(client, dorm, item)
    custom_column = next(
        col for col in client.get(custom_table + "/columns").json() if col["name"] == "Текст"
    )
    assert (
        client.put(
            f"{API}/bindings/{dorm}/{item['table_key']}",
            json={"fields": {"full_name": custom_column["id"]}},
        ).status_code
        == 200
    )
    custom_row = client.post(
        API + "/rows",
        json={
            "dormitory_id": dorm,
            "table_key": item["table_key"],
            "employee_id": employee_id,
            "values": {},
        },
    )
    assert custom_row.status_code == 201, custom_row.text

    patched = client.patch(
        f"{API}/employees/{employee_id}",
        json={"full_name": "Новое Имя", "phone": "+7 900 222-22-22"},
    )
    assert patched.status_code == 200, patched.text
    db_session.expire_all()
    resident = db_session.get(Resident, rows["residents"])
    assert resident is not None
    assert resident.full_name == "Новое Имя"
    assert resident.phone == "+7 900 222-22-22"
    assert resident.custom_values[str(name_column["id"])] == "Новое Имя"
    # Телефон в связанный пользовательский столбец не пишется: источник — системное
    # поле строки, здесь остаётся прежнее значение (#366).
    assert resident.custom_values[str(phone_column["id"])] == "+7 900 111-11-11"
    inflow = db_session.get(PersonnelInflow, rows["inflow"])
    outflow = db_session.get(PersonnelOutflow, rows["outflow"])
    assert inflow is not None and inflow.full_name == "Новое Имя"
    assert outflow is not None and outflow.full_name == "Новое Имя"
    custom = db_session.get(CustomTabEntry, custom_row.json()["row_id"])
    assert custom is not None
    assert custom.custom_values[str(custom_column["id"])] == "Новое Имя"

    renumbered = client.patch(
        f"{API}/employees/{employee_id}",
        json={"personnel_number": "SYNC-2"},
    )
    assert renumbered.status_code == 200, renumbered.text
    db_session.expire_all()
    resident = db_session.get(Resident, rows["residents"])
    inflow = db_session.get(PersonnelInflow, rows["inflow"])
    outflow = db_session.get(PersonnelOutflow, rows["outflow"])
    assert resident is not None and resident.personnel_number == "SYNC-2"
    assert inflow is not None and inflow.personnel_number == "SYNC-2"
    assert outflow is not None and outflow.personnel_number == "SYNC-2"


def test_card_phone_fills_named_phone_and_syncs_after_edit(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    created = client.post(
        "/api/personnel/employees",
        json={
            "full_name": "Телефонов Телефон",
            "personnel_number": "PHONE-1",
            "phone": "+7 900 111-22-33",
        },
    )
    assert created.status_code == 201, created.text
    employee_id = created.json()["employee_id"]
    rows: dict[str, int] = {}
    for table in ("inflow", "outflow"):
        response = client.post(
            API + "/rows",
            json={
                "dormitory_id": dorm,
                "table_key": table,
                "employee_id": employee_id,
                "values": {},
            },
        )
        assert response.status_code == 201, response.text
        rows[table] = response.json()["row_id"]
    models = {"inflow": PersonnelInflow, "outflow": PersonnelOutflow}
    phones: dict[str, int] = {}
    for table in models:
        columns = client.get(f"/api/dormitories/{dorm}/tables/{table}/columns").json()
        phone = next(column for column in columns if column["name"] == "Телефон")
        assert phone["builtin_key"] is None
        assert phone["system_named"] is True
        phones[table] = phone["id"]
    db_session.expire_all()
    for table, model in models.items():
        row = db_session.get(model, rows[table])
        assert row is not None
        assert row.custom_values[str(phones[table])] == "+7 900 111-22-33"

    patched = client.patch(f"{API}/employees/{employee_id}", json={"phone": "+7 900 444-55-66"})
    assert patched.status_code == 200, patched.text
    db_session.expire_all()
    for table, model in models.items():
        row = db_session.get(model, rows[table])
        assert row is not None
        assert row.custom_values[str(phones[table])] == "+7 900 444-55-66"


def test_relink_residence_keeps_source_and_history_with_new_card(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    row = create(client, dorm)
    other = create(client, dorm, table="outflow", fields={"full_name": "Петров Пётр"})
    fields = {"full_name": "Петров Пётр"}
    response = client.post(
        API + "/link",
        json={
            "dormitory_id": dorm,
            "table_key": "residents",
            "row_id": row["row_id"],
            "identity": {
                **fields,
                "mode": "existing",
                "employee_id": other["employee_id"],
                "check_token": check(client, fields)["check_token"],
            },
        },
    )
    assert response.status_code == 200, response.text
    data = workspace(client)
    person = next(item for item in data["employees"] if item["id"] == other["employee_id"])
    assert person["current"][0]["row_id"] == row["row_id"]
    detail = client.get(f"{API}/employees/{other['employee_id']}").json()
    assert any(item["source_table"] == "residents" for item in detail["events"])


def test_existing_merge_uses_missing_primary_fields_without_changing_them_on_undo(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    dorm = create_dormitory(client)
    source = create(client, dorm)
    target = create(
        client, dorm, table="outflow", fields={"personnel_number": FIELDS["personnel_number"]}
    )
    operation = legacy_merge(db_session, source["employee_id"], target["employee_id"], user.id)
    assert workspace(client)["employees"][0]["full_name"] == FIELDS["full_name"]
    assert db_session.get(Employee, target["employee_id"]).full_name is None
    assert client.post(f"{API}/merges/{operation}/undo").status_code == 200
    people = workspace(client)["employees"]
    assert (
        next(person for person in people if person["id"] == target["employee_id"])["full_name"]
        is None
    )


def make_employee(db: Session, name: str) -> Employee:
    employee = Employee(full_name=name)
    db.add(employee)
    db.flush()
    return employee


def test_root_lookup_follows_transitive_chain_without_reading_the_registry(
    db_session: Session,
) -> None:
    first = make_employee(db_session, "Первый")
    second = make_employee(db_session, "Второй")
    third = make_employee(db_session, "Третий")
    first.merged_into_id = second.id
    second.merged_into_id = third.id
    db_session.commit()

    assert get_employee(db_session, first.id).id == third.id
    assert get_employee(db_session, second.id).id == third.id
    assert get_employee(db_session, third.id).id == third.id
    assert group_ids(db_session, first.id) == sorted([first.id, second.id, third.id])
    assert group_ids(db_session, third.id) == sorted([first.id, second.id, third.id])


def test_root_lookup_keeps_not_found_broken_link_and_cycle_refusals(db_session: Session) -> None:
    with pytest.raises(HTTPException) as missing:
        get_employee(db_session, "no-such-employee")
    assert missing.value.status_code == 404
    assert missing.value.detail == "Карточка сотрудника не найдена"

    broken = make_employee(db_session, "Битая ссылка")
    broken.merged_into_id = "no-such-employee"
    db_session.commit()
    with pytest.raises(HTTPException) as linked:
        get_employee(db_session, broken.id)
    assert linked.value.status_code == 409
    assert linked.value.detail == "Связанная карточка не найдена"

    left = make_employee(db_session, "Цикл левый")
    right = make_employee(db_session, "Цикл правый")
    left.merged_into_id = right.id
    right.merged_into_id = left.id
    db_session.commit()
    with pytest.raises(HTTPException) as cycle:
        get_employee(db_session, left.id)
    assert cycle.value.status_code == 409
    assert cycle.value.detail == "Обнаружена некорректная связь карточек"


def test_workspace_context_reads_light_registry_without_root_map(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Контекст поверхности читает лёгкий реестр, а не ORM-объекты `Employee` (#433)."""
    root = Employee(full_name=None, identity_status="confirmed", phone="+7 900 000-00-01")
    db_session.add(root)
    db_session.flush()
    member = Employee(
        full_name="Петров Олег",
        personnel_number="Т-7",
        identity_status="confirmed",
        merged_into_id=root.id,
    )
    db_session.add(member)
    db_session.commit()

    def fail(_db: Session) -> None:
        pytest.fail("контекст поверхности загрузил полный ORM-реестр через root_map")

    monkeypatch.setattr("app.personnel.root_map", fail)
    context = workspace_context(db_session, [])

    assert context.roots[member.id] == root.id
    assert isinstance(context.employees[root.id], EmployeeRef)
    assert context.employees[root.id].sort_name == ""
    assert context.identities[root.id] == {
        "full_name": "Петров Олег",
        "personnel_number": "Т-7",
        "phone": "+7 900 000-00-01",
    }


@pytest.mark.parametrize(
    ("broken_kind", "detail"),
    [
        ("cycle", "Обнаружена некорректная связь карточек"),
        ("missing", "Связанная карточка не найдена"),
    ],
)
def test_workspace_context_light_registry_rejects_broken_merge_links(
    db_session: Session, broken_kind: str, detail: str
) -> None:
    if broken_kind == "cycle":
        left = make_employee(db_session, "Цикл левый")
        right = make_employee(db_session, "Цикл правый")
        left.merged_into_id = right.id
        right.merged_into_id = left.id
    else:
        broken = make_employee(db_session, "Битая ссылка")
        broken.merged_into_id = "no-such-employee"
    db_session.commit()
    with pytest.raises(HTTPException) as refused:
        workspace_context(db_session, [])
    assert refused.value.status_code == 409
    assert refused.value.detail == detail


def test_workspace_context_skips_archived_union_when_caller_does_not_need_it(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Вызывающему без списка карточек не нужен UNION по архивным общежитиям (#433)."""

    def fail(_db: Session, _roots: dict[str, str]) -> frozenset[str]:
        pytest.fail("контекст без архивных карточек прочитал UNION по источникам")

    organization = Organization(name=None, inn=None)
    db_session.add(organization)
    db_session.flush()
    employee = Employee(full_name="Без строк", organization_id=organization.id)
    db_session.add(employee)
    db_session.commit()

    monkeypatch.setattr("app.personnel.archived_card_roots", fail)
    context = workspace_context(db_session, [], organization.id, include_archived=False)
    assert context.organization_roots == frozenset({employee.id})


def test_cell_update_does_not_read_all_employees(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    row = create(client, dorm)
    column = client.post(
        f"/api/dormitories/{dorm}/tables/residents/columns",
        json={"name": "Примечание", "kind": "text"},
    )
    assert column.status_code == 201, column.text

    def fail(_db: Session) -> None:
        pytest.fail("PUT ячейки прочитал весь реестр сотрудников через root_map")

    monkeypatch.setattr("app.personnel.root_map", fail)
    response = client.put(
        f"/api/dormitories/{dorm}/tables/residents/rows/{row['row_id']}"
        f"/cells/{column.json()['id']}",
        json={"value": "проверено"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"value": "проверено"}
