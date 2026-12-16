"""Отметки состояния и перенос одного человека из плана заездов."""

from copy import deepcopy
from datetime import UTC, datetime
from datetime import date as CalendarDate
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.arrival_plans import employee_is_planned
from app.arrival_settings import active_people, effective_people
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.personnel import group_ids, today


def person_of(plan: ArrivalPlan, person_id: str) -> dict[str, Any]:
    person = next((person for person in effective_people(plan) if person["id"] == person_id), None)
    if person is None:
        raise HTTPException(404, "Человек в плане заезда не найден")
    return person


def visit_of(plan: ArrivalPlan, person_id: str) -> ArrivalVisit | None:
    return next((visit for visit in plan.visits if visit.person_id == person_id), None)


def new_visit(plan: ArrivalPlan, person_id: str, lineage: str | None = None) -> ArrivalVisit:
    person = person_of(plan, person_id)
    if not person["full_name"].strip():
        raise HTTPException(422, "Сначала заполните ФИО человека в плане заезда")
    id = str(uuid4())
    visit = ArrivalVisit(
        id=id,
        person_id=person_id,
        lineage_id=lineage or id,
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


def mark(plan: ArrivalPlan, person_id: str, status: str, revision: int, actor_id: int) -> None:
    person_of(plan, person_id)
    visit = visit_of(plan, person_id)
    if visit and visit.status == status:
        return
    check_revision(plan, revision)
    if visit and visit.status == "moved":
        raise HTTPException(409, "Для этой записи уже выполнен перенос. Откройте новую дату.")
    if status != "expected" and visit and visit.status != "expected":
        raise HTTPException(409, "Сначала верните человека в ожидаемые")
    visit = visit or new_visit(plan, person_id)
    visit.status = status
    visit.arrived_on = today() if status == "arrived" else None
    history(visit, status, actor_id)
    plan.revision += 1


def ref(plan: ArrivalPlan, person_id: str) -> dict[str, Any]:
    return {
        "plan_id": plan.id,
        "person_id": person_id,
        "date": plan.date.isoformat(),
        "dormitory_id": plan.dormitory_id,
    }


def move(
    db: Session, plan: ArrivalPlan, person_id: str, date: CalendarDate, revision: int, actor_id: int
) -> ArrivalPlan:
    person = person_of(plan, person_id)
    visit = visit_of(plan, person_id)
    if (
        visit
        and visit.status == "moved"
        and visit.destination
        and visit.destination["date"] == date.isoformat()
    ):
        target = db.get(ArrivalPlan, visit.destination["plan_id"])
        if target is not None:
            return target
    check_revision(plan, revision)
    if date == plan.date:
        raise HTTPException(422, "Выберите другую дату заезда")
    if visit and visit.status not in ("expected", "no_show"):
        raise HTTPException(409, "Перенести можно человека, который ещё не прибыл")
    target = db.scalar(
        select(ArrivalPlan)
        .where(ArrivalPlan.dormitory_id == plan.dormitory_id, ArrivalPlan.date == date)
        .with_for_update()
    )
    visit = visit or new_visit(plan, person_id)
    returning = None
    if target is None:
        target = ArrivalPlan(
            id=str(uuid4()),
            dormitory_id=plan.dormitory_id,
            date=date,
            count=1,
            names=[],
            people=[],
            custom_values=deepcopy(plan.custom_values),
            revision=0,
        )
        db.add(target)
        target_people: list[dict[str, Any]] = []
    else:
        planned = active_people(target)
        if len(planned) >= 10000:
            raise HTTPException(422, "В целевом заезде уже 10 000 человек")
        if (employee_id := person.get("employee_id")) and employee_is_planned(
            target, group_ids(db, employee_id)
        ):
            raise HTTPException(409, "Этот сотрудник уже внесён в план выбранного дня")
        returning = next(
            (item for item in target.visits if item.lineage_id == visit.lineage_id), None
        )
        if returning and returning.status != "moved":
            raise HTTPException(
                409, "Этот человек уже есть в выбранном дне. Проверьте его предыдущий перенос."
            )
        target_people = deepcopy(effective_people(target))
        target.revision += 1
    new_person_id = returning.person_id if returning else str(uuid4())
    moved_person = {**deepcopy(person), "id": new_person_id}
    if returning:
        target_people = [
            moved_person if item["id"] == new_person_id else item for item in target_people
        ]
    else:
        target_people.append(moved_person)
    target.people = target_people
    target.count = len(target_people)
    target.names = [item["full_name"] for item in target_people if item["full_name"]]
    destination = returning or new_visit(target, new_person_id, visit.lineage_id)
    destination.status = "expected"
    destination.arrived_on = None
    destination.destination = None
    destination.previous_status = None
    destination.origin = ref(plan, person_id)
    history(destination, "rescheduled_from", actor_id, origin=destination.origin)
    visit.previous_status = visit.status
    visit.status = "moved"
    visit.destination = ref(target, new_person_id)
    history(visit, "moved", actor_id, destination=visit.destination)
    plan.revision += 1
    return target


def undo_move(
    db: Session, plan: ArrivalPlan, person_id: str, revision: int, actor_id: int
) -> tuple[ArrivalPlan, bool]:
    check_revision(plan, revision)
    visit = visit_of(plan, person_id)
    if visit is None or visit.status != "moved" or not visit.destination:
        raise HTTPException(409, "У этой записи нет действующего переноса")
    target = db.get(ArrivalPlan, visit.destination["plan_id"])
    destination = visit_of(target, visit.destination["person_id"]) if target else None
    if target is None or destination is None or destination.status != "expected":
        raise HTTPException(409, "В новой дате уже выполнено действие. Отменить перенос нельзя.")
    target_person = person_of(target, destination.person_id)
    if (employee_id := target_person.get("employee_id")) and employee_is_planned(
        plan, group_ids(db, employee_id)
    ):
        raise HTTPException(409, "Этот сотрудник уже внесён в план исходного дня")
    plan.people = [
        deepcopy(target_person) | {"id": person_id} if item["id"] == person_id else item
        for item in effective_people(plan)
    ]
    plan.names = [item["full_name"] for item in plan.people if item["full_name"]]
    target.people = [
        item for item in effective_people(target) if item["id"] != destination.person_id
    ]
    target.names = [item["full_name"] for item in target.people if item["full_name"]]
    target.visits.remove(destination)
    visit.status = visit.previous_status or "expected"
    history(
        visit,
        "undo_move",
        actor_id,
        destination=visit.destination,
        destination_history=destination.history,
    )
    visit.destination = None
    visit.previous_status = None
    plan.revision += 1
    if target.people:
        target.count = len(target.people)
        target.revision += 1
        return target, False
    db.delete(target)
    return target, True


def guard_edit(plan: ArrivalPlan, values: dict[str, Any]) -> None:
    if not plan.visits:
        return
    if values["date"] != plan.date or values["dormitory_id"] != plan.dormitory_id:
        raise HTTPException(
            409, "В заезде уже есть отметки. Переносите каждого человека отдельным действием."
        )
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
            changed = {
                key: value for key, value in before.items() if key != "full_name"
            } != {key: value for key, value in after.items() if key != "full_name"}
        if (
            visit.status == "moved"
            or (visit.status == "settled" and (visit.settlement or visit.resident_id))
        ) and changed:
            raise HTTPException(
                409, "Сведения перенесённого или заселённого человека доступны в связанной записи."
            )
