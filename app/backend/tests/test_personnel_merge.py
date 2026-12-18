"""Дубли карточек персонала: поиск, слияние и скрытие удалённых карточек (#423)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import personnel_merge as personnel_merge_module
from app.config import get_settings
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.inflow import PersonnelInflow
from app.models.organization import Organization
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import (
    Employee,
    EmployeeAlias,
    EmployeeEvent,
    EmployeeMerge,
    EmployeeNote,
    EmployeePlan,
)
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry
from app.personnel_merge import (
    CARD_NOT_FOUND_DETAIL,
    CHOOSE_CARDS_DETAIL,
    DUPLICATES_CHANGED_DETAIL,
    MERGE_REASON,
    MERGE_TITLE,
    MERGE_UNDO_UNSUPPORTED_DETAIL,
)
from tests.conftest import sign_in
from tests.test_reports import create_dormitory

API = "/api/personnel"
PLATFORM = "/api/platform/personnel"
SERVICE_TOKEN = "unit-test-operator-service-token"
HEADERS = {"X-Operator-Token": SERVICE_TOKEN}


@pytest.fixture
def operator_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPERATOR_SERVICE_TOKEN", SERVICE_TOKEN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def create_card(
    client: TestClient,
    *,
    full_name: str | None = "Иванов Иван Иванович",
    personnel_number: str = "0100",
    phone: str | None = "+7 900 000-00-00",
) -> str:
    payload: dict[str, object] = {"personnel_number": personnel_number}
    if full_name is not None:
        payload["full_name"] = full_name
    if phone is not None:
        payload["phone"] = phone
    response = client.post(f"{API}/employees", json=payload)
    assert response.status_code == 201, response.text
    return str(response.json()["employee_id"])


def get_duplicates(client: TestClient) -> dict:
    response = client.get(f"{PLATFORM}/duplicates", headers=HEADERS)
    assert response.status_code == 200, response.text
    return response.json()


def merge(client: TestClient, keep_id: str, remove_ids: list[str]):
    return client.post(
        f"{PLATFORM}/duplicates/merge",
        headers=HEADERS,
        json={"keep_id": keep_id, "remove_ids": remove_ids},
    )


LINK_MODELS = (
    Resident,
    PersonnelInflow,
    PersonnelOutflow,
    ArchiveEntry,
    CustomTabEntry,
    PaymentEntry,
    ArrivalVisit,
    EmployeeEvent,
    EmployeeAlias,
    EmployeeNote,
    EmployeePlan,
)


def assert_no_removed_references(db_session: Session, removed_ids: list[str]) -> None:
    """После слияния ни одна строка и ни один undone-merge не смотрит на удалённых."""
    db_session.expire_all()
    for model in LINK_MODELS:
        left = db_session.scalar(
            select(func.count()).select_from(model).where(model.employee_id.in_(removed_ids))
        )
        assert left == 0, model.__name__
    dangling = db_session.scalar(
        select(func.count())
        .select_from(EmployeeMerge)
        .join(Employee, Employee.id == EmployeeMerge.source_id)
        .where(
            EmployeeMerge.undone_at.is_not(None),
            Employee.merged_into_id == EmployeeMerge.target_id,
        )
    )
    assert dangling == 0


def test_groups_by_number_include_card_field_and_aliases(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    sign_in(client, db_session)
    first = create_card(client, full_name="Петров Сергей", personnel_number="0147")
    second = create_card(client, full_name="Петров С.М.", personnel_number="9000")
    db_session.add(
        EmployeeAlias(employee_id=second, field="personnel_number", value="0147", raw_value="0147")
    )
    db_session.commit()

    data = get_duplicates(client)

    groups = [group for group in data["by_number"] if group["value"] == "0147"]
    assert len(groups) == 1
    group = groups[0]
    assert group["organization_id"] > 0
    assert group["key"]
    cards = {card["id"]: card for card in group["cards"]}
    assert set(cards) == {first, second}
    assert cards[first]["personnel_number"] == "0147"
    assert cards[first]["alias_numbers"] == []
    assert cards[second]["personnel_number"] == "9000"
    assert cards[second]["alias_numbers"] == ["0147"]
    assert set(cards[second]["sources"]) == {
        "residents",
        "inflow",
        "outflow",
        "archive",
        "custom",
        "payments",
    }


def test_groups_by_normalized_name_and_by_number(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    sign_in(client, db_session)
    first = create_card(client, full_name="Иванова Анна", personnel_number="0201")
    second = create_card(client, full_name=" иванова   анна ", personnel_number="0202")

    data = get_duplicates(client)

    name_groups = data["by_name"]
    assert len(name_groups) == 1
    assert {card["id"] for card in name_groups[0]["cards"]} == {first, second}
    assert data["by_number"] == []


def test_organization_separation_and_archived_card_flag(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    first = create_card(client, full_name="Первый Пётр", personnel_number="0300")
    second = create_card(client, full_name="Второй Пётр", personnel_number="0301")
    db_session.add(
        EmployeeAlias(employee_id=second, field="personnel_number", value="0300", raw_value="0300")
    )
    db_session.commit()
    row = client.post(
        f"{API}/rows",
        json={
            "dormitory_id": dorm,
            "table_key": "residents",
            "employee_id": first,
            "values": {},
        },
    )
    assert row.status_code == 201, row.text
    # Общежитие только с первой карточкой: после архивации она скрыта из «Персонала»,
    # но обязана остаться в списке дублей с признаком `is_archived`.
    assert client.patch(f"/api/dormitories/{dorm}", json={"is_archived": True}).status_code == 200

    other_org = Organization(name="Чужая организация")
    db_session.add(other_org)
    db_session.flush()
    outsider = Employee(
        organization_id=other_org.id,
        full_name="Первый Пётр",
        personnel_number="0300",
        identity_status="confirmed",
    )
    db_session.add(outsider)
    db_session.commit()

    data = get_duplicates(client)

    groups = [group for group in data["by_number"] if group["value"] == "0300"]
    assert len(groups) == 1
    group = groups[0]
    assert {card["id"] for card in group["cards"]} == {first, second}
    assert outsider.id not in {card["id"] for card in group["cards"]}
    cards = {card["id"]: card for card in group["cards"]}
    assert cards[first]["is_archived"] is True
    assert cards[first]["sources"]["residents"] == 1
    assert cards[second]["is_archived"] is False
    by_name_ids = {card["id"] for item in data["by_name"] for card in item["cards"]}
    assert outsider.id not in by_name_ids


def test_merge_moves_all_references_hides_removed_cards_and_undo_is_refused(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    user = sign_in(client, db_session)
    dorm = create_dormitory(client)
    keep = create_card(
        client, full_name="Семёнов Иван", personnel_number="0500", phone="+7 900 111-22-33"
    )
    remove = create_card(client, full_name=None, personnel_number="0501", phone=None)
    db_session.add(
        EmployeeAlias(employee_id=remove, field="personnel_number", value="0500", raw_value="0500")
    )
    db_session.commit()
    organization_id = user.active_organization_id
    assert organization_id is not None
    today = date.today()

    resident_keep = Resident(
        employee_id=keep,
        dormitory_id=dorm,
        full_name="Семёнов Иван",
        personnel_number="0500",
        phone="+7 900 111-22-33",
    )
    resident_remove = Resident(
        employee_id=remove,
        dormitory_id=dorm,
        full_name="Семёнов И.И.",
        personnel_number="0500",
        phone="+7 900 444-55-66",
    )
    inflow = PersonnelInflow(
        employee_id=remove,
        dormitory_id=dorm,
        full_name="Семёнов И.И.",
        personnel_number="0500",
    )
    outflow = PersonnelOutflow(
        employee_id=remove,
        dormitory_id=dorm,
        full_name="Семёнов И.И.",
        personnel_number="0500",
    )
    archive = ArchiveEntry(employee_id=remove, dormitory_id=dorm)
    tab = CustomTab(dormitory_id=dorm, name="Дополнительная")
    db_session.add_all([resident_keep, resident_remove, inflow, outflow, archive, tab])
    db_session.flush()
    custom = CustomTabEntry(employee_id=remove, dormitory_id=dorm, tab_id=tab.id)
    payment = PaymentEntry(dormitory_id=dorm, kind="advance", employee_id=remove)
    plan = ArrivalPlan(dormitory_id=dorm, date=today, count=1, names=["Семёнов И.И."])
    db_session.add_all([custom, payment, plan])
    db_session.flush()
    visit = ArrivalVisit(
        plan_id=plan.id,
        person_id="person-1",
        lineage_id="lineage-1",
        employee_id=remove,
    )
    note = EmployeeNote(employee_id=remove, text="Заметка о дубле")
    employee_plan = EmployeePlan(employee_id=remove, kind="next", date=today, dormitory_id=dorm)
    event_row = EmployeeEvent(
        employee_id=remove,
        kind="identity",
        title="Ручное событие дубля",
        happened_on=today,
    )
    child = Employee(
        organization_id=organization_id,
        full_name="Дочерняя Карточка",
        personnel_number="0501",
        identity_status="confirmed",
        merged_into_id=remove,
    )
    db_session.add_all(
        [
            visit,
            note,
            employee_plan,
            event_row,
            child,
        ]
    )
    db_session.commit()
    remove_uuid = remove
    keep_uuid = keep
    # Считаем события удаляемой карточки до слияния: туда входит и событие создания.
    events_before = db_session.scalar(
        select(func.count())
        .select_from(EmployeeEvent)
        .where(EmployeeEvent.employee_id == remove_uuid)
    )
    assert events_before is not None and events_before >= 2

    response = merge(client, keep_uuid, [remove_uuid])

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["kept_id"] == keep_uuid
    assert body["removed_ids"] == [remove_uuid]
    moved = body["moved"]
    assert moved["residents"] == 1
    assert moved["inflow"] == 1
    assert moved["outflow"] == 1
    assert moved["archive"] == 1
    assert moved["custom"] == 1
    assert moved["payments"] == 1
    assert moved["events"] == events_before
    assert moved["notes"] == 1
    assert moved["plans"] == 1
    assert moved["arrivals"] == 1
    assert moved["aliases"] == 1
    db_session.expire_all()
    removed_card = db_session.get(Employee, remove_uuid)
    kept_card = db_session.get(Employee, keep_uuid)
    assert removed_card is not None and kept_card is not None
    assert removed_card.merged_into_id == keep_uuid
    assert kept_card.merged_into_id is None
    operation = db_session.scalar(
        select(EmployeeMerge).where(EmployeeMerge.source_id == remove_uuid)
    )
    assert operation is not None
    assert operation.target_id == keep_uuid
    assert operation.reason == MERGE_REASON
    assert db_session.get(Employee, child.id).merged_into_id == keep_uuid  # type: ignore[union-attr]
    for model in (
        Resident,
        PersonnelInflow,
        PersonnelOutflow,
        ArchiveEntry,
        CustomTabEntry,
        PaymentEntry,
        ArrivalVisit,
        EmployeeEvent,
        EmployeeAlias,
        EmployeeNote,
        EmployeePlan,
    ):
        left = db_session.scalar(
            select(func.count()).select_from(model).where(model.employee_id == remove_uuid)
        )
        assert left == 0, model.__name__
    # Строка keep синхронизирована с карточкой после слияния.
    synced = db_session.get(Resident, resident_keep.id)
    assert synced is not None
    assert synced.full_name == "Семёнов Иван"
    assert synced.personnel_number == "0500"
    assert synced.phone == "+7 900 111-22-33"
    aliases = db_session.execute(
        select(EmployeeAlias.field, EmployeeAlias.value).where(
            EmployeeAlias.employee_id == keep_uuid
        )
    ).all()
    assert len(aliases) == len(set(aliases))
    merged_event = db_session.scalar(
        select(EmployeeEvent)
        .where(
            EmployeeEvent.employee_id == keep_uuid,
            EmployeeEvent.title == MERGE_TITLE,
        )
        .order_by(EmployeeEvent.id.desc())
    )
    assert merged_event is not None
    assert merged_event.snapshot["keep_id"] == keep_uuid
    assert merged_event.snapshot["removed_ids"] == [remove_uuid]
    assert merged_event.snapshot["moved"]["residents"] == 1
    assert_no_removed_references(db_session, [remove_uuid])

    # Группа исчезает, а удалённая карточка не находится ни в списке, ни в поиске.
    assert get_duplicates(client)["by_number"] == []
    listed = client.get(f"{API}/employees").json()["items"]
    assert keep_uuid in {item["id"] for item in listed}
    assert remove_uuid not in {item["id"] for item in listed}
    lookup = client.get(f"{API}/lookup", params={"query": "Семёнов"}).json()
    assert [item["id"] for item in lookup["items"]] == [keep_uuid]

    undo = client.post(f"{API}/merges/{operation.id}/undo")
    assert undo.status_code == 409
    assert undo.json() == {"detail": MERGE_UNDO_UNSUPPORTED_DETAIL}
    db_session.expire_all()
    still_merged = db_session.get(Employee, remove_uuid)
    assert still_merged is not None and still_merged.merged_into_id == keep_uuid


def test_merge_fills_empty_fields_and_records_conflict_warnings(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    user = sign_in(client, db_session)
    dorm = create_dormitory(client)
    organization_id = user.active_organization_id
    assert organization_id is not None

    empty_keep = Employee(
        organization_id=organization_id,
        full_name="Иванов Иван",
        personnel_number=None,
        phone=None,
        identity_status="confirmed",
    )
    first = Employee(
        organization_id=organization_id,
        full_name="Иванов Иван",
        personnel_number="0300",
        phone="+7 900 000-00-01",
        identity_status="confirmed",
    )
    second = Employee(
        organization_id=organization_id,
        full_name="Иванов Иван",
        personnel_number="0300",
        phone="+7 900 000-00-01",
        identity_status="confirmed",
    )
    db_session.add_all([empty_keep, first, second])
    db_session.flush()
    resident = Resident(
        employee_id=first.id,
        dormitory_id=dorm,
        full_name="Старое ФИО",
        personnel_number="0000",
        phone="+7 000",
    )
    db_session.add(resident)
    db_session.commit()

    response = merge(client, empty_keep.id, [first.id, second.id])

    assert response.status_code == 200, response.text
    assert_no_removed_references(db_session, [first.id, second.id])
    db_session.expire_all()
    kept = db_session.get(Employee, empty_keep.id)
    assert kept is not None
    assert kept.full_name == "Иванов Иван"
    assert kept.personnel_number == "0300"
    assert kept.phone == "+7 900 000-00-01"
    synced = db_session.get(Resident, resident.id)
    assert synced is not None
    assert synced.full_name == "Иванов Иван"
    assert synced.personnel_number == "0300"
    assert synced.phone == "+7 900 000-00-01"

    conflict_keep = Employee(
        organization_id=organization_id,
        full_name="Петров Пётр",
        personnel_number="0400",
        phone=None,
        identity_status="confirmed",
    )
    conflict_remove = Employee(
        organization_id=organization_id,
        full_name="Сидоров Сидор",
        personnel_number="0400",
        phone="+7 900 000-00-02",
        identity_status="confirmed",
    )
    third = Employee(
        organization_id=organization_id,
        full_name="Кузнецов Кузьма",
        personnel_number="0400",
        phone="+7 900 000-00-03",
        identity_status="confirmed",
    )
    db_session.add_all([conflict_keep, conflict_remove, third])
    db_session.commit()

    merged = merge(client, conflict_keep.id, [conflict_remove.id, third.id])
    assert merged.status_code == 200, merged.text
    db_session.expire_all()
    kept_conflict = db_session.get(Employee, conflict_keep.id)
    assert kept_conflict is not None
    assert kept_conflict.full_name == "Петров Пётр"
    assert kept_conflict.phone is None
    event = db_session.scalar(
        select(EmployeeEvent)
        .where(
            EmployeeEvent.employee_id == conflict_keep.id,
            EmployeeEvent.title == MERGE_TITLE,
        )
        .order_by(EmployeeEvent.id.desc())
    )
    assert event is not None
    assert event.snapshot["warnings"]


def test_merge_errors_422_404_and_stale_composition_409(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    sign_in(client, db_session)
    first = create_card(client, full_name="Первый", personnel_number="0600")
    second = create_card(client, full_name="Второй", personnel_number="0601")
    db_session.add(
        EmployeeAlias(employee_id=second, field="personnel_number", value="0600", raw_value="0600")
    )
    db_session.commit()

    for body in (
        {"keep_id": first, "remove_ids": []},
        {"keep_id": first, "remove_ids": [first, second]},
        {"keep_id": "", "remove_ids": [second]},
        {"keep_id": first},
        {},
    ):
        failed = client.post(f"{PLATFORM}/duplicates/merge", headers=HEADERS, json=body)
        assert failed.status_code == 422, body
        assert failed.json() == {"detail": CHOOSE_CARDS_DETAIL}

    missing = merge(client, "no-such-card", [second])
    assert missing.status_code == 404
    assert missing.json() == {"detail": CARD_NOT_FOUND_DETAIL}
    missing_remove = merge(client, first, ["no-such-card"])
    assert missing_remove.status_code == 404
    assert missing_remove.json() == {"detail": CARD_NOT_FOUND_DETAIL}

    outsider = create_card(client, full_name="Третий", personnel_number="0700")
    not_same_group = merge(client, first, [outsider])
    assert not_same_group.status_code == 409
    assert not_same_group.json() == {"detail": DUPLICATES_CHANGED_DETAIL}

    # Состав группы уже изменился: появился третий дубль, а запрос старый.
    third = create_card(client, full_name="Третий дубль", personnel_number="0602")
    db_session.add(
        EmployeeAlias(employee_id=third, field="personnel_number", value="0600", raw_value="0600")
    )
    db_session.commit()
    stale = merge(client, first, [second])
    assert stale.status_code == 409
    assert stale.json() == {"detail": DUPLICATES_CHANGED_DETAIL}
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(EmployeeMerge)
            .where(EmployeeMerge.reason == MERGE_REASON)
        )
        == 0
    )
    assert merge(client, first, [second, third]).status_code == 200
    assert_no_removed_references(db_session, [second, third])


def test_merge_refuses_cards_of_different_organizations_with_409(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    first = create_card(client, full_name="Первый", personnel_number="0800")
    other_org = Organization(name="Другая организация")
    db_session.add(other_org)
    db_session.flush()
    outsider = Employee(
        organization_id=other_org.id,
        full_name="Первый",
        personnel_number="0800",
        identity_status="confirmed",
    )
    db_session.add(outsider)
    db_session.commit()

    response = merge(client, first, [outsider.id])

    assert response.status_code == 409
    assert response.json() == {"detail": DUPLICATES_CHANGED_DETAIL}
    db_session.expire_all()
    assert db_session.get(Employee, outsider.id).merged_into_id is None  # type: ignore[union-attr]
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(EmployeeMerge)
            .where(EmployeeMerge.reason == MERGE_REASON)
        )
        == 0
    )


def test_merge_takes_global_then_organization_lock(
    client: TestClient,
    db_session: Session,
    operator_token: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    keep = create_card(client, full_name="Первый", personnel_number="0900")
    remove = create_card(client, full_name="Второй", personnel_number="0901")
    db_session.add(
        EmployeeAlias(employee_id=remove, field="personnel_number", value="0900", raw_value="0900")
    )
    db_session.commit()
    calls: list[object] = []
    monkeypatch.setattr(
        personnel_merge_module, "identity_lock", lambda _db: calls.append("identity")
    )
    monkeypatch.setattr(
        personnel_merge_module,
        "organization_identity_lock",
        lambda _db, organization: calls.append(("organization", organization)),
    )

    response = merge(client, keep, [remove])

    assert response.status_code == 200, response.text
    assert calls == ["identity", ("organization", user.active_organization_id)]
