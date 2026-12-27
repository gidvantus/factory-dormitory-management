"""Общие данные плана заездов и источника общего отчёта."""

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.arrival_settings import active_people, configuration_for
from app.employee_names import arrival_identities
from app.models.arrival_plan import ArrivalPlan, ArrivalSettings, ArrivalVisit
from app.models.dormitory import Dormitory


def employee_is_planned(plan: ArrivalPlan, member_ids: list[str]) -> bool:
    people = active_people(plan)
    if any(person.get("employee_id") in member_ids for person in people):
        return True
    active_ids = {person["id"] for person in people}
    return any(
        visit.person_id in active_ids and visit.employee_id in member_ids for visit in plan.visits
    )


def plan_response(
    plan: ArrivalPlan,
    cards: dict[str, dict[str, Any]],
    card_fields: dict[str, str],
) -> dict[str, Any]:
    people = active_people(plan)
    person_ids = {person["id"] for person in people}
    exposed = []
    employee_ids: dict[str, str] = {}
    manager_names: dict[str, str] = {}
    manager_ids: dict[str, int] = {}
    for person in people:
        item = dict(person)
        if manager := item.pop("manager", None):
            manager_names[person["id"]] = manager["full_name"]
            manager_ids[person["id"]] = manager["id"]
        employee_id = item.pop("employee_id", None)
        if employee_id and employee_id in cards:
            card = cards[employee_id]
            name = " ".join((card["full_name"] or "").split())
            item["full_name"] = name or person["full_name"]
            # Не меняем сохранённый снимок. Очищенное в карточке значение
            # больше не должно показываться из старого столбца заезда.
            values = dict(person.get("custom_values") or {})
            for field_id, source in card_fields.items():
                value = (card[source] or "").strip()
                if value:
                    values[field_id] = value
                else:
                    values.pop(field_id, None)
            item["custom_values"] = values
            employee_ids[person["id"]] = employee_id
        exposed.append(item)
    return {
        "id": plan.id,
        "dormitory_id": plan.dormitory_id,
        "date": plan.date.isoformat(),
        "count": len(people),
        "names": [person["full_name"] for person in exposed if person["full_name"]],
        "people": exposed,
        "employee_ids": employee_ids,
        "manager_names": manager_names,
        "manager_ids": manager_ids,
        "custom_values": plan.custom_values or {},
        "revision": plan.revision,
        "workflow": {
            visit.person_id: {
                # Прежние отметки заселения показываем как прибытие; история и связи сохраняются.
                "status": "arrived" if visit.status == "settled" else visit.status,
                "arrived_on": visit.arrived_on.isoformat() if visit.arrived_on else None,
                "origin": visit.origin,
                "destination": visit.destination,
                "history": visit.history,
                "settlement": visit.settlement,
                "employee_id": visit.employee_id,
                "resident": {"id": visit.resident.id, "dormitory_id": visit.resident.dormitory_id}
                if visit.resident
                else None,
            }
            for visit in plan.visits
            if visit.person_id in person_ids
        },
    }


def plan_cards(
    db: Session, plans: list[ArrivalPlan], *, include_fields: bool = False
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    employee_ids = {
        person["employee_id"]
        for plan in plans
        for person in plan.people or []
        if person.get("employee_id")
    }
    employee_ids.update(
        visit.employee_id for plan in plans for visit in plan.visits if visit.employee_id
    )
    if not plans or (not employee_ids and not include_fields):
        return {}, {}
    # Все выдачи плана ограничены общежитиями одной организации.
    organization_id = db.scalars(
        select(Dormitory.organization_id)
        .where(Dormitory.id.in_({plan.dormitory_id for plan in plans}))
        .distinct()
    ).one()
    settings = configuration_for(db.get(ArrivalSettings, organization_id))
    fields = {
        field["id"]: field["employeeField"]
        for field in settings["fields"]
        if field.get("employeeField")
    }
    return arrival_identities(db, employee_ids, organization_id), fields


def plans_response(db: Session, plans: list[ArrivalPlan]) -> list[dict[str, Any]]:
    cards, fields = plan_cards(db, plans)
    return [plan_response(plan, cards, fields) for plan in plans]


def active_arrivals(
    db: Session, dormitory_ids: list[int], start: date | None = None, end: date | None = None
) -> list[dict[str, Any]]:
    """Планы заездов по действующим общежитиям области `dormitory_ids`.

    Область обязательна: `None` здесь означал бы «все общежития всех
    организаций», а такой выборки у кабинета быть не должно.
    """
    statement = (
        select(ArrivalPlan)
        .join(Dormitory)
        .where(
            Dormitory.is_archived.is_(False),
            ArrivalPlan.dormitory_id.in_(dormitory_ids),
        )
        .order_by(ArrivalPlan.date, ArrivalPlan.dormitory_id)
    )
    if start is not None:
        statement = statement.where(ArrivalPlan.date >= start)
    if end is not None:
        statement = statement.where(ArrivalPlan.date <= end)
    return plans_response(db, list(db.scalars(statement)))


def report_arrivals(db: Session, dormitory_id: int, start: date, end: date) -> dict[date, int]:
    # Безымянные места учитываются. Исключаем неявки, отмены и старые переносы.
    excluded = (
        select(ArrivalVisit.plan_id, func.count().label("count"))
        .where(ArrivalVisit.status.in_(("moved", "no_show", "cancelled")))
        .group_by(ArrivalVisit.plan_id)
        .subquery()
    )
    rows = db.execute(
        select(ArrivalPlan.date, ArrivalPlan.count - func.coalesce(excluded.c.count, 0))
        .outerjoin(excluded, excluded.c.plan_id == ArrivalPlan.id)
        .where(
            ArrivalPlan.dormitory_id == dormitory_id,
            ArrivalPlan.date >= start,
            ArrivalPlan.date <= end,
        )
    )
    return dict(rows.tuples().all())
