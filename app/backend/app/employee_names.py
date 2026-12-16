"""ФИО карточек сотрудников пачкой для строк и ответов плана заездов."""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.personnel import Employee


def _clean(value: str | None) -> str:
    return " ".join((value or "").split())


def employee_names(db: Session, employee_ids: Iterable[str | None]) -> dict[str, str]:
    """ФИО карточек для переданных `employee_id` с учётом `merged_into_id`.

    Один `SELECT` по узкой проекции карточек: пустая карточка или отсутствующая
    запись дают пустую строку, и вызывающий код сохраняет прежний снимок.
    Цепочка слияния разрешается до корня; если у корня пустое ФИО, берётся
    первое непустое ФИО группы, как в `group_identities`.
    """
    ids = {str(item) for item in employee_ids if item}
    if not ids:
        return {}
    full_names: dict[str, str] = {}
    links: dict[str, str | None] = {}
    for employee_id, full_name, merged_into_id in db.execute(
        select(Employee.id, Employee.full_name, Employee.merged_into_id)
    ):
        full_names[employee_id] = _clean(full_name)
        links[employee_id] = merged_into_id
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
        employee_id: group_names.get(roots.get(employee_id) or "", full_names.get(employee_id, ""))
        for employee_id in ids
    }
