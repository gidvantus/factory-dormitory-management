"""Настройки организации, проверка значений и совместимость старых заездов."""

import re
from datetime import date, time
from decimal import Decimal, InvalidOperation
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.arrival_plan import ArrivalPlan, ArrivalSettings
from app.models.dormitory import Dormitory
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.schemas.arrival_settings import ArrivalField, ArrivalSettingsInput
from app.schemas.personnel import ArrivalInput, ArrivalUpdate
from app.system_identity import name_key

CARD_FIELDS = {
    "personnel_number": ("Т/н", {"тн", "табельныйномер", "табномер"}),
    "phone": ("Номер телефона", {"телефон", "номертелефона", "номертелефонасотрудника"}),
}


def defaults() -> dict[str, Any]:
    definitions = [
        ("shifts", "Кол-во смен", "number", "person", []),
        ("transfer", "Трансфер заказан", "checkbox", "arrival", []),
        ("workdate", "Дата выхода на работу", "date", "person", []),
        ("transport", "Транспорт", "select", "arrival", ["Автобус", "Поезд", "Самостоятельно"]),
        ("comment", "Комментарий", "textarea", "arrival", []),
    ]
    settings = {
        "fields": [
            {
                "id": id,
                "label": label,
                "type": kind,
                "scope": scope,
                "options": options,
                "required": False,
                "inForm": True,
            }
            for id, label, kind, scope, options in definitions
        ],
        "display": {
            "order": ["transfer", "transport", "names", "shifts", "workdate", "comment"],
            "visible": ["shifts", "transfer", "transport", "names", "workdate"],
            "summary": True,
            "hideEmpty": True,
            "compact": False,
            "namesLimit": 10000,
        },
    }
    return with_card_fields(settings, set())


def with_card_fields(settings: dict[str, Any], retired: set[str]) -> dict[str, Any]:
    """Сохраняем ID прежних личных столбцов, в том числе в связях и старых заездах."""
    fields = [dict(field) for field in settings["fields"]]
    display = dict(settings["display"])
    display.setdefault("titleSource", "dormitory")
    display.setdefault("namesInForm", True)
    order = list(display["order"])
    visible = list(display["visible"])
    taken = retired | {field["id"] for field in fields}
    for role, (label, aliases) in CARD_FIELDS.items():
        existing = [field for field in fields if field.get("employeeField") == role]
        if not existing:
            existing = [
                field
                for field in fields
                if field["scope"] == "person"
                and field["type"] in ("text", "number")
                and field["id"] != "shifts"
                and not field.get("employeeField")
                and name_key(field["label"]) in aliases
            ][:1]
        if not existing:
            field_id = role
            index = 0
            while field_id in taken:
                index += 1
                field_id = f"{role}_{index}"
            labels = {field["label"].casefold() for field in fields}
            title = label
            index = 0
            while title.casefold() in labels:
                index += 1
                title = f"{label} из карточки" if index == 1 else f"{label} из карточки {index}"
            existing = [{"id": field_id, "label": title, "inForm": True}]
            fields.extend(existing)
            order.append(field_id)
            visible.append(field_id)
        for field in existing:
            field.update(
                employeeField=role, type="text", scope="person", required=False, options=[]
            )
    display.update(order=order, visible=visible)
    return {"fields": fields, "display": display}


def configuration_for(row: ArrivalSettings | None) -> dict[str, Any]:
    if row is None:
        return defaults()
    return with_card_fields(row.settings, set(row.retired_fields or {}))


def filled(value: Any) -> bool:
    return value is not None and value != "" and (not isinstance(value, str) or bool(value.strip()))


def effective_people(plan: ArrivalPlan) -> list[dict[str, Any]]:
    result = []
    # У старых заселений ссылка на карточку могла храниться только в отметке.
    visit_cards = {v.person_id: v.employee_id for v in plan.visits if v.employee_id}
    for index in range(plan.count):
        if plan.people is not None and index < len(plan.people):
            person = plan.people[index]
        else:
            name = plan.names[index] if plan.people is None and index < len(plan.names) else ""
            person = {
                "id": str(uuid5(NAMESPACE_URL, f"arrival:{plan.id}:{index}")),
                "full_name": name,
                "custom_values": {},
            }
        if not person.get("employee_id") and person["id"] in visit_cards:
            person = {**person, "employee_id": visit_cards[person["id"]]}
        result.append(person)
    return result


def active_people(plan: ArrivalPlan) -> list[dict[str, Any]]:
    moved = {visit.person_id for visit in plan.visits if visit.status == "moved"}
    return [person for person in effective_people(plan) if person["id"] not in moved]


def collect_values(groups: list[dict[str, Any]]) -> dict[str, list[Any]]:
    result: dict[str, list[Any]] = {}
    for values in groups:
        if not isinstance(values, dict):
            continue
        for id, value in values.items():
            if filled(value):
                result.setdefault(id, []).append(value)
    return result


def used_values(plans: list[ArrivalPlan]) -> dict[str, list[Any]]:
    groups: list[dict[str, Any]] = []
    for plan in plans:
        groups.extend(
            [
                plan.custom_values or {},
                *(person.get("custom_values", {}) for person in (plan.people or [])),
            ]
        )
    return collect_values(groups)


def used_values_by_rows(db: Session, organization_id: int) -> dict[str, list[str]]:
    rows = db.execute(
        select(ArrivalPlan.custom_values, ArrivalPlan.people)
        .join(Dormitory)
        .where(Dormitory.organization_id == organization_id)
    )
    groups: list[dict[str, Any]] = []
    for custom_values, people in rows:
        plan_custom_values = cast(dict[str, Any], custom_values)
        people_values = cast(list[dict[str, Any]] | None, people)
        groups.extend(
            [
                plan_custom_values or {},
                *(person.get("custom_values", {}) for person in (people_values or [])),
            ]
        )
    # Повторяем контракт jsonb_each_text и UNION: текстовые значения без дублей.
    return {
        id: sorted(
            {str(value).lower() if isinstance(value, bool) else str(value) for value in values}
        )
        for id, values in collect_values(groups).items()
    }


def used_values_by_sql(db: Session, organization_id: int) -> dict[str, list[str]]:
    rows = db.execute(
        text(
            """
            SELECT kv.key, kv.value
            FROM arrival_plans AS plan
            JOIN dormitories AS dormitory ON dormitory.id = plan.dormitory_id
            CROSS JOIN LATERAL jsonb_each_text(plan.custom_values::jsonb) AS kv(key, value)
            WHERE dormitory.organization_id = :organization_id
              AND jsonb_typeof(plan.custom_values::jsonb) = 'object'
              AND kv.value IS NOT NULL
            UNION
            SELECT kv.key, kv.value
            FROM arrival_plans AS plan
            JOIN dormitories AS dormitory ON dormitory.id = plan.dormitory_id
            CROSS JOIN LATERAL jsonb_array_elements(plan.people::jsonb) AS person(value)
            CROSS JOIN LATERAL jsonb_each_text((person.value -> 'custom_values')::jsonb)
                AS kv(key, value)
            WHERE dormitory.organization_id = :organization_id
              AND plan.people IS NOT NULL
              AND jsonb_typeof(plan.people::jsonb) = 'array'
              AND jsonb_typeof(person.value -> 'custom_values') = 'object'
              AND kv.value IS NOT NULL
            """
        ),
        {"organization_id": organization_id},
    )
    result: dict[str, list[str]] = {}
    for id, value in rows:
        text_value = cast(str, value)
        # Пустоту отсеиваем тем же `filled`, что и портативный путь: `btrim` в SQL
        # срезает только пробел 0x20, а `str.strip` — ещё \t, \n, \r и \xa0,
        # поэтому фильтр по `btrim` считал используемым поле с одним переводом строки.
        if not filled(text_value):
            continue
        result.setdefault(cast(str, id), []).append(text_value)
    return {id: sorted(values) for id, values in result.items()}


def organization_used_values(db: Session, organization_id: int) -> dict[str, list[str]]:
    # Юнит-тесты работают на SQLite, где функций PostgreSQL jsonb_* нет.
    if db.get_bind().dialect.name == "postgresql":
        return used_values_by_sql(db, organization_id)
    return used_values_by_rows(db, organization_id)


def settings_response(db: Session, organization_id: int) -> dict[str, Any]:
    row = db.get(ArrivalSettings, organization_id)
    return {
        "revision": row.revision if row else 0,
        **configuration_for(row),
        "archived_fields": list((row.retired_fields or {}).values()) if row else [],
        "used_fields": sorted(organization_used_values(db, organization_id)),
    }


def lock_configuration(db: Session, organization_id: int) -> ArrivalSettings | None:
    # Одна блокировка организации сериализует первую запись настроек и правки заездов.
    db.scalar(select(Organization).where(Organization.id == organization_id).with_for_update())
    return db.scalar(
        select(ArrivalSettings)
        .where(ArrivalSettings.organization_id == organization_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def save_settings(
    db: Session, organization_id: int, payload: ArrivalSettingsInput
) -> dict[str, Any]:
    row = lock_configuration(db, organization_id)
    if payload.revision != (row.revision if row else 0):
        raise HTTPException(409, "Настройки уже изменены. Закройте окно и обновите страницу.")
    previous = configuration_for(row)
    retired = dict(row.retired_fields or {}) if row else {}
    old_fields = {**retired, **{field["id"]: field for field in previous["fields"]}}
    protected = {field["id"]: field for field in previous["fields"] if field.get("employeeField")}
    submitted = {field.id: field for field in payload.fields if field.employeeField}
    if submitted.keys() != protected.keys() or any(
        field.model_dump(exclude={"inForm"})
        != {k: v for k, v in protected[key].items() if k != "inForm"}
        for key, field in submitted.items()
    ):
        raise HTTPException(422, "Поля карточки сотрудника можно только скрывать и показывать.")
    used = organization_used_values(db, organization_id)
    for field in payload.fields:
        old = old_fields.get(field.id)
        if (
            field.scope == "person"
            and field.label.casefold() == "менеджер"
            and (not old or old["label"].casefold() != "менеджер" or old["scope"] != "person")
        ):
            raise HTTPException(422, "Столбец «Менеджер» уже есть в форме заезда.")
        if (
            not field.employeeField
            and field.scope == "person"
            and any(name_key(field.label) in aliases for _, aliases in CARD_FIELDS.values())
            and (not old or old["label"] != field.label or old["scope"] != "person")
        ):
            raise HTTPException(422, "Табельный номер и телефон уже есть в полях карточки.")
        if not old or field.id not in used:
            continue
        if old["type"] != field.type or old["scope"] != field.scope:
            raise HTTPException(
                409,
                f"Поле «{field.label}» содержит значения. "
                "Добавьте новое поле другого типа или размещения.",
            )
        if field.type == "select" and any(value not in field.options for value in used[field.id]):
            raise HTTPException(409, f"Нельзя убрать используемый вариант поля «{field.label}».")
    active = {field.id for field in payload.fields}
    for field in previous["fields"]:
        if field["id"] not in active:
            retired[field["id"]] = {**field, "required": False, "inForm": False}
    for id in active:
        retired.pop(id, None)
    if len(retired) > 200:
        raise HTTPException(422, "Достигнут предел сохранённых полей плана заездов.")
    if row is None:
        row = ArrivalSettings(organization_id=organization_id, revision=0)
        db.add(row)
    row.settings = payload.model_dump(mode="json", exclude={"revision"}, exclude_none=True)
    row.retired_fields = retired
    row.revision += 1
    db.commit()
    return settings_response(db, organization_id)


def validate_field_value(field: ArrivalField, value: Any) -> None:
    if not filled(value):
        return
    valid = isinstance(value, str) and len(value) <= 4000 and "\x00" not in value
    if field.type == "checkbox":
        valid = isinstance(value, bool)
    elif valid:
        try:
            if field.type == "number":
                valid = len(value) <= 64 and Decimal(value).is_finite()
            elif field.type == "date":
                valid = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))
                date.fromisoformat(value)
            elif field.type == "time":
                valid = bool(re.fullmatch(r"\d{2}:\d{2}(:\d{2})?", value))
                time.fromisoformat(value)
            elif field.type == "select":
                valid = value in field.options
            elif field.type == "text":
                valid = len(value) <= 1000
        except (ValueError, InvalidOperation):
            valid = False
    if not valid:
        raise HTTPException(422, f"Проверьте значение поля «{field.label}».")


def missing_required(field: ArrivalField, value: Any) -> bool:
    return (
        field.required
        and field.inForm
        and (not filled(value) or (field.type == "checkbox" and value is not True))
    )


def validate_values(values: dict[str, Any], fields: dict[str, ArrivalField], scope: str) -> None:
    for id, value in values.items():
        field = fields.get(id)
        if field is None or field.scope != scope:
            raise HTTPException(422, "Неизвестное поле или неверное размещение. Обновите страницу.")
        validate_field_value(field, value)
    for field in fields.values():
        if field.scope == scope and missing_required(field, values.get(field.id)):
            raise HTTPException(422, f"Заполните обязательное поле «{field.label}».")


def validate_plan_volume(people: list[dict[str, Any]], values: dict[str, Any]) -> None:
    total = sum(len(str(value)) for value in values.values()) + sum(
        len(person["full_name"])
        + sum(len(str(value)) for value in person["custom_values"].values())
        for person in people
    )
    if total > 4_000_000:
        raise HTTPException(422, "Слишком большой объём дополнительных сведений заезда.")


def manager_snapshot(user: User) -> dict[str, int | str]:
    """ФИО на момент назначения, даже если аккаунт позднее изменят."""
    return {"id": user.id, "full_name": user.full_name}


def arrival_managers(db: Session, organization_id: int) -> list[dict[str, int | str]]:
    from sqlalchemy import and_

    from app.models.role_permission import OrganizationRole, RolePermission

    rows = db.execute(
        select(User.id, User.full_name)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .join(OrganizationRole, OrganizationRole.id == OrganizationMember.role_id)
        .join(
            RolePermission,
            and_(
                RolePermission.role_id == OrganizationRole.id,
                RolePermission.permission_key == "dormitories",
                RolePermission.level == "edit",
            ),
        )
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationRole.organization_id == organization_id,
            OrganizationRole.is_owner.is_(False),
            OrganizationMember.deactivated_at.is_(None),
            User.is_active.is_(True),
        )
        .order_by(User.full_name, User.id)
    )
    return [{"id": user_id, "full_name": name} for user_id, name in rows]


def plan_values(
    payload: ArrivalInput,
    plan: ArrivalPlan,
    config: ArrivalSettings | None,
    user: User,
    db: Session,
    organization_id: int,
) -> dict[str, Any]:
    revision = config.revision if config else 0
    if payload.people is not None and payload.settings_revision != revision:
        raise HTTPException(409, "Поля заезда уже изменены. Закройте окно и обновите страницу.")
    configuration = configuration_for(config)
    retired = config.retired_fields or {} if config else {}
    fields = {
        field["id"]: ArrivalField.model_validate(field)
        for field in [*retired.values(), *configuration["fields"]]
    }
    employee_field_ids = {field.id for field in fields.values() if field.employeeField}
    people: list[dict[str, Any]]
    if payload.people is None:
        if used_values([plan]):
            raise HTTPException(
                409, "Запись содержит дополнительные поля. Обновите страницу перед изменением."
            )
        # Для нового количества сохраняются позиционные пустые строки и стабильные ID.
        people = [
            {
                "id": str(uuid5(NAMESPACE_URL, f"arrival:{plan.id}:{index}")),
                "full_name": payload.names[index] if index < len(payload.names) else "",
                "custom_values": {},
            }
            for index in range(payload.count)
        ]
    else:
        people = []
        for item in payload.people:
            dumped = item.model_dump(mode="json", exclude={"employee_id", "manager_id"})
            if item.employee_id is not None:
                dumped["employee_id"] = str(item.employee_id)
            people.append(dumped)
    validate_values(payload.custom_values, fields, "arrival")
    previous = effective_people(plan) if isinstance(payload, ArrivalUpdate) else []
    previous_ids = {person["id"]: person for person in previous}
    assigned = {
        str(item.id): item.manager_id
        for item in payload.people or []
        if item.manager_id is not None
    }
    managers = (
        {item["id"]: item for item in arrival_managers(db, organization_id)} if assigned else {}
    )
    for index, person in enumerate(people):
        old = previous_ids.get(person["id"])
        if payload.people is None and index < len(previous):
            old = previous[index]
        if old and not person.get("employee_id"):
            person["id"] = old["id"]
            person["full_name"] = old["full_name"]
            if old.get("employee_id"):
                person["employee_id"] = old["employee_id"]
        employee_id = person.get("employee_id")
        values = {
            key: value
            for key, value in person["custom_values"].items()
            if key not in employee_field_ids
        }
        try:
            validate_values(values, fields, "person")
        except HTTPException as exc:
            raise HTTPException(exc.status_code, f"Человек № {index + 1}: {exc.detail}") from exc
        if old and old.get("employee_id") == employee_id:
            # У старых строк автор неизвестен. Редактор не становится их автором.
            if "manager" in old:
                person["manager"] = old["manager"]
            # Снимки старых строк сохраняются, но новые номера из формы не принимаются.
            values.update(
                (id, value)
                for id, value in old.get("custom_values", {}).items()
                if id in employee_field_ids
            )
        else:
            person["manager"] = manager_snapshot(user)
        if person["id"] in assigned:
            manager = managers.get(assigned[person["id"]])
            if not manager:
                raise HTTPException(422, "Выберите действующего менеджера вашей организации.")
            person["manager"] = manager
        person["custom_values"] = values
    return {
        "dormitory_id": payload.dormitory_id,
        "date": payload.date,
        "count": payload.count,
        "people": people,
        "custom_values": payload.custom_values,
    }
