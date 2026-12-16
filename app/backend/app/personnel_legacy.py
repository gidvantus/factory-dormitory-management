"""Legacy-строки без карточки: отчёт и backfill по табельному номеру (#348).

Строка-источник всех пяти таблиц персонала должна ссылаться на карточку
сотрудника. После релизов #339/#350 новые строки создаются только по карточке,
но старые строки остались без `employee_id`. Отчёт показывает их по общежитиям
организации, а backfill связывает только однозначные номера в пределах
организации. Строки без номера и с неоднозначным номером остаются в отчёте для
ручного разбора через `POST /api/personnel/link`; карточки здесь не создаются.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.personnel import Employee, PersonnelBinding, normalized_personnel_number
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry
from app.personnel import SOURCE_NAMES, row_values

Row = Resident | PersonnelInflow | PersonnelOutflow | ArchiveEntry | CustomTabEntry

# Модели-источники и их ключи таблиц. Пользовательская вкладка — `custom_<id>`,
# поэтому таблица называется отдельно по строке, а не по модели.
LEGACY_MODELS: tuple[tuple[str, type[Row]], ...] = (
    ("residents", Resident),
    ("inflow", PersonnelInflow),
    ("outflow", PersonnelOutflow),
    ("archive", ArchiveEntry),
)

# Статусы строки: готов к backfill, нет номера, номера нет в реестре, номер
# совпал у нескольких карточек.
STATUS_READY = "ready"
STATUS_MISSING = "missing_number"
STATUS_UNKNOWN = "unknown_number"
STATUS_AMBIGUOUS = "ambiguous_number"


@dataclass(frozen=True)
class LegacyItem:
    """Legacy-строка вместе с решением о привязке.

    `employee_id` заполнен только у `ready`: именно этот кандидат уйдёт в
    `employee_id` строки при подтверждённом backfill. Для неоднозначного номера
    здесь список кандидатов — решение принимает человек.
    """

    table_key: str
    source_name: str
    row_id: int
    dormitory_id: int
    dormitory_name: str
    full_name: str | None
    personnel_number: str | None
    phone: str | None
    status: str
    candidates: tuple[dict[str, Any], ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "table_key": self.table_key,
            "source_name": self.source_name,
            "row_id": self.row_id,
            "dormitory_id": self.dormitory_id,
            "dormitory_name": self.dormitory_name,
            "full_name": self.full_name,
            "personnel_number": self.personnel_number,
            "phone": self.phone,
            "status": self.status,
            "candidates": list(self.candidates),
        }


def organization_employees(db: Session, organization_id: int) -> list[Employee]:
    """Карточки организации для сопоставления по номеру.

    Учитываются только корни слияний: присоединённая карточка имеет смысл лишь
    как часть группы, и отдельный кандидат по ней сделал бы номер неоднозначным
    искусственно.
    """
    return list(
        db.scalars(
            select(Employee).where(
                Employee.organization_id == organization_id,
                Employee.merged_into_id.is_(None),
                Employee.personnel_number_norm != "",
            )
        )
    )


def candidates_by_number(employees: list[Employee]) -> dict[str, list[Employee]]:
    grouped: dict[str, list[Employee]] = {}
    for employee in employees:
        grouped.setdefault(employee.personnel_number_norm, []).append(employee)
    return grouped


def organization_dormitories(db: Session, organization_id: int) -> dict[int, str]:
    return {
        row.id: row.name
        for row in db.scalars(select(Dormitory).where(Dormitory.organization_id == organization_id))
    }


def legacy_rows(
    db: Session, dormitories: dict[int, str]
) -> list[tuple[str, str, Row, dict[str, Any]]]:
    """Строки без `employee_id` по таблицам общежитий области.

    Заодно читаются значения для ответа: `row_values` накладывает связанные
    столбцы архива и пользовательских вкладок, поэтому ФИО/номер/телефон
    приходят из тех же полей, что видит карточка сотрудника.
    """
    if not dormitories:
        return []
    ids = list(dormitories)
    lookup: dict[str, Any] = {
        "dormitories": {
            item.id: item for item in db.scalars(select(Dormitory).where(Dormitory.id.in_(ids)))
        },
        "hostels": {},
        "bindings": {
            (item.dormitory_id, item.table_key): item
            for item in db.scalars(
                select(PersonnelBinding).where(PersonnelBinding.dormitory_id.in_(ids))
            )
        },
    }
    result: list[tuple[str, str, Row, dict[str, Any]]] = []
    for key, model in LEGACY_MODELS:
        rows = db.scalars(
            select(model)
            .where(model.employee_id.is_(None), model.dormitory_id.in_(ids))
            .order_by(model.dormitory_id, model.id)
        )
        for record in rows:
            row = cast(Row, record)
            result.append((key, SOURCE_NAMES[key], row, row_values(db, row, lookup)))
    tabs = {tab.id: tab.name for tab in db.scalars(select(CustomTab))}
    for row in db.scalars(
        select(CustomTabEntry)
        .where(CustomTabEntry.dormitory_id.in_(ids), CustomTabEntry.employee_id.is_(None))
        .order_by(CustomTabEntry.dormitory_id, CustomTabEntry.id)
    ):
        key = f"custom_{row.tab_id}"
        result.append((key, tabs.get(row.tab_id, key), row, row_values(db, row, lookup)))
    return result


def build_report(db: Session, organization_id: int) -> tuple[list[LegacyItem], dict[str, int]]:
    """Отчёт по legacy-строкам и сводка статусов.

    `summary` считает все строки и отдельно «с номером» / «без номера», чтобы
    приёмка «строки с номером и без» была видна без разбора списка.
    """
    dormitories = organization_dormitories(db, organization_id)
    employees = organization_employees(db, organization_id)
    grouped = candidates_by_number(employees)
    summary = {
        "total": 0,
        "with_number": 0,
        "without_number": 0,
        "ready": 0,
        "missing_number": 0,
        "unknown_number": 0,
        "ambiguous_number": 0,
    }
    items: list[LegacyItem] = []
    for key, name, row, values in legacy_rows(db, dormitories):
        number = values.get("personnel_number")
        number = str(number) if number not in (None, "") else None
        full_name = values.get("full_name")
        phone = values.get("phone")
        norm = normalized_personnel_number(number)
        matches = grouped.get(norm, []) if norm else []
        if not norm:
            status = STATUS_MISSING
        elif not matches:
            status = STATUS_UNKNOWN
        elif len(matches) > 1:
            status = STATUS_AMBIGUOUS
        else:
            status = STATUS_READY
        candidates = tuple(
            {
                "id": employee.id,
                "full_name": employee.full_name,
                "personnel_number": employee.personnel_number,
            }
            for employee in matches
        )
        summary["total"] += 1
        summary["with_number" if norm else "without_number"] += 1
        summary[status] += 1
        items.append(
            LegacyItem(
                table_key=key,
                source_name=name,
                row_id=row.id,
                dormitory_id=row.dormitory_id,
                dormitory_name=dormitories.get(row.dormitory_id, "Удалённое общежитие"),
                full_name=str(full_name) if full_name not in (None, "") else None,
                personnel_number=number,
                phone=str(phone) if phone not in (None, "") else None,
                status=status,
                candidates=candidates,
            )
        )
    items.sort(key=lambda item: (item.dormitory_name, item.table_key, item.row_id))
    return items, summary


def page_report(
    items: list[LegacyItem], summary: dict[str, int], page: int, per_page: int
) -> dict[str, Any]:
    start = (page - 1) * per_page
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "summary": summary,
        "items": [item.public() for item in items[start : start + per_page]],
        "total": len(items),
        "page": page,
        "per_page": per_page,
        "pages": -(-len(items) // per_page),
    }


def apply_backfill(db: Session, organization_id: int) -> dict[str, Any]:
    """Связать строки с однозначным номером; вернуть результат сухого прогона.

    Сопоставление пересчитывается прямо здесь, а не берётся из ранее открытого
    отчёта: между отчётом и подтверждением номер карточки мог измениться.
    Карточки не создаются, события истории не переписываются — меняется только
    `employee_id` строки.
    """
    items, summary = build_report(db, organization_id)
    linked = [item for item in items if item.status == STATUS_READY]
    models = dict(LEGACY_MODELS)
    for item in linked:
        model: type[Row] = (
            CustomTabEntry if item.table_key.startswith("custom_") else models[item.table_key]
        )
        row = cast(Row | None, db.get(model, item.row_id))
        if row is None:
            continue
        row.employee_id = item.candidates[0]["id"]
    db.flush()
    return {
        "linked": len(linked),
        "skipped_missing": summary[STATUS_MISSING],
        "skipped_unknown": summary[STATUS_UNKNOWN],
        "skipped_ambiguous": summary[STATUS_AMBIGUOUS],
        "items": [
            {
                "table_key": item.table_key,
                "source_name": item.source_name,
                "row_id": item.row_id,
                "dormitory_id": item.dormitory_id,
                "employee_id": item.candidates[0]["id"],
            }
            for item in linked
        ],
    }
