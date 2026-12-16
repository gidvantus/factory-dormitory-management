"""ФИО карточек сотрудников пачкой для строк и ответов плана заездов."""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.personnel import Employee


def _clean(value: str | None) -> str:
    return " ".join((value or "").split())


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


def employee_names(db: Session, employee_ids: Iterable[str | None]) -> dict[str, str]:
    """ФИО карточек для переданных `employee_id` с учётом `merged_into_id`.

    Читаются только нужные карточки и их цепочки слияния — волнами по
    `Employee.id.in_(pending)`, без скана всего реестра. В результат попадают
    только найденные id: отсутствие записи отличает отсутствующую карточку от
    пустого ФИО, и вызывающий код не отдаёт ссылку на несуществующую карточку.
    Пустое ФИО даёт пустую строку, и вызывающий код сохраняет прежний снимок.
    Цепочка слияния разрешается до корня; если у корня пустое ФИО, берётся
    первое непустое ФИО группы, как в `group_identities`.
    """
    ids = {str(item) for item in employee_ids if item}
    if not ids:
        return {}
    employees = load_employee_chains(db, ids)
    full_names = {employee_id: _clean(card.full_name) for employee_id, card in employees.items()}
    links = {employee_id: card.merged_into_id for employee_id, card in employees.items()}
    roots: dict[str, str | None] = {}
    for employee_id in full_names:
        current = employee_id
        seen: set[str] = set()
        valid = True
        while (target := links.get(current)) is not None:
            if current in seen or target not in links:
                valid = False
                break
            seen.add(current)
            current = target
        roots[employee_id] = current if valid else None
    group_names: dict[str, str] = {}
    for root_id in sorted({root for root in roots.values() if root}):
        if full_names.get(root_id):
            group_names[root_id] = full_names[root_id]
    for employee_id in sorted(full_names):
        root = roots.get(employee_id)
        if root and not group_names.get(root) and full_names[employee_id]:
            group_names[root] = full_names[employee_id]
    return {
        employee_id: group_names.get(roots.get(employee_id) or "", full_names[employee_id])
        for employee_id in sorted(ids & full_names.keys())
    }
