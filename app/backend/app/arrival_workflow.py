"""Подтверждение приезда в общежитии и защита истории плана."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import HTTPException

from app.arrival_settings import effective_people
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.personnel import today


def person_of(plan: ArrivalPlan, person_id: str) -> dict[str, Any]:
    person = next((person for person in effective_people(plan) if person["id"] == person_id), None)
    if person is None:
        raise HTTPException(404, "Человек в плане заезда не найден")
    return person


def visit_of(plan: ArrivalPlan, person_id: str) -> ArrivalVisit | None:
    return next((visit for visit in plan.visits if visit.person_id == person_id), None)


def new_visit(plan: ArrivalPlan, person_id: str) -> ArrivalVisit:
    person = person_of(plan, person_id)
    if not person["full_name"].strip():
        raise HTTPException(422, "Сначала заполните ФИО человека в плане заезда")
    id = str(uuid4())
    visit = ArrivalVisit(
        id=id,
        person_id=person_id,
        lineage_id=id,
        status="expected",
        employee_id=person.get("employee_id"),
        history=[],
    )
    plan.visits.append(visit)
    return visit


def check_revision(plan: ArrivalPlan, revision: int) -> None:
    if plan.revision != revision:
        raise HTTPException(409, "План уже изменён. Обновите запись перед действием.")


def history(visit: ArrivalVisit, action: str, actor_id: int, **values: Any) -> None:
    visit.history = [
        *visit.history,
        {
            "action": action,
            "at": datetime.now(UTC).isoformat(),
            "date": today().isoformat(),
            "actor_id": actor_id,
            **values,
        },
    ]


def mark(
    plan: ArrivalPlan,
    person_id: str,
    status: Literal["arrived", "no_show"],
    revision: int,
    actor_id: int,
    *,
    inflow_id: int | None = None,
) -> None:
    check_revision(plan, revision)
    visit = visit_of(plan, person_id) or new_visit(plan, person_id)
    if visit.status != "expected" and not (visit.status == "no_show" and status == "arrived"):
        raise HTTPException(409, "Сотрудник уже отмечен. Обновите список заездов.")
    visit.status = status
    visit.arrived_on = today() if status == "arrived" else None
    history(visit, status, actor_id, **({"inflow_id": inflow_id} if inflow_id else {}))
    plan.revision += 1


def guard_edit(plan: ArrivalPlan, values: dict[str, Any]) -> None:
    if not plan.visits:
        return
    if values["date"] != plan.date or values["dormitory_id"] != plan.dormitory_id:
        raise HTTPException(409, "В заезде уже есть отметки. Изменить дату или общежитие нельзя.")
    old = {person["id"]: person for person in effective_people(plan)}
    new = {person["id"]: person for person in values["people"]}
    for visit in plan.visits:
        if visit.status == "moved":
            if visit.person_id in new:
                raise HTTPException(409, "Перенесённый человек уже находится в другой дате.")
            continue
        before, after = old.get(visit.person_id), new.get(visit.person_id)
        before_employee = before.get("employee_id") if before else None
        after_employee = after.get("employee_id") if after else None
        if (
            not after
            or not before
            or before_employee != after_employee
            or (not before_employee and after["full_name"] != before["full_name"])
        ):
            raise HTTPException(
                409,
                "Нельзя удалить или заменить человека с отметками. Его история должна сохраниться.",
            )
        changed = before != after
        if changed and before_employee:
            # Имя привязанного человека берётся из карточки: его переименование
            # не должно блокировать сохранение отметок, остальные поля сравниваем.
            changed = {key: value for key, value in before.items() if key != "full_name"} != {
                key: value for key, value in after.items() if key != "full_name"
            }
        if (
            visit.status == "moved"
            or (visit.status == "settled" and (visit.settlement or visit.resident_id))
        ) and changed:
            raise HTTPException(
                409, "Сведения перенесённого или заселённого человека доступны в связанной записи."
            )
