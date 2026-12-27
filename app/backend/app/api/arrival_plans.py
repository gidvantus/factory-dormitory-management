"""Добавление и исправление планового количества приезжающих."""

from datetime import date, timedelta
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import arrival_workflow as workflow
from app.access import (
    SUBSCRIBED_USER_RESPONSES,
    SubscribedUser,
    own_dormitory,
    role_dormitories,
    scoped_dormitories,
)
from app.api.organization import Membership
from app.arrival_plans import active_arrivals, employee_is_planned, plans_response
from app.arrival_settings import (
    active_people,
    arrival_managers,
    effective_people,
    lock_configuration,
    manager_snapshot,
    plan_values,
    save_settings,
    settings_response,
    validate_plan_volume,
)
from app.db import get_db
from app.employee_arrival import employee_arrival_values
from app.employee_names import load_employee_chains
from app.models.arrival_plan import ArrivalPlan
from app.models.dormitory import Dormitory
from app.models.personnel import Employee
from app.occupancy import require_not_occupied
from app.personnel import (
    employee_group_in_scope,
    employee_in_scope,
    event,
    group_identities,
    group_ids,
    group_of,
    today,
)
from app.schemas.arrival_settings import ArrivalSettingsInput
from app.schemas.arrival_workflow import ArrivalPersonAction, RescheduleArrival
from app.schemas.personnel import ArrivalInput, ArrivalUpdate, EmployeeArrivalInput
from app.table_data import lock_dormitory

router = APIRouter(
    prefix="/personnel/arrivals", tags=["personnel"], responses=SUBSCRIBED_USER_RESPONSES
)
DbSession = Annotated[Session, Depends(get_db)]


@router.get("")
def list_arrivals(
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
    dormitory_id: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
) -> dict[str, Any]:
    start = from_date or today()
    end = to_date or start + timedelta(days=6)
    if start > end or (end - start).days > 365:
        raise HTTPException(422, "Выберите период не длиннее года")
    if dormitory_id is not None:
        own_dormitory(db, dormitory_id, membership)
    dormitories = [dorm for dorm in role_dormitories(db, membership) if not dorm.is_archived]
    ids = [dorm.id for dorm in dormitories if dormitory_id is None or dorm.id == dormitory_id]
    return {
        "today": today(),
        "from": start,
        "to": end,
        "dormitories": [
            {"id": d.id, "name": d.name, "client_name": d.client_name, "is_archived": False}
            for d in dormitories
        ],
        "arrival_plans": active_arrivals(db, ids, start, end),
        "arrival_settings": settings_response(db, membership.organization_id),
        "arrival_managers": arrival_managers(db, membership.organization_id),
    }


def writable_dormitory(db: Session, dormitory_id: int, membership: Membership) -> Dormitory:
    """Общежитие организации из сессии, готовое к правке плана заездов.

    Порядок проверок: сначала права, потом блокировка. Чужое общежитие отвечает
    тем же `404`, что и несуществующее, и не блокируется.
    """
    dorm = own_dormitory(db, dormitory_id, membership)
    lock_dormitory(db, dormitory_id)
    if dorm.is_archived:
        raise HTTPException(409, "План заездов доступен только для действующих общежитий")
    return dorm


def get_plan(db: Session, plan_id: UUID, membership: Membership) -> ArrivalPlan:
    plan = db.scalar(
        select(ArrivalPlan)
        .join(Dormitory)
        .where(
            ArrivalPlan.id == str(plan_id), Dormitory.organization_id == membership.organization_id
        )
        .with_for_update(of=ArrivalPlan)
    )
    if plan is None:
        raise HTTPException(404, "Запись плана не найдена")
    return plan


def employee_root(employees: dict[str, Employee], employee_id: str) -> Employee:
    current = employees.get(employee_id)
    if current is None:
        raise HTTPException(404, "Карточка сотрудника не найдена")
    seen: set[str] = set()
    while current.merged_into_id:
        if current.id in seen:
            raise HTTPException(409, "Обнаружена некорректная связь карточек")
        seen.add(current.id)
        target = employees.get(current.merged_into_id)
        if target is None:
            raise HTTPException(409, "Связанная карточка не найдена")
        current = target
    return current


def apply_employee_cards(
    db: Session,
    membership: Membership,
    people: list[dict[str, Any]],
) -> None:
    """Проверить карточки и сохранить снимок ФИО для истории заезда.

    Повтор одного сотрудника (с учётом группы слияния) в заезде запрещён.
    Строки без `employee_id` остаются ручными и проверяются как раньше.
    Карточки, группы и права читаются пачкой: запросов не больше, чем
    различных групп и волн слияния, а не по несколько на каждого человека.
    """
    requested: list[str] = []
    for person in people:
        employee_id = person.get("employee_id")
        if employee_id:
            requested.append(str(employee_id))
        else:
            person.pop("employee_id", None)
    if not requested:
        return
    chains = load_employee_chains(db, requested)
    roots = {employee_id: employee_root(chains, employee_id) for employee_id in requested}
    groups: dict[str, list[str]] = {}
    for root_id in dict.fromkeys(root.id for root in roots.values()):
        groups[root_id] = group_of(db, chains[root_id])
    all_members = {member_id for ids in groups.values() for member_id in ids}
    members = {
        item.id: item for item in db.scalars(select(Employee).where(Employee.id.in_(all_members)))
    }
    group_roots = {member_id: root_id for root_id, ids in groups.items() for member_id in ids}
    identities = group_identities(members, group_roots)
    dormitories = [dorm.id for dorm in scoped_dormitories(db, membership.organization_id)]
    allowed: dict[str, bool] = {}
    seen: set[str] = set()
    for person in people:
        employee_id = person.get("employee_id")
        if not employee_id:
            continue
        root = roots[str(employee_id)]
        if root.id not in allowed:
            ids = groups[root.id]
            known = {
                members[member_id].organization_id
                for member_id in ids
                if members[member_id].organization_id is not None
            }
            organization_id = membership.organization_id
            if known - {organization_id}:
                ok = False
            elif organization_id in known:
                ok = True
            else:
                ok = employee_group_in_scope(db, ids, dormitories)
            if not ok:
                raise HTTPException(404, "Карточка сотрудника не найдена")
            allowed[root.id] = True
        identity = identities[root.id]
        full_name = " ".join(str(identity.get("full_name") or "").split())
        if not full_name or len(full_name) > 255 or "\x00" in full_name:
            raise HTTPException(422, "Заполните ФИО в карточке сотрудника")
        if root.id in seen:
            raise HTTPException(409, "Этот сотрудник уже есть в заезде")
        seen.add(root.id)
        person["employee_id"] = root.id
        person["full_name"] = full_name


def ensure_people_free(
    db: Session,
    people: list[dict[str, Any]],
    dormitory_id: int,
    *,
    exclude_plan_id: str | None = None,
) -> None:
    """Не сохранять в план заезда сотрудника, занятого в другом общежитии (#422)."""
    for person in people:
        employee_id = person.get("employee_id")
        if employee_id:
            require_not_occupied(
                db, str(employee_id), dormitory_id, exclude_plan_id=exclude_plan_id
            )


def commit_plan(db: Session, plan: ArrivalPlan) -> dict[str, Any]:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            409, "На эту дату уже есть план для общежития. Отредактируйте его."
        ) from exc
    db.refresh(plan)
    return plans_response(db, [plan])[0]


@router.get("/settings")
def get_arrival_settings(
    _user: SubscribedUser, membership: Membership, db: DbSession
) -> dict[str, Any]:
    return settings_response(db, membership.organization_id)


@router.put("/settings")
def update_arrival_settings(
    payload: ArrivalSettingsInput, _user: SubscribedUser, membership: Membership, db: DbSession
) -> dict[str, Any]:
    return save_settings(db, membership.organization_id, payload)


@router.post("", status_code=201)
def create_arrival(
    payload: ArrivalInput, user: SubscribedUser, membership: Membership, db: DbSession
) -> dict[str, Any]:
    config = lock_configuration(db, membership.organization_id)
    writable_dormitory(db, payload.dormitory_id, membership)
    existing = db.scalar(
        select(ArrivalPlan.id).where(
            ArrivalPlan.dormitory_id == payload.dormitory_id,
            ArrivalPlan.date == payload.date,
        )
    )
    if existing:
        raise HTTPException(409, "На эту дату уже есть план для общежития. Отредактируйте его.")
    plan = ArrivalPlan(
        id=str(uuid4()),
        dormitory_id=payload.dormitory_id,
        date=payload.date,
        count=payload.count,
        names=[],
        custom_values={},
    )
    values = plan_values(payload, plan, config, user, db, membership.organization_id)
    apply_employee_cards(db, membership, values["people"])
    validate_plan_volume(values["people"], values["custom_values"])
    ensure_people_free(db, values["people"], payload.dormitory_id)
    values["names"] = [person["full_name"] for person in values["people"] if person["full_name"]]
    for field, value in values.items():
        setattr(plan, field, value)
    db.add(plan)
    return commit_plan(db, plan)


@router.post("/from-employee/{employee_id}")
def add_employee_to_arrival(
    employee_id: UUID,
    payload: EmployeeArrivalInput,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    dormitories = [dorm.id for dorm in scoped_dormitories(db, membership.organization_id)]
    employee = employee_in_scope(
        db,
        str(employee_id),
        dormitories,
        organization_id=membership.organization_id,
    )
    member_ids = group_ids(db, employee.id)
    config = lock_configuration(db, membership.organization_id)
    writable_dormitory(db, payload.dormitory_id, membership)
    require_not_occupied(db, employee.id, payload.dormitory_id)
    plan = db.scalar(
        select(ArrivalPlan)
        .where(
            ArrivalPlan.dormitory_id == payload.dormitory_id,
            ArrivalPlan.date == payload.date,
        )
        .with_for_update()
    )
    if plan is not None:
        if employee_is_planned(plan, member_ids):
            return {"created": False, "plan": plans_response(db, [plan])[0]}
        if len(active_people(plan)) >= 10000:
            raise HTTPException(422, "В заезде уже 10 000 человек")

    full_name, personal, common, missing = employee_arrival_values(
        db, employee, member_ids, dormitories, payload, config, plan
    )
    if missing:
        return {"required_fields": missing}
    person: dict[str, Any] = {
        "id": str(uuid4()),
        "employee_id": employee.id,
        "full_name": full_name,
        "manager": manager_snapshot(user),
        "custom_values": personal,
    }
    people = [*effective_people(plan), person] if plan else [person]
    validate_plan_volume(people, common)
    if plan is None:
        plan = ArrivalPlan(
            id=str(uuid4()), dormitory_id=payload.dormitory_id, date=payload.date, revision=0
        )
        db.add(plan)
    else:
        plan.revision += 1
    plan.people = people
    plan.names = [item["full_name"] for item in people if item["full_name"]]
    plan.count = len(people)
    plan.custom_values = common
    event(
        db,
        employee.id,
        "plan",
        "Сотрудник внесён в план заездов",
        user.id,
        dormitory_id=payload.dormitory_id,
        snapshot={"arrival_plan_id": plan.id, "date": payload.date.isoformat()},
        happened_on=payload.date,
    )
    return {"created": True, "plan": commit_plan(db, plan)}


@router.put("/{plan_id}")
def update_arrival(
    plan_id: UUID,
    payload: ArrivalUpdate,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    config = lock_configuration(db, membership.organization_id)
    plan = get_plan(db, plan_id, membership)
    for dormitory_id in sorted({plan.dormitory_id, payload.dormitory_id}):
        writable_dormitory(db, dormitory_id, membership)
    db.refresh(plan, with_for_update=True)
    if plan.revision != payload.revision:
        raise HTTPException(409, "План уже изменён. Закройте окно и откройте запись заново.")
    values = plan_values(payload, plan, config, user, db, membership.organization_id)
    # Сначала проверяем историю заезда, затем обновляем данные из карточек.
    workflow.guard_edit(plan, values)
    apply_employee_cards(db, membership, values["people"])
    validate_plan_volume(values["people"], values["custom_values"])
    # У отмеченного человека нельзя поменять карточку (guard_edit). Его дальнейшее
    # проживание в другом месте не мешает дописать новых людей в исходный заезд.
    completed = {
        visit.person_id
        for visit in plan.visits
        if visit.status in ("arrived", "no_show", "settled", "cancelled")
    }
    ensure_people_free(
        db,
        [person for person in values["people"] if person["id"] not in completed],
        payload.dormitory_id,
        exclude_plan_id=plan.id,
    )
    # У перенесённого пустого места карточка появляется только после выбора сотрудника.
    by_id = {person["id"]: person for person in values["people"]}
    for visit in plan.visits:
        if visit.status == "expected" and not visit.employee_id:
            visit.employee_id = by_id[visit.person_id].get("employee_id")
    # Сохраняем исходные строки исторических переносов.
    moved_ids = {visit.person_id for visit in plan.visits if visit.status == "moved"}
    values["people"].extend(
        person for person in effective_people(plan) if person["id"] in moved_ids
    )
    values["count"] = len(values["people"])
    values["names"] = [person["full_name"] for person in values["people"] if person["full_name"]]
    for field, value in values.items():
        setattr(plan, field, value)
    plan.revision += 1
    return commit_plan(db, plan)


def person_plan(
    db: Session, membership: Membership, plan_id: UUID, target_dormitory_id: int | None = None
) -> ArrivalPlan:
    lock_configuration(db, membership.organization_id)
    plan = get_plan(db, plan_id, membership)
    for dormitory_id in sorted({plan.dormitory_id, target_dormitory_id or plan.dormitory_id}):
        writable_dormitory(db, dormitory_id, membership)
    return plan


def finish_person_action(
    db: Session,
    source: ArrivalPlan,
    *,
    remove_id: str | None = None,
    destination: ArrivalPlan | None = None,
) -> dict[str, Any]:
    plans = [destination] if destination else []
    deleted = []
    if remove_id and workflow.remove_person(source, remove_id):
        deleted.append(source.id)
        db.delete(source)
    else:
        plans.append(source)
    try:
        db.flush()
        result = {"plans": plans_response(db, plans), "deleted_plan_ids": deleted}
        db.commit()
        return result
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Заезд изменился. Обновите план и повторите действие.") from exc


@router.delete("/{plan_id}/people/{person_id}")
def remove_arrival_person(
    plan_id: UUID,
    person_id: UUID,
    revision: Annotated[int, Query(ge=0)],
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    plan = person_plan(db, membership, plan_id)
    workflow.editable_person(plan, str(person_id), revision)
    return finish_person_action(db, plan, remove_id=str(person_id))


@router.post("/{plan_id}/people/{person_id}/cancel")
def cancel_arrival_person(
    plan_id: UUID,
    person_id: UUID,
    payload: ArrivalPersonAction,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    plan = person_plan(db, membership, plan_id)
    workflow.editable_person(plan, str(person_id), payload.revision)
    workflow.cancel_person(plan, str(person_id), user.id)
    return finish_person_action(db, plan)


@router.post("/{plan_id}/people/{person_id}/reschedule")
def reschedule_arrival_person(
    plan_id: UUID,
    person_id: UUID,
    payload: RescheduleArrival,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    plan = person_plan(db, membership, plan_id, payload.dormitory_id)
    person = dict(workflow.editable_person(plan, str(person_id), payload.revision))
    if plan.dormitory_id == payload.dormitory_id and plan.date == payload.date:
        raise HTTPException(422, "Выберите другую дату заезда или общежитие.")
    target = db.scalar(
        select(ArrivalPlan)
        .where(
            ArrivalPlan.dormitory_id == payload.dormitory_id,
            ArrivalPlan.date == payload.date,
        )
        .with_for_update()
    )
    if target and len(active_people(target)) >= 10000:
        raise HTTPException(422, "В заезде уже 10 000 человек")
    if person.get("employee_id"):
        apply_employee_cards(db, membership, [person])
        employee_id = person["employee_id"]
        if target and employee_is_planned(target, group_ids(db, employee_id)):
            raise HTTPException(409, "Этот сотрудник уже есть в выбранном заезде.")
        require_not_occupied(db, employee_id, payload.dormitory_id, exclude_plan_id=plan.id)
    if target is None:
        target = ArrivalPlan(
            id=str(uuid4()),
            dormitory_id=payload.dormitory_id,
            date=payload.date,
            count=0,
            names=[],
            people=[],
            custom_values=dict(plan.custom_values or {}),
            revision=0,
        )
        db.add(target)
    workflow.append_rescheduled(plan, target, person, user.id)
    return finish_person_action(db, plan, remove_id=str(person_id), destination=target)


@router.delete("/{plan_id}", status_code=204)
def delete_arrival(
    plan_id: UUID,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    revision: Annotated[int, Query(ge=0)],
) -> None:
    lock_configuration(db, membership.organization_id)
    plan = get_plan(db, plan_id, membership)
    writable_dormitory(db, plan.dormitory_id, membership)
    db.refresh(plan, with_for_update=True)
    if plan.revision != revision:
        raise HTTPException(409, "План уже изменён. Закройте окно и откройте запись заново.")
    if plan.visits:
        raise HTTPException(409, "Заезд содержит отметки людей. Удаление уничтожило бы историю.")
    db.delete(plan)
    db.commit()


@router.get("/{plan_id}")
def read_arrival(
    plan_id: UUID, _user: SubscribedUser, membership: Membership, db: DbSession
) -> dict[str, Any]:
    plan = db.scalar(
        select(ArrivalPlan)
        .join(Dormitory)
        .where(
            ArrivalPlan.id == str(plan_id), Dormitory.organization_id == membership.organization_id
        )
    )
    if plan is None:
        raise HTTPException(404, "Запись плана не найдена")
    dorm = own_dormitory(db, plan.dormitory_id, membership)
    return {
        **plans_response(db, [plan])[0],
        "dormitory_name": dorm.name,
        "is_archived": dorm.is_archived,
    }
