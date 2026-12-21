"""Чтение карточек сотрудников для плана заездов."""

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.personnel import Employee


def load_employee_chains(db: Session, ids: Iterable[str]) -> dict[str, Employee]:
    """Карточки и их цепочки слияния: один запрос на волну, а не на человека."""
    loaded: dict[str, Employee] = {}
    pending = set(ids)
    while pending:
        rows = list(db.scalars(select(Employee).where(Employee.id.in_(pending))))
        for row in rows:
            loaded[row.id] = row
        pending = {
            row.merged_into_id
            for row in rows
            if row.merged_into_id and row.merged_into_id not in loaded
        }
    return loaded


def arrival_identities(
    db: Session, employee_ids: set[str], organization_id: int
) -> dict[str, dict[str, Any]]:
    """Разрешаем слияния одним запросом, сохраняя исходные ссылки в планах."""
    # Реестр персонала сам использует план заездов при сборке рабочего пространства.
    from app.employee_profile import employee_groups
    from app.personnel import group_identities

    result: dict[str, dict[str, Any]] = {}
    for root, members in employee_groups(db, employee_ids).items():
        if any(item.organization_id not in (None, organization_id) for item in members.values()):
            continue
        card = group_identities(members, dict.fromkeys(members, root))[root]
        for employee_id in members.keys() & employee_ids:
            result[employee_id] = card
    return result
