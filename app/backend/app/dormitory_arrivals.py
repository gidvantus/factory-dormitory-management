"""Живое представление плана заездов без копирования людей в записи вкладки."""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.arrival_plans import plan_cards, plan_response
from app.arrival_settings import configuration_for
from app.models.arrival_plan import ArrivalPlan, ArrivalSettings
from app.personnel import today

STATUS_LABELS = {
    "expected": "Ожидается",
    "arrived": "Приехал",
    "settled": "Приехал",
    "no_show": "Не приехал",
    "cancelled": "Отменил приезд",
    "moved": "Перенесён",
}


def form_fields(
    settings: dict[str, Any], *, include_identity: bool = False
) -> list[dict[str, str]]:
    """Порядок формы заезда. Поля группы повторяются для каждого человека."""
    result = [{"id": "date", "label": "Дата заезда", "kind": "date"}]
    if include_identity or settings["display"].get("namesInForm", True):
        result.append({"id": "full_name", "label": "ФИО", "kind": "text"})
    fields = settings["fields"]
    ordered = (
        [field for field in fields if field.get("employeeField") == "personnel_number"]
        + [field for field in fields if field.get("employeeField") == "phone"]
        + [
            field
            for field in fields
            if field["scope"] == "person" and not field.get("employeeField")
        ]
        + [field for field in fields if field["scope"] == "arrival"]
    )
    labels = {"менеджер", "статус", "действия", "дата заезда", "фио"}
    for field in ordered:
        if not field["inForm"] and not (include_identity and field.get("employeeField")):
            continue
        label = field["label"]
        suffix = 1
        while label.casefold().replace("ё", "е") in labels:
            suffix += 1
            label = f"{field['label']} ({suffix})"
        labels.add(label.casefold().replace("ё", "е"))
        result.append(
            {"id": field["scope"] + ":" + field["id"], "label": label, "kind": field["type"]}
        )
    result.extend(
        [
            {"id": "manager", "label": "Менеджер", "kind": "text"},
            {"id": "status", "label": "Статус", "kind": "text"},
        ]
    )
    return result


def source_fields(
    db: Session, organization_id: int, *, include_identity: bool = False
) -> list[dict[str, str]]:
    settings = configuration_for(db.get(ArrivalSettings, organization_id))
    return form_fields(settings, include_identity=include_identity)


def person_values(plan: dict[str, Any], person: dict[str, Any]) -> dict[str, Any]:
    """Одни и те же значения для показа в общежитии и переноса в приток."""
    person_id = person["id"]
    status = plan["workflow"].get(person_id, {}).get("status", "expected")
    return {
        "full_name": person["full_name"],
        "date": plan["date"],
        "status": STATUS_LABELS.get(status, "Ожидается"),
        "manager": plan["manager_names"].get(person_id),
        **{"arrival:" + key: value for key, value in plan["custom_values"].items()},
        **{"person:" + key: value for key, value in person.get("custom_values", {}).items()},
    }


def arrival_rows(
    db: Session,
    dormitory_id: int,
    mapping: dict[str, str],
    start: date | None = None,
    end: date | None = None,
) -> list[dict[str, Any]]:
    current = today()
    start = start or current
    end = end or (start + timedelta(days=365))
    plans = list(
        db.scalars(
            select(ArrivalPlan)
            .where(
                ArrivalPlan.dormitory_id == dormitory_id,
                ArrivalPlan.date >= start,
                ArrivalPlan.date <= end,
            )
            .options(selectinload(ArrivalPlan.visits))
            .order_by(ArrivalPlan.date, ArrivalPlan.id)
        )
    )
    cards, fields = plan_cards(db, plans, include_fields=True)
    sources = {"person:" + key for key in fields}
    employee_columns = [column for column, source in mapping.items() if source in sources]
    result = []
    for record in plans:
        plan = plan_response(record, cards, fields)
        for person in plan["people"]:
            person_id = person["id"]
            status = plan["workflow"].get(person_id, {}).get("status", "expected")
            values = person_values(plan, person)
            result.append(
                {
                    "id": plan["id"] + ":" + person_id,
                    "plan_id": plan["id"],
                    "person_id": person_id,
                    "revision": plan["revision"],
                    "status": status,
                    "has_name": bool(person["full_name"].strip()),
                    "date": plan["date"],
                    "employee_id": plan["employee_ids"].get(person_id),
                    **({"employee_columns": employee_columns} if employee_columns else {}),
                    "custom_values": {
                        column: values.get(field) for column, field in mapping.items()
                    },
                }
            )
    # Ближайшие будущие заезды выше; прошедшие доступны при выборе периода.
    result.sort(
        key=lambda item: (
            item["date"] < current.isoformat(),
            item["date"]
            if item["date"] >= current.isoformat()
            else -date.fromisoformat(item["date"]).toordinal(),
        )
    )
    return result
