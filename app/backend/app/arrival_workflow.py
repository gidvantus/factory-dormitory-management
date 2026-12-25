"""Подтверждение приезда в общежитии и защита истории плана."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import HTTPException

from app.arrival_settings import effective_people, validate_plan_volume
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.personnel import today


def person_of(plan: ArrivalPlan, person_id: str) -> dict[str, Any]:
    person = next((person for person in effective_people(plan) if person["id"] == person_id), None)
    if person is None:
        raise HTTPException(404, "Человек в плане заезда не найден")
    return person


def visit_of(plan: ArrivalPlan, person_id: str) -> ArrivalVisit | None:
    return next((visit for visit in plan.visits if visit.person_id == person_id), None)


def new_visit(plan: ArrivalPlan, person_id: str, *, require_name: bool = True) -> ArrivalVisit:
    person = person_of(plan, person_id)
    if require_name and not person["full_name"].strip():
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


def editable_person(plan: ArrivalPlan, person_id: str, revision: int) -> dict[str, Any]:
    check_revision(plan, revision)
    visit = visit_of(plan, person_id)
    if visit and visit.status == "moved":
        raise HTTPException(409, "Сотрудник уже перенесён. Обновите план заездов.")
    if visit and (visit.status in ("arrived", "settled") or visit.resident_id or visit.settlement):
        raise HTTPException(409, "Приезд уже подтверждён в общежитии. Изменить его нельзя.")
    return person_of(plan, person_id)


def set_people(plan: ArrivalPlan, people: list[dict[str, Any]]) -> None:
    plan.people = people
    plan.names = [item["full_name"] for item in people if item["full_name"]]
    plan.count = len(people)
    plan.revision += 1


def remove_person(plan: ArrivalPlan, person_id: str) -> bool:
    """Возвращает True, если заезд опустел и должен быть удалён целиком."""
    remaining = [p for p in effective_people(plan) if p["id"] != person_id]
    if not remaining:
        return True
    if visit := visit_of(plan, person_id):
        plan.visits.remove(visit)
    set_people(plan, remaining)
    return False


def append_rescheduled(
    source: ArrivalPlan, target: ArrivalPlan, person: dict[str, Any], actor_id: int
) -> None:
    # У перемещённого человека остаётся история, но в исходном заезде нет
    # второй строки. Новый ID исключает столкновения при возврате на старую дату.
    person_id = str(uuid4())
    people = [*effective_people(target), {**person, "id": person_id}]
    validate_plan_volume(people, target.custom_values)
    set_people(target, people)
    previous = visit_of(source, person["id"])
    visit = new_visit(target, person_id, require_name=False)
    if previous:
        visit.lineage_id = previous.lineage_id
        visit.history = list(previous.history)
    visit.origin = {
        "plan_id": source.id,
        "person_id": person["id"],
        "dormitory_id": source.dormitory_id,
        "date": source.date.isoformat(),
    }
    history(visit, "rescheduled_from", actor_id, origin=visit.origin)


def cancel_person(plan: ArrivalPlan, person_id: str, actor_id: int) -> None:
    visit = visit_of(plan, person_id) or new_visit(plan, person_id, require_name=False)
    if visit.status != "cancelled":
        visit.status = "cancelled"
        history(visit, "cancelled", actor_id)
        plan.revision += 1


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
        # После переноса пустого места историю уже ведём, но карточку выбирают впервые.
        if (
            visit.status == "expected"
            and before
            and not before_employee
            and not before["full_name"].strip()
            and after_employee
        ):
            continue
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
        # Назначение менеджера не меняет историческое заселение.
        ignore = {"manager", "full_name"} if before_employee else {"manager"}
        changed = {key: value for key, value in before.items() if key not in ignore} != {
            key: value for key, value in after.items() if key not in ignore
        }
        if (
            visit.status == "moved"
            or (visit.status == "settled" and (visit.settlement or visit.resident_id))
        ) and changed:
            raise HTTPException(
                409, "Сведения перенесённого или заселённого человека доступны в связанной записи."
            )
