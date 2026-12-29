"""Общие настройки организации, личные значения и защита сохранённых заездов."""

from copy import deepcopy
from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.audit import mask
from app.dormitory_arrivals import arrival_rows, source_fields
from app.models.arrival_plan import ArrivalPlan, ArrivalSettings, ArrivalVisit
from app.models.personnel import Employee
from app.models.resident import Resident
from tests.conftest import add_colleague, login, sign_in
from tests.test_personnel import create as create_employee
from tests.test_personnel import legacy_merge
from tests.test_reports import create_dormitory

API = "/api/personnel/arrivals"


def config(client: TestClient) -> dict[str, Any]:
    response = client.get(f"{API}/settings")
    assert response.status_code == 200, response.text
    return response.json()


def save_config(client: TestClient, settings: dict[str, Any]) -> Any:
    return client.put(
        f"{API}/settings", json={key: settings[key] for key in ("revision", "fields", "display")}
    )


def body(dormitory_id: int) -> dict[str, Any]:
    return {
        "dormitory_id": dormitory_id,
        "date": "2026-10-27",
        "count": 2,
        "settings_revision": 0,
        "custom_values": {"comment": "Встреча в 09:00", "transfer": False},
        "people": [
            {
                "id": str(uuid4()),
                "full_name": "",
                "custom_values": {"shifts": "15", "workdate": "2026-10-28"},
            },
            {"id": str(uuid4()), "full_name": "Иванов Иван", "custom_values": {"shifts": "30"}},
        ],
    }


@pytest.mark.parametrize("shifts", [None, "24"])
def test_employee_appends_to_existing_arrival_and_keeps_link_after_edit(
    client: TestClient, db_session: Session, shifts: str | None
) -> None:
    sign_in(client, db_session)
    destination = create_dormitory(client, "Южное")
    employee = client.post(
        "/api/personnel/employees",
        json={
            "full_name": "Семёнов Иван Иванович",
            "personnel_number": "Т-10",
            "phone": "+7 912 000 00 01",
        },
    ).json()["employee_id"]
    settings = config(client)
    assert settings["display"]["namesLimit"] == 10000
    settings["display"]["namesLimit"] = 3
    assert save_config(client, settings).status_code == 200
    assert config(client)["display"]["namesLimit"] == 3
    payload = body(destination)
    payload["settings_revision"] = 1
    initial = client.post(API, json=payload)
    assert initial.status_code == 201, initial.text
    initial_plan = initial.json()

    url = f"{API}/from-employee/{employee}"
    action: dict[str, Any] = {"dormitory_id": destination, "date": payload["date"]}
    expected_values = {"personnel_number": "Т-10", "phone": "+7 912 000 00 01"}
    if shifts is not None:
        action["values"] = {"shifts": shifts}
        expected_values["shifts"] = shifts
    response = client.post(url, json=action)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created"] is True
    plan = result["plan"]
    assert plan["id"] == initial_plan["id"] and plan["count"] == 3 and plan["revision"] == 1
    assert plan["custom_values"] == payload["custom_values"]
    assert plan["people"][:2] == payload["people"]
    assert plan["people"][2]["full_name"] == "Семёнов Иван Иванович"
    assert plan["people"][2]["custom_values"] == expected_values
    assert plan["employee_ids"] == {plan["people"][2]["id"]: employee}
    assert client.post(url, json=action).json() == {"created": False, "plan": plan}

    update = {**payload, "count": 3, "people": plan["people"], "revision": plan["revision"]}
    update["people"][2]["custom_values"]["shifts"] = "18"
    edited = client.put(f"{API}/{plan['id']}", json=update)
    assert edited.status_code == 200, edited.text
    assert client.post(url, json=action).json() == {"created": False, "plan": edited.json()}


def test_employee_arrival_requests_unavailable_required_field_and_checks_access(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    employee = create_employee(client, dorm)["employee_id"]
    settings = config(client)
    settings["fields"][3]["required"] = True
    assert save_config(client, settings).status_code == 200
    url = f"{API}/from-employee/{employee}"
    payload = {"dormitory_id": dorm, "date": "2026-11-24"}
    response = client.post(url, json=payload)
    assert response.status_code == 200, response.text
    assert [field["id"] for field in response.json()["required_fields"]] == ["transport"]
    assert client.get(API).json()["arrival_plans"] == []
    assert client.post(url, json={**payload, "values": {"transport": "Такси"}}).status_code == 422
    confirmed = client.post(url, json={**payload, "values": {"transport": "Автобус"}})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["plan"]["count"] == 1
    assert confirmed.json()["plan"]["custom_values"] == {"transport": "Автобус"}
    sign_in(client, db_session, email="foreign-arrivals@example.com")
    foreign_dorm = create_dormitory(client, "Другой владелец")
    assert client.post(url, json={**payload, "dormitory_id": foreign_dorm}).status_code == 404


def test_employee_arrival_requires_manual_value_for_configured_shift_count(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    employee = create_employee(client, dorm, values={"shift_count": 17})["employee_id"]
    settings = config(client)
    field = next(field for field in settings["fields"] if field["id"] == "shifts")
    field.update(id="scheduled_shifts", label="Количество смен", required=True)
    for key in ("visible", "order"):
        fields = settings["display"][key]
        fields[fields.index("shifts")] = "scheduled_shifts"
    assert save_config(client, settings).status_code == 200

    url = f"{API}/from-employee/{employee}"
    payload = {"dormitory_id": dorm, "date": "2026-11-24"}
    result = client.post(url, json=payload)
    assert result.status_code == 200, result.text
    assert [field["id"] for field in result.json()["required_fields"]] == ["scheduled_shifts"]
    assert client.get(API).json()["arrival_plans"] == []
    invalid = client.post(url, json={**payload, "values": {"scheduled_shifts": "nan"}})
    assert invalid.status_code == 422
    saved = client.post(url, json={**payload, "values": {"scheduled_shifts": "0"}})
    assert saved.status_code == 200, saved.text
    assert saved.json()["plan"]["people"][0]["custom_values"]["scheduled_shifts"] == "0"


def test_saves_independent_person_fields_and_keeps_blank_identity_position(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    payload = body(create_dormitory(client))
    response = client.post(API, json=payload)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["names"] == ["Иванов Иван"]
    assert saved["people"] == payload["people"]
    assert saved["custom_values"]["transfer"] is False
    loaded = client.get("/api/personnel").json()
    assert loaded["arrival_plans"] == [saved]
    assert set(loaded["arrival_settings"]["used_fields"]) == {
        "comment",
        "transfer",
        "shifts",
        "workdate",
    }
    payload["people"][0]["custom_values"]["shifts"] = "0"
    changed = client.put(f"{API}/{saved['id']}", json={**payload, "revision": 0})
    assert changed.status_code == 200, changed.text
    assert changed.json()["people"][0]["custom_values"]["shifts"] == "0"
    assert changed.json()["people"][1]["custom_values"]["shifts"] == "30"
    assert client.put(f"{API}/{saved['id']}", json={**payload, "revision": 0}).status_code == 409
    old_client = {
        "dormitory_id": payload["dormitory_id"],
        "date": payload["date"],
        "count": 2,
        "revision": 1,
    }
    assert client.put(f"{API}/{saved['id']}", json=old_client).status_code == 409
    stored = db_session.get(ArrivalPlan, saved["id"])
    assert stored is not None and stored.people is not None
    assert stored.people[0]["custom_values"]["shifts"] == "0"


@pytest.mark.parametrize(
    "field,value",
    [
        ("shifts", "nan"),
        ("shifts", "abc"),
        ("shifts", True),
        ("workdate", "2026-02-30"),
        ("workdate", "20261028"),
        ("unknown", "x"),
        ("transfer", True),
    ],
)
def test_rejects_wrong_person_types_and_scope(
    client: TestClient, db_session: Session, field: str, value: Any
) -> None:
    sign_in(client, db_session)
    payload = body(create_dormitory(client))
    payload["people"][0]["custom_values"] = {field: value}
    response = client.post(API, json=payload)
    assert response.status_code == 422, response.text


def test_settings_revision_required_fields_and_types_are_checked_on_server(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    payload = body(create_dormitory(client))
    settings = config(client)
    settings["fields"][0]["required"] = True
    changed = save_config(client, settings)
    assert changed.status_code == 200, changed.text
    assert client.post(API, json=payload).status_code == 409
    assert save_config(client, settings).status_code == 409
    payload["settings_revision"] = 1
    payload["people"][1]["custom_values"] = {}
    response = client.post(API, json=payload)
    assert response.status_code == 422
    assert "Человек № 2" in response.json()["detail"]
    payload["people"][1]["custom_values"] = {"shifts": "30"}
    assert client.post(API, json=payload).status_code == 201


def test_removing_field_keeps_metadata_and_values_and_used_types_cannot_change(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    saved = client.post(API, json=body(create_dormitory(client))).json()
    original = config(client)
    settings = deepcopy(original)
    settings["fields"][0]["scope"] = "arrival"
    assert save_config(client, settings).status_code == 409
    settings["fields"][0]["scope"] = "person"
    settings["fields"][0]["type"] = "text"
    assert save_config(client, settings).status_code == 409
    settings = deepcopy(original)
    settings["fields"] = [field for field in settings["fields"] if field["id"] != "shifts"]
    for key in ("order", "visible"):
        settings["display"][key] = [id for id in settings["display"][key] if id != "shifts"]
    removed = save_config(client, settings)
    assert removed.status_code == 200, removed.text
    assert removed.json()["archived_fields"][0]["label"] == "Кол-во смен"
    assert client.get("/api/personnel").json()["arrival_plans"][0] == saved
    payload = {
        key: saved[key]
        for key in ("dormitory_id", "date", "count", "people", "custom_values", "revision")
    }
    payload["settings_revision"] = 1
    payload["people"][1]["full_name"] = "Новое имя"
    response = client.put(f"{API}/{saved['id']}", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["people"][0]["custom_values"]["shifts"] == "15"


def test_card_fields_are_permanent_and_only_visibility_is_configurable(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    settings = config(client)
    fields = {field["id"]: field for field in settings["fields"] if field.get("employeeField")}
    assert set(fields) == {"personnel_number", "phone"}
    assert settings["display"]["namesInForm"]
    for field in fields.values():
        assert field["inForm"] and field["id"] in settings["display"]["visible"]
        assert field["scope"] == "person" and field["type"] == "text"
        field["inForm"] = False
    settings["display"].update(namesInForm=False, visible=["shifts"])
    saved = save_config(client, settings)
    assert saved.status_code == 200, saved.text
    settings = config(client)
    assert settings["display"]["namesInForm"] is False
    assert settings["display"]["visible"] == ["shifts"]
    assert [f["inForm"] for f in settings["fields"] if f.get("employeeField")] == [False, False]

    for change in (
        {"label": "Контакт"},
        {"employeeField": None},
        {"employeeField": "personnel_number"},
    ):
        invalid = deepcopy(settings)
        next(f for f in invalid["fields"] if f["id"] == "phone").update(change)
        assert save_config(client, invalid).status_code == 422
    invalid = deepcopy(settings)
    invalid["fields"] = [f for f in invalid["fields"] if f["id"] != "phone"]
    invalid["display"]["order"].remove("phone")
    assert save_config(client, invalid).status_code == 422
    settings["fields"].append({"id": "copy", "label": "Т. Н.", "type": "text", "scope": "person"})
    settings["display"]["order"].append("copy")
    assert save_config(client, settings).status_code == 422


def test_card_fields_are_live_on_create_edit_and_employee_replacement(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    first = client.post(
        "/api/personnel/employees",
        json={
            "full_name": "Первый сотрудник",
            "personnel_number": "00-42",
            "phone": "+7 912 001 00 01",
        },
    ).json()["employee_id"]
    second = client.post(
        "/api/personnel/employees",
        json={"full_name": "Второй сотрудник", "personnel_number": "007"},
    ).json()["employee_id"]
    payload = body(dorm)
    row, manual = payload["people"]
    forged = {"personnel_number": "подмена", "phone": "123"}
    row.update(employee_id=first, full_name="Чужое имя", custom_values={**forged, "shifts": "24"})
    manual["custom_values"] = forged
    created = client.post(API, json=payload)
    assert created.status_code == 201, created.text
    plan = created.json()
    assert plan["people"][0]["full_name"] == "Первый сотрудник"
    assert plan["people"][0]["custom_values"] == {
        "personnel_number": "00-42",
        "phone": "+7 912 001 00 01",
        "shifts": "24",
    }
    assert plan["people"][1]["custom_values"] == {}
    url = f"{API}/{plan['id']}"
    updated = client.patch(
        f"/api/personnel/employees/{first}", json={"phone": None, "personnel_number": "0044"}
    )
    assert updated.status_code == 200, updated.text
    current = client.get(url).json()
    assert current["people"][0]["custom_values"] == {"personnel_number": "0044", "shifts": "24"}
    row.update(employee_id=second, custom_values=plan["people"][0]["custom_values"])
    changed = client.put(url, json={**payload, "revision": plan["revision"]})
    assert changed.status_code == 200, changed.text
    assert changed.json()["people"][0]["custom_values"] == {
        "personnel_number": "007",
        "shifts": "24",
    }
    stored = db_session.get(ArrivalPlan, plan["id"])
    assert stored and stored.people and stored.people[0]["custom_values"] == {"shifts": "24"}

    from_card = client.post(
        f"{API}/from-employee/{second}",
        json={"dormitory_id": dorm, "date": "2026-10-28", "values": forged},
    )
    assert from_card.status_code == 200, from_card.text
    assert from_card.json()["plan"]["people"][0]["custom_values"] == {"personnel_number": "007"}


def test_legacy_number_columns_keep_ids_and_manual_history_without_overriding_card(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    organization_id = owner.active_organization_id
    assert organization_id is not None
    dorm = create_dormitory(client)
    person = client.post(
        "/api/personnel/employees", json={"full_name": "Сотрудник", "personnel_number": "00-67"}
    ).json()["employee_id"]
    settings = config(client)
    fields = [f for f in settings["fields"] if not f.get("employeeField")]
    display = settings["display"]
    display.pop("namesInForm")
    display.pop("titleSource")
    for role, key, label in (
        ("personnel_number", "old_tn", "Т/Н"),
        ("phone", "old_phone", "Номер телефона"),
    ):
        fields.append(
            {
                "id": key,
                "label": label,
                "type": "number",
                "scope": "person",
                "required": True,
                "inForm": True,
            }
        )
        for prop in ("order", "visible"):
            display[prop][display[prop].index(role)] = key
    db_session.add(
        ArrivalSettings(
            organization_id=organization_id,
            settings={"fields": fields, "display": display},
            revision=4,
        )
    )
    payload = body(dorm)
    old_values = {"old_tn": "123", "old_phone": "456"}
    payload["people"][0].update(employee_id=person, full_name="Сотрудник", custom_values=old_values)
    payload["people"][1]["custom_values"] = old_values
    day = date.fromisoformat(payload["date"])
    plan = ArrivalPlan(
        dormitory_id=dorm,
        date=day,
        count=2,
        people=payload["people"],
        names=["Сотрудник", "Иванов Иван"],
    )
    db_session.add(plan)
    db_session.commit()
    current = config(client)
    assert {f["id"]: f["employeeField"] for f in current["fields"] if f.get("employeeField")} == {
        "old_tn": "personnel_number",
        "old_phone": "phone",
    }
    assert current["display"]["order"] == display["order"]
    assert current["display"]["titleSource"] == "dormitory"
    assert save_config(client, current).status_code == 200
    assert {
        field["id"]: field["kind"]
        for field in source_fields(db_session, organization_id)
        if field["id"].startswith("person:old")
    } == {"person:old_tn": "text", "person:old_phone": "text"}
    mapping = {"number": "person:old_tn", "phone": "person:old_phone"}
    rows = arrival_rows(db_session, dorm, mapping, day, day)
    assert rows[0]["employee_columns"] == ["number", "phone"]
    assert rows[0]["custom_values"] == {"number": "00-67", "phone": None}
    assert rows[1]["custom_values"] == {"number": "123", "phone": "456"}
    payload.update(revision=plan.revision, settings_revision=5)
    payload["people"][1].update(full_name="Подмена", custom_values={"old_tn": "987"})
    edited = client.put(f"{API}/{plan.id}", json=payload)
    assert edited.status_code == 200, edited.text
    assert edited.json()["people"][0]["custom_values"] == {"old_tn": "00-67"}
    assert edited.json()["people"][1]["custom_values"] == old_values
    assert edited.json()["people"][1]["full_name"] == "Иванов Иван"


def test_legacy_card_without_numbers_cannot_be_filled_from_plan(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    dorm = create_dormitory(client)
    card = Employee(organization_id=owner.active_organization_id, full_name="Без номера")
    db_session.add(card)
    db_session.commit()
    payload = body(dorm)
    payload["people"][0].update(
        employee_id=card.id, custom_values={"personnel_number": "012", "phone": "345"}
    )
    saved = client.post(API, json=payload)
    assert saved.status_code == 201, saved.text
    assert saved.json()["people"][0]["custom_values"] == {}
    db_session.refresh(card)
    assert card.personnel_number is None and card.phone is None


def test_arrival_card_title_is_saved_and_loaded_with_the_plan(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    settings = config(client)
    assert settings["display"]["titleSource"] == "dormitory"
    settings["display"]["titleSource"] = "client"
    saved = save_config(client, settings)
    assert saved.status_code == 200, saved.text
    assert client.get(API).json()["arrival_settings"]["display"]["titleSource"] == "client"
    updated = saved.json()
    updated["display"]["titleSource"] = "unknown"
    assert save_config(client, updated).status_code == 422
    assert config(client)["display"]["titleSource"] == "client"
    updated["display"]["titleSource"] = "dormitory"
    assert save_config(client, updated).status_code == 200
    assert config(client)["display"]["titleSource"] == "dormitory"


def test_settings_are_shared_with_colleagues_and_isolated_between_organizations(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    payload = body(create_dormitory(client))
    plan = client.post(API, json=payload).json()
    settings = config(client)
    settings["display"]["visible"] = ["names"]
    saved = save_config(client, settings).json()
    assert owner.active_organization_id is not None
    colleague = add_colleague(db_session, owner.active_organization_id)
    assert login(client, colleague.email).status_code == 200
    assert config(client) == saved
    assert client.get("/api/personnel").json()["arrival_plans"][0]["id"] == plan["id"]
    sign_in(client, db_session, email="other-organization@example.com")
    assert config(client)["revision"] == 0
    assert client.get("/api/personnel").json()["arrival_plans"] == []
    assert client.delete(f"{API}/{plan['id']}?revision=0").status_code == 404
    assert client.put(f"{API}/{plan['id']}", json={**payload, "revision": 0}).status_code == 404
    assert client.post(API, json=payload).status_code == 404


def test_duplicate_people_incorrect_count_unknown_settings_and_used_options_rejected(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    payload = body(create_dormitory(client))
    invalid = deepcopy(payload)
    invalid["people"][1]["id"] = invalid["people"][0]["id"]
    assert client.post(API, json=invalid).status_code == 422
    invalid = {**payload, "count": 3}
    assert client.post(API, json=invalid).status_code == 422
    settings = config(client)
    settings["organization_id"] = 999
    assert client.put(f"{API}/settings", json=settings).status_code == 422
    payload["custom_values"]["transport"] = "Автобус"
    assert client.post(API, json=payload).status_code == 201
    settings = config(client)
    next(field for field in settings["fields"] if field["id"] == "transport")["options"] = ["Поезд"]
    assert save_config(client, settings).status_code == 409


def test_selected_employee_uses_card_full_name_link_and_rejects_errors(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    dorm = create_dormitory(client)
    employee = create_employee(
        client,
        dorm,
        fields={
            "full_name": "  Соколов   Алексей Петрович ",
            "personnel_number": "Т-403",
            "phone": None,
        },
    )["employee_id"]
    payload = body(dorm)
    payload["people"][1]["employee_id"] = employee
    payload["people"][1]["full_name"] = "Подмена из тела"
    created = client.post(API, json=payload)
    assert created.status_code == 201, created.text
    plan = created.json()
    person = plan["people"][1]
    assert person["full_name"] == "Соколов Алексей Петрович"
    assert "employee_id" not in person
    assert plan["employee_ids"] == {person["id"]: employee}
    assert plan["names"] == ["Соколов Алексей Петрович"]

    # Правка с employee_id пересохраняет связь и ФИО из карточки.
    update = {
        **payload,
        "count": plan["count"],
        "people": [
            {
                **item,
                **(
                    {"employee_id": plan["employee_ids"][item["id"]]}
                    if item["id"] in plan["employee_ids"]
                    else {}
                ),
            }
            for item in plan["people"]
        ],
        "revision": plan["revision"],
    }
    update["people"][1]["custom_values"]["shifts"] = "18"
    edited = client.put(f"{API}/{plan['id']}", json=update)
    assert edited.status_code == 200, edited.text
    assert edited.json()["employee_ids"] == {person["id"]: employee}
    assert edited.json()["people"][1]["full_name"] == "Соколов Алексей Петрович"

    duplicate = body(dorm)
    duplicate["date"] = "2026-10-28"
    duplicate["people"][0]["employee_id"] = employee
    duplicate["people"][1]["employee_id"] = employee
    conflict = client.post(API, json=duplicate)
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "Этот сотрудник уже есть в заезде"}

    missing = body(dorm)
    missing["date"] = "2026-10-29"
    missing["people"][0]["employee_id"] = str(uuid4())
    not_found = client.post(API, json=missing)
    assert not_found.status_code == 404
    assert not_found.json() == {"detail": "Карточка сотрудника не найдена"}

    nameless = client.post(
        "/api/personnel/employees",
        json={"full_name": None, "personnel_number": "Т-403-БЕЗ-ФИО", "phone": None},
    ).json()["employee_id"]
    without_name = body(dorm)
    without_name["date"] = "2026-10-30"
    without_name["people"][0]["employee_id"] = nameless
    blank = client.post(API, json=without_name)
    assert blank.status_code == 422
    assert blank.json() == {"detail": "Заполните ФИО в карточке сотрудника"}

    # Чужая организация карточку не видит.
    sign_in(client, db_session, email="foreign-arrival-employee@example.com")
    foreign_dorm = create_dormitory(client, "Другой владелец")
    foreign = body(foreign_dorm)
    foreign["people"][0]["employee_id"] = employee
    assert client.post(API, json=foreign).status_code == 404

    # Группа слияния даёт ФИО из другой карточки и корневой id связи.
    owner = sign_in(client, db_session, email="merge-arrivals@example.com")
    merge_dorm = create_dormitory(client, "Слияние")
    source = create_employee(
        client,
        merge_dorm,
        fields={"full_name": "Семёнов Иван", "personnel_number": "Т-403-1", "phone": None},
    )["employee_id"]
    target = create_employee(
        client,
        merge_dorm,
        fields={"full_name": None, "personnel_number": "Т-403-2", "phone": None},
    )["employee_id"]
    legacy_merge(db_session, source, target, owner.id)
    merged = body(merge_dorm)
    merged["people"][0]["employee_id"] = source
    merged["people"][0]["full_name"] = ""
    merged_plan = client.post(API, json=merged)
    assert merged_plan.status_code == 201, merged_plan.text
    merged_json = merged_plan.json()
    assert merged_json["people"][0]["full_name"] == "Семёнов Иван"
    assert merged_json["employee_ids"] == {merged_json["people"][0]["id"]: target}


def legacy_arrived(client: TestClient, db: Session, plan: dict[str, Any]) -> dict[str, Any]:
    """Прежняя отметка прибытия до появления автоматического притока."""
    record = db.get(ArrivalPlan, plan["id"])
    assert record is not None
    person_id = plan["people"][0]["id"]
    record.visits.append(
        ArrivalVisit(
            person_id=person_id,
            lineage_id=str(uuid4()),
            employee_id=plan["employee_ids"].get(person_id),
            status="arrived",
            arrived_on=record.date,
            history=[
                {"action": "arrived", "date": plan["date"], "at": plan["date"] + "T09:00:00Z"}
            ],
        )
    )
    record.revision += 1
    db.commit()
    saved = client.get(f"{API}/{record.id}")
    assert saved.status_code == 200, saved.text
    assert saved.json()["workflow"][person_id]["status"] == "arrived"
    return saved.json()


def test_renamed_card_keeps_marked_person_editable(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    employee = create_employee(
        client,
        dorm,
        fields={"full_name": "Иванов Иван", "personnel_number": "Т-403-Р", "phone": None},
    )["employee_id"]
    payload = body(dorm)
    payload["count"] = 1
    payload["people"] = [
        {
            "id": str(uuid4()),
            "full_name": "",
            "employee_id": employee,
            "custom_values": {"shifts": "15"},
        }
    ]
    created = client.post(API, json=payload)
    assert created.status_code == 201, created.text
    plan = created.json()
    person = plan["people"][0]
    assert person["full_name"] == "Иванов Иван"
    marked_plan = legacy_arrived(client, db_session, plan)
    renamed = client.patch(
        f"/api/personnel/employees/{employee}", json={"full_name": "Иванов Иван Петрович"}
    )
    assert renamed.status_code == 200, renamed.text

    update = {
        **payload,
        "count": 1,
        "people": [{**person, "employee_id": employee, "custom_values": {"shifts": "18"}}],
        "revision": marked_plan["revision"],
    }
    edited = client.put(f"{API}/{plan['id']}", json=update)
    assert edited.status_code == 200, edited.text
    saved = edited.json()
    assert saved["people"][0]["full_name"] == "Иванов Иван Петрович"
    assert saved["employee_ids"] == {person["id"]: employee}
    assert saved["people"][0]["custom_values"] == {"shifts": "18", "personnel_number": "Т-403-Р"}


def test_replacing_marked_employee_with_same_name_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    first = create_employee(
        client,
        dorm,
        fields={"full_name": "Иванов Иван", "personnel_number": "Т-403-А", "phone": None},
    )["employee_id"]
    second = create_employee(
        client,
        dorm,
        fields={"full_name": "Иванов Иван", "personnel_number": "Т-403-Б", "phone": None},
    )["employee_id"]
    payload = body(dorm)
    payload["count"] = 1
    payload["people"] = [
        {
            "id": str(uuid4()),
            "full_name": "",
            "employee_id": first,
            "custom_values": {},
        }
    ]
    plan = client.post(API, json=payload).json()
    person = plan["people"][0]
    marked_plan = legacy_arrived(client, db_session, plan)

    update = {
        **payload,
        "count": 1,
        "people": [{**person, "employee_id": second}],
        "revision": marked_plan["revision"],
    }
    replaced = client.put(f"{API}/{plan['id']}", json=update)
    assert replaced.status_code == 409
    detail = "Нельзя удалить или заменить человека с отметками. Его история должна сохраниться."
    assert replaced.json() == {"detail": detail}


def test_bound_person_keeps_employee_id_when_full_name_edited(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    employee = create_employee(
        client,
        dorm,
        fields={"full_name": "Иванов Иван", "personnel_number": "Т-406-А", "phone": None},
    )["employee_id"]
    payload = body(dorm)
    payload["count"] = 1
    payload["people"] = [
        {
            "id": str(uuid4()),
            "full_name": "",
            "employee_id": employee,
            "custom_values": {"shifts": "15"},
        }
    ]
    created = client.post(API, json=payload)
    assert created.status_code == 201, created.text
    plan = created.json()
    person = plan["people"][0]
    assert plan["employee_ids"] == {person["id"]: employee}
    update = {
        "dormitory_id": dorm,
        "date": payload["date"],
        "count": 1,
        "people": [
            {
                "id": person["id"],
                "full_name": "Ручная подмена",
                "custom_values": {"shifts": "18"},
            }
        ],
        "custom_values": plan["custom_values"],
        "settings_revision": 0,
        "revision": plan["revision"],
    }
    edited = client.put(f"{API}/{plan['id']}", json=update)
    assert edited.status_code == 200, edited.text
    saved = edited.json()
    assert saved["employee_ids"] == {person["id"]: employee}
    assert saved["people"][0]["full_name"] == "Иванов Иван"
    assert saved["names"] == ["Иванов Иван"]
    assert saved["people"][0]["custom_values"] == {"shifts": "18", "personnel_number": "Т-406-А"}

    assert (
        client.patch(
            f"/api/personnel/employees/{employee}", json={"full_name": "Иванов Иван Петрович"}
        ).status_code
        == 200
    )
    update["revision"] = saved["revision"]
    update["people"][0]["full_name"] = "Старое имя"
    update["people"][0]["employee_id"] = employee
    renamed = client.put(f"{API}/{plan['id']}", json=update)
    assert renamed.status_code == 200, renamed.text
    result = renamed.json()
    assert result["employee_ids"] == {person["id"]: employee}
    assert result["people"][0]["full_name"] == "Иванов Иван Петрович"
    assert result["names"] == ["Иванов Иван Петрович"]


@pytest.mark.parametrize("visit_only", [True, False])
def test_bound_person_with_legacy_settlement_saves_after_card_rename(
    client: TestClient, db_session: Session, visit_only: bool
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    employee = create_employee(
        client,
        dorm,
        fields={"full_name": "Иванов Иван", "personnel_number": "Т-406-Б", "phone": None},
    )["employee_id"]
    payload = body(dorm)
    payload["count"] = 1
    payload["people"] = [
        {
            "id": str(uuid4()),
            "full_name": "",
            "employee_id": employee,
            "custom_values": {"shifts": "15"},
        }
    ]
    created = client.post(API, json=payload)
    assert created.status_code == 201, created.text
    plan = created.json()
    person = plan["people"][0]
    saved = legacy_arrived(client, db_session, plan)
    resident = Resident(dormitory_id=dorm, full_name="Иванов Иван", notes="Ранее заселён")
    db_session.add(resident)
    db_session.flush()
    row = db_session.get(ArrivalPlan, plan["id"])
    assert row
    visit = row.visits[0]
    if visit_only:
        assert row.people and visit.employee_id == employee
        row.people = [{k: v for k, v in row.people[0].items() if k != "employee_id"}]
    visit.status = "settled"
    visit.resident = resident
    visit.settlement = {"settlement_date": "2026-10-27", "arrival_values": plan["custom_values"]}
    db_session.commit()
    assert (
        client.patch(
            f"/api/personnel/employees/{employee}",
            json={"full_name": "Иванов Иван Петрович"},
        ).status_code
        == 200
    )
    update = {
        "dormitory_id": dorm,
        "date": payload["date"],
        "count": 1,
        "people": [
            {
                "id": person["id"],
                "full_name": "Старое имя",
                "custom_values": {"shifts": "15"},
            }
        ],
        "custom_values": plan["custom_values"],
        "settings_revision": 0,
        "revision": saved["revision"],
    }
    edited = client.put(f"{API}/{plan['id']}", json=update)
    assert edited.status_code == 200, edited.text
    result = edited.json()
    assert result["employee_ids"] == {person["id"]: employee}
    assert result["people"][0]["full_name"] == "Иванов Иван Петрович"

    changed = deepcopy(update)
    changed["revision"] = result["revision"]
    changed["people"][0]["custom_values"]["shifts"] = "20"
    assert client.put(f"{API}/{plan['id']}", json=changed).status_code == 409


def test_audit_masks_arrival_names_and_arbitrary_custom_values() -> None:
    data = {
        "names": ["Секретное Имя"],
        "people": [
            {"full_name": "Секретное Имя", "custom_values": {"arbitrary-id": "Личный текст"}}
        ],
    }
    masked = str(mask(data))
    assert "Секретное" not in masked
    assert "Личный текст" not in masked


def test_legacy_names_get_stable_rows_and_are_preserved_on_first_new_save(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    legacy = ArrivalPlan(
        dormitory_id=dorm, date=date(2026, 10, 27), count=3, names=["Первый", "Второй"], revision=7
    )
    db_session.add(legacy)
    db_session.commit()
    first = client.get("/api/personnel").json()["arrival_plans"][0]
    second = client.get("/api/personnel").json()["arrival_plans"][0]
    assert first["people"] == second["people"]
    assert [person["full_name"] for person in first["people"]] == ["Первый", "Второй", ""]
    payload = {
        key: first[key]
        for key in ("dormitory_id", "date", "count", "names", "people", "custom_values", "revision")
    }
    response = client.put(f"{API}/{legacy.id}", json={**payload, "settings_revision": 0})
    assert response.status_code == 200, response.text
    assert response.json()["names"] == ["Первый", "Второй"]
    assert response.json()["revision"] == 8
    db_session.refresh(legacy)
    assert legacy.people == first["people"]
