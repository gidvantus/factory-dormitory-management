"""Явные источники основных данных карточки по общежитиям и таблицам."""

from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.personnel import Employee, EmployeeAlias, EmployeeEvent
from app.models.table_column import TableColumn
from app.schemas.personnel import CardFieldChoice

if TYPE_CHECKING:
    from app.personnel import Row

CARD_COLUMN_PREFIX = "employee_card:"
CARD_COLUMN_KINDS = {
    "full_name": frozenset({"text"}),
    "personnel_number": frozenset({"text", "number"}),
    "phone": frozenset({"text", "number"}),
}
FIELD_LENGTHS = {"full_name": 255, "personnel_number": 40, "phone": 30}
CHOICE_EVENT = "card_field_choice"
SourceKey = tuple[int, str]


def configured_fields(dormitory: Dormitory, table_key: str) -> dict[str, int]:
    return (dormitory.transfer_column_mappings or {}).get(CARD_COLUMN_PREFIX + table_key, {})


def card_value(row: "Row", field: str, column: TableColumn) -> str | None:
    from app.personnel import normalized

    if column.archived or column.fill or column.kind not in CARD_COLUMN_KINDS.get(field, ()):
        return None
    value = (
        getattr(row, column.builtin_key, None)
        if column.builtin_key
        else (row.custom_values or {}).get(str(column.id))
    )
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    result = str(value).strip()
    if len(result) <= FIELD_LENGTHS[field] and "\x00" not in result and normalized(field, result):
        return result
    return None


def row_card_fields(db: Session, row: "Row", table_key: str) -> dict[str, str | None]:
    dormitory = db.get(Dormitory, row.dormitory_id)
    if dormitory is None:
        return {}
    values = {}
    for field, column_id in configured_fields(dormitory, table_key).items():
        column = db.get(TableColumn, column_id)
        if (
            column is not None
            and (column.dormitory_id, column.table_key) == (row.dormitory_id, table_key)
            and not column.archived
            and not column.fill
            and column.kind in CARD_COLUMN_KINDS.get(field, ())
        ):
            values[field] = card_value(row, field, column)
    return values


@dataclass(frozen=True)
class SourceValue:
    employee_id: str
    key: SourceKey
    field: str
    value: str
    label: str


def mapped_source_values(
    db: Session,
    dormitories: list[Dormitory],
    *,
    employee_ids: Collection[str] | None = None,
    rows: Iterable["Row"] | None = None,
) -> Iterator[SourceValue]:
    from app.personnel import SOURCE_NAMES, source_key

    mappings = {
        (dorm.id, key.removeprefix(CARD_COLUMN_PREFIX)): fields
        for dorm in dormitories
        for key, fields in (dorm.transfer_column_mappings or {}).items()
        if key.startswith(CARD_COLUMN_PREFIX) and fields
    }
    if not mappings:
        return
    column_ids = {column_id for fields in mappings.values() for column_id in fields.values()}
    columns = {
        column.id: column
        for column in db.scalars(select(TableColumn).where(TableColumn.id.in_(column_ids)))
    }
    labels = {dorm.id: dorm.name for dorm in dormitories}
    custom_ids = {
        int(key.removeprefix("custom_")) for _, key in mappings if key.startswith("custom_")
    }
    tabs = (
        {
            f"custom_{id}": name
            for id, name in db.execute(
                select(CustomTab.id, CustomTab.name).where(CustomTab.id.in_(custom_ids))
            )
        }
        if custom_ids
        else {}
    )
    if rows is None:
        rows = mapped_rows(db, mappings, custom_ids, employee_ids)
    for row in rows:
        if not row.employee_id:
            continue
        key = (row.dormitory_id, source_key(row))
        for field, column_id in mappings.get(key, {}).items():
            column = columns.get(column_id)
            if column is None or (column.dormitory_id, column.table_key) != key:
                continue
            if value := card_value(row, field, column):
                table_name = tabs.get(key[1], SOURCE_NAMES.get(key[1], key[1]))
                label = f"{labels[key[0]]} · {table_name} · {column.name}"
                yield SourceValue(row.employee_id, key, field, value, label)


def mapped_rows(
    db: Session,
    mappings: dict[SourceKey, dict[str, int]],
    custom_ids: set[int],
    employee_ids: Collection[str] | None,
) -> Iterator["Row"]:
    from app.personnel import SOURCE_KEYS

    for model, key in SOURCE_KEYS.items():
        dormitory_ids = {dorm_id for dorm_id, table_key in mappings if table_key == key}
        if not dormitory_ids:
            continue
        query = select(model).where(model.dormitory_id.in_(dormitory_ids))
        if employee_ids is not None:
            query = query.where(model.employee_id.in_(employee_ids))
        else:
            query = query.where(model.employee_id.is_not(None))
        for row in db.scalars(query):
            yield cast("Row", row)
    if custom_ids:
        query_custom = select(CustomTabEntry).where(CustomTabEntry.tab_id.in_(custom_ids))
        if employee_ids is not None:
            query_custom = query_custom.where(CustomTabEntry.employee_id.in_(employee_ids))
        else:
            query_custom = query_custom.where(CustomTabEntry.employee_id.is_not(None))
        yield from db.scalars(query_custom)


def apply_card_mappings(
    db: Session, dormitory_ids: list[int], changed_sources: set[SourceKey], actor_id: int
) -> int:
    """Дозаполнить пустые поля, если связанные таблицы согласны по значению."""
    from app.personnel import event, group_identities, normalized, root_map

    if not changed_sources:
        return 0
    dormitories = list(db.scalars(select(Dormitory).where(Dormitory.id.in_(dormitory_ids))))
    values = list(mapped_source_values(db, dormitories))
    if not values:
        return 0
    employees, roots = root_map(db)
    identities = group_identities(employees, roots)
    affected = {
        (roots[item.employee_id], item.field) for item in values if item.key in changed_sources
    }
    choices: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    for item in values:
        key = (roots[item.employee_id], item.field)
        if key in affected and not identities[key[0]][key[1]]:
            choices[key].setdefault(normalized(item.field, item.value), item.value)
    updates = {
        (employee_id, field): next(iter(candidates.items()))
        for (employee_id, field), candidates in choices.items()
        if len(candidates) == 1
    }
    if not updates:
        return 0
    changed_ids = {employee_id for employee_id, _ in updates}
    kept_empty = explicitly_empty_fields(db, changed_ids, dormitories[0].organization_id)
    updates = {key: value for key, value in updates.items() if key not in kept_empty}
    changed_ids = {employee_id for employee_id, _ in updates}
    if not changed_ids:
        return 0
    aliases = set(
        db.execute(
            select(EmployeeAlias.employee_id, EmployeeAlias.field, EmployeeAlias.value).where(
                EmployeeAlias.employee_id.in_(changed_ids)
            )
        ).tuples()
    )
    filled: dict[str, dict[str, str]] = defaultdict(dict)
    for (employee_id, field), (normalized_value, value) in updates.items():
        setattr(employees[employee_id], field, value)
        filled[employee_id][field] = value
        if (employee_id, field, normalized_value) not in aliases:
            db.add(
                EmployeeAlias(
                    employee_id=employee_id, field=field, value=normalized_value, raw_value=value
                )
            )
    for employee_id, fields in filled.items():
        event(
            db,
            employee_id,
            "identity",
            "Данные карточки заполнены из настроенных столбцов",
            actor_id,
            snapshot={"after": fields},
        )
    return len(changed_ids)


def choice_token(
    employee_id: str,
    organization_id: int,
    field: str,
    current: str | None,
    candidates: Collection[str],
) -> str:
    from app.personnel import digest

    return digest([employee_id, organization_id, field, current, sorted(candidates)])


def saved_choices(
    db: Session, employee_ids: Collection[str], organization_id: int
) -> dict[tuple[str, str], dict[str, Any]]:
    result: dict[tuple[str, str], dict[str, Any]] = {}
    rows = db.execute(
        select(EmployeeEvent.employee_id, EmployeeEvent.snapshot)
        .where(EmployeeEvent.employee_id.in_(employee_ids), EmployeeEvent.kind == CHOICE_EVENT)
        .order_by(EmployeeEvent.id.desc())
    )
    for employee_id, snapshot in cast(Iterable[tuple[str, dict[str, Any]]], rows.tuples()):
        if snapshot.get("organization_id") == organization_id:
            result.setdefault((employee_id, snapshot["field"]), snapshot)
    return result


def explicitly_empty_fields(
    db: Session, employee_ids: Collection[str], organization_id: int
) -> set[tuple[str, str]]:
    return {
        key
        for key, snapshot in saved_choices(db, employee_ids, organization_id).items()
        if snapshot["after"][key[1]] is None
    }


def card_field_conflicts(
    db: Session,
    organization_id: int,
    employee_id: str,
    ids: list[str],
    identity: dict[str, Any],
    dormitories: list[Dormitory],
    *,
    rows: Iterable["Row"] | None = None,
) -> list[dict[str, Any]]:
    from app.personnel import normalized

    choices: dict[str, dict[str, tuple[str, set[str]]]] = defaultdict(dict)
    for item in mapped_source_values(db, dormitories, employee_ids=ids, rows=rows):
        options = choices[item.field]
        raw, sources = options.setdefault(normalized(item.field, item.value), (item.value, set()))
        sources.add(item.label)
        if item.value < raw:
            options[normalized(item.field, item.value)] = (item.value, sources)
    conflicts = []
    for field, options in choices.items():
        current = identity[field]
        if current and set(options) == {normalized(field, current)}:
            continue
        conflicts.append(
            {
                "field": field,
                "current": current,
                "options": [
                    {"value": value, "sources": sorted(sources)}
                    for value, sources in sorted(options.values())
                ],
                "token": choice_token(employee_id, organization_id, field, current, options.keys()),
            }
        )
    if not conflicts:
        return []
    decisions = saved_choices(db, [employee_id], organization_id)
    return [
        conflict
        for conflict in conflicts
        if decisions.get((employee_id, conflict["field"]), {}).get("token") != conflict["token"]
    ]


def resolve_card_field(
    db: Session,
    organization_id: int,
    dormitories: list[Dormitory],
    employee: Employee,
    payload: CardFieldChoice,
    actor_id: int,
) -> None:
    from app.personnel import add_aliases, event, normalized

    conflicts = employee_card_conflicts(db, organization_id, employee, dormitories)
    conflict = next((item for item in conflicts if item["field"] == payload.field), None)
    if conflict is None or conflict["token"] != payload.token:
        raise HTTPException(409, "Значения изменились. Откройте карточку заново")
    current = conflict["current"]
    candidates = [option["value"] for option in conflict["options"]]
    if payload.value != current:
        if payload.value not in candidates:
            raise HTTPException(422, "Выберите одно из показанных значений")
        setattr(employee, payload.field, payload.value)
        add_aliases(db, employee.id, {payload.field: payload.value})
    token = choice_token(
        employee.id,
        organization_id,
        payload.field,
        payload.value,
        {normalized(payload.field, value) for value in candidates},
    )
    event(
        db,
        employee.id,
        CHOICE_EVENT,
        "Выбрано значение для карточки сотрудника",
        actor_id,
        snapshot={
            "organization_id": organization_id,
            "field": payload.field,
            "before": {payload.field: current},
            "after": {payload.field: payload.value},
            "token": token,
        },
    )


def employee_card_conflicts(
    db: Session, organization_id: int, employee: Employee, dormitories: list[Dormitory]
) -> list[dict[str, Any]]:
    from app.personnel import group_identities, group_of

    if not any(
        key.startswith(CARD_COLUMN_PREFIX)
        for dorm in dormitories
        for key in dorm.transfer_column_mappings or {}
    ):
        return []
    ids = group_of(db, employee)
    members = {
        member.id: member for member in db.scalars(select(Employee).where(Employee.id.in_(ids)))
    }
    identity = group_identities(members, dict.fromkeys(ids, employee.id))[employee.id]
    return card_field_conflicts(db, organization_id, employee.id, ids, identity, dormitories)
