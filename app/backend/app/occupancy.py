"""Занятость сотрудника в другом общежитии (#422).

Сотрудник занят для целевого общежития, если у его корня (с учётом слияний)
есть проживание, необработанный приток или активный план заезда в любом другом
общежитии. Старые строки оттока занятость не создают.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import personnel
from app.arrival_settings import effective_people
from app.models.arrival_plan import ArrivalPlan
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.resident import Resident

OCCUPANCY_TABLE_KEYS = frozenset({"residents", "inflow", "outflow"})

# Причины в порядке контракта: проживает -> состоит в притоке -> включён в план заезда.
REASONS: tuple[tuple[str, str, str], ...] = (
    ("residents", "проживает в общежитии", "проживает в общежитиях"),
    ("inflow", "состоит в притоке общежития", "состоит в притоке общежитий"),
    ("arrival", "включён в план заезда общежития", "включён в план заезда общежитий"),
)


def _plan_employee_ids(plan: ArrivalPlan) -> set[str]:
    """Переносы, отмены и неявки не занимают сотрудника в этом общежитии."""
    excluded = {
        visit.person_id
        for visit in plan.visits
        if visit.status in ("moved", "no_show", "cancelled")
    }
    people = [person for person in effective_people(plan) if person["id"] not in excluded]
    active_ids = {person["id"] for person in people}
    employee_ids = {str(person["employee_id"]) for person in people if person.get("employee_id")}
    for visit in plan.visits:
        if visit.person_id in active_ids and visit.employee_id:
            employee_ids.add(str(visit.employee_id))
    return employee_ids


def occupied_for_groups(
    db: Session,
    groups: Mapping[str, Sequence[str]],
    target_dormitory_id: int,
    *,
    exclude_plan_id: str | None = None,
) -> dict[str, dict[str, Any] | None]:
    """Занятость для набора групп слияния в целевом общежитии.

    `groups` — `id` запрошенной карточки -> все участники её группы слияния.
    Возвращает словарь по тем же ключам: `{"dormitories": [...], "message": ...}`
    либо `None`, если сотрудник свободен.
    """
    if not groups:
        return {}
    member_to_keys: dict[str, set[str]] = defaultdict(set)
    for key, members in groups.items():
        for member in members:
            member_to_keys[member].add(key)
    all_members = list(member_to_keys)
    reasons: dict[str, dict[str, set[int]]] = {
        key: {name: set() for name, _singular, _plural in REASONS} for key in groups
    }

    def add(reason: str, employee_id: str | None, dormitory_id: int) -> None:
        if not employee_id:
            return
        for key in member_to_keys.get(employee_id, ()):
            reasons[key][reason].add(dormitory_id)

    if all_members:
        for employee_id, dormitory_id in db.execute(
            select(Resident.employee_id, Resident.dormitory_id).where(
                Resident.employee_id.in_(all_members),
                Resident.dormitory_id != target_dormitory_id,
            )
        ):
            add("residents", employee_id, dormitory_id)
        for employee_id, dormitory_id in db.execute(
            select(PersonnelInflow.employee_id, PersonnelInflow.dormitory_id).where(
                PersonnelInflow.employee_id.in_(all_members),
                PersonnelInflow.dormitory_id != target_dormitory_id,
                PersonnelInflow.processed_as.is_(None),
            )
        ):
            add("inflow", employee_id, dormitory_id)

    target = db.get(Dormitory, target_dormitory_id)
    if target is not None:
        statement = (
            select(ArrivalPlan)
            .join(Dormitory)
            .where(
                ArrivalPlan.date >= personnel.today(),
                ArrivalPlan.dormitory_id != target_dormitory_id,
                Dormitory.organization_id == target.organization_id,
            )
        )
        if exclude_plan_id is not None:
            statement = statement.where(ArrivalPlan.id != exclude_plan_id)
        for plan in db.scalars(statement):
            for employee_id in _plan_employee_ids(plan):
                for key in member_to_keys.get(employee_id, ()):
                    reasons[key]["arrival"].add(plan.dormitory_id)

    found_ids = {
        dormitory_id for group in reasons.values() for ids in group.values() for dormitory_id in ids
    }
    dormitories = (
        {
            dormitory.id: dormitory
            for dormitory in db.scalars(select(Dormitory).where(Dormitory.id.in_(found_ids)))
        }
        if found_ids
        else {}
    )
    result: dict[str, dict[str, Any] | None] = {}
    for key in groups:
        parts: list[str] = []
        used_ids: set[int] = set()
        for reason, singular, plural in REASONS:
            ids = reasons[key][reason]
            if not ids:
                continue
            used_ids.update(ids)
            names = sorted(
                {
                    dormitories[dormitory_id].name
                    for dormitory_id in ids
                    if dormitory_id in dormitories
                }
            )
            if not names:
                continue
            phrase = singular if len(names) == 1 else plural
            parts.append(f"{phrase} " + ", ".join(f"«{name}»" for name in names))
        if not parts:
            result[key] = None
            continue
        items = [
            {"id": dormitory_id, "name": dormitories[dormitory_id].name}
            for dormitory_id in used_ids
            if dormitory_id in dormitories
        ]
        items.sort(key=lambda item: (item["name"], item["id"]))
        result[key] = {
            "dormitories": items,
            "message": "Сотрудник занят: " + "; ".join(parts),
        }
    return result


def occupied_for(
    db: Session,
    employee_id: str,
    target_dormitory_id: int,
    *,
    exclude_plan_id: str | None = None,
) -> dict[str, Any] | None:
    """Занятость одной карточки (с учётом слияний) для целевого общежития."""
    members = personnel.group_ids(db, employee_id)
    return occupied_for_groups(
        db, {employee_id: members}, target_dormitory_id, exclude_plan_id=exclude_plan_id
    )[employee_id]


def require_not_occupied(
    db: Session,
    employee_id: str,
    target_dormitory_id: int,
    *,
    exclude_plan_id: str | None = None,
) -> None:
    """`409` с текстом занятости, если сотрудник занят в другом общежитии."""
    occupied = occupied_for(db, employee_id, target_dormitory_id, exclude_plan_id=exclude_plan_id)
    if occupied:
        raise HTTPException(409, occupied["message"])
