"""Общие данные плана заездов и источника общего отчёта."""

from collections.abc import Mapping
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.arrival_settings import active_people
from app.employee_names import employee_names
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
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
    db: Session | None = None,
    names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    people = active_people(plan)
    person_ids = {person["id"] for person in people}
    resolved = dict(names or {})
    if names is None and db is not None:
        resolved = employee_names(db, [person.get("employee_id") for person in people])
    exposed = []
    employee_ids: dict[str, Any] = {}
    for person in people:
        item = {key: value for key, value in person.items() if key != "employee_id"}
        employee_id = person.get("employee_id")
        # Ссылку на карточку отдаём только для найденной записи: отсутствующая
        # карточка оставляет строку текстом-снимком.
        if employee_id and str(employee_id) in resolved:
            if resolved[str(employee_id)]:
                item["full_name"] = resolved[str(employee_id)]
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


def plans_response(db: Session, plans: list[ArrivalPlan]) -> list[dict[str, Any]]:
    employee_ids = [
        person.get("employee_id")
        for plan in plans
        for person in active_people(plan)
        if person.get("employee_id")
    ]
    names = employee_names(db, employee_ids)
    return [plan_response(plan, names=names) for plan in plans]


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
    # Считаем и безымянные строки. Перенос и неявка исключаются; снимки людей не загружаем.
    excluded = (
        select(ArrivalVisit.plan_id, func.count().label("count"))
        .where(ArrivalVisit.status.in_(("moved", "no_show")))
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
