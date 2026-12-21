"""Перенос подтверждённого предприезда в «Приток» того же общежития."""

from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import arrival_workflow
from app.arrival_plans import plan_cards, plan_response
from app.arrival_settings import configuration_for, filled
from app.dormitory_arrivals import form_fields, person_values
from app.models.arrival_plan import ArrivalPlan, ArrivalSettings
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.resident import Resident
from app.models.table_column import TableColumn
from app.occupancy import require_not_occupied
from app.personnel import digest, employee_group, record_changed
from app.schemas.arrival_workflow import ArrivalMappingInput, VisitMark
from app.schemas.inflow import UpdateInflowRequest
from app.section_state import require_section_writable
from app.system_identity import name_key
from app.table_data import ensure_columns, named_phone_column, normalize_value
from app.transfer_columns import normalized_name

ROUTE = "arrival_plan:inflow"
# Ноль — явное решение пропускать поле, отсутствие ключа — связь ещё не настроена.
SKIP = 0


def compatible(kind: str, column: TableColumn) -> bool:
    if column.kind == "text":
        return True
    if column.kind == "select":
        return kind in ("text", "select")
    return column.kind in ("number", "date", "checkbox") and column.kind == kind


def convert(column: TableColumn, value: Any) -> Any:
    if column.kind == "text" and isinstance(value, bool):
        value = "Да" if value else "Нет"
    if column.kind == "select":
        matches = [
            option["id"]
            for option in column.options
            if not option["archived"]
            and normalized_name(option["label"]) == normalized_name(str(value))
        ]
        if len(matches) != 1:
            raise HTTPException(422, f"В списке «{column.name}» нет подходящего варианта")
        value = matches[0]
    return normalize_value(column, value)


class ArrivalInflowMapping:
    """Связи общие для всех представлений плана внутри одного общежития."""

    def __init__(self, db: Session, dorm: Dormitory):
        self.dorm = dorm
        require_section_writable(db, dorm.id, "inflow")
        columns = ensure_columns(db, dorm.id, "inflow")
        self.columns = {col.id: col for col in columns if col.kind != "action" and not col.fill}
        settings = configuration_for(db.get(ArrivalSettings, dorm.organization_id))
        self.fields = {
            field["id"]: field
            for field in form_fields(settings, include_identity=True)
            if field["id"] != "status"
        }
        roles = {
            "person:" + field["id"]: field["employeeField"]
            for field in settings["fields"]
            if field.get("employeeField")
        }
        roles["full_name"] = "full_name"
        self.roles = roles
        phone = named_phone_column(columns, include_archived=True)
        builtins = {col.builtin_key: col.id for col in self.columns.values() if col.builtin_key}
        if phone:
            builtins["phone"] = phone.id
        self.identity = {field: builtins[role] for field, role in roles.items() if role in builtins}
        self.targets = {
            field: [
                col.id
                for col in self.columns.values()
                if not col.archived
                and col.id not in self.identity.values()
                and compatible(spec["kind"], col)
            ]
            for field, spec in self.fields.items()
        }
        stored = (dorm.transfer_column_mappings or {}).get(ROUTE, {})
        self.selected = {
            key: target
            for key, target in stored.items()
            if key in self.fields and (target == SKIP or target in self.targets[key])
        }
        # Сохранённые назначения важнее совпадений по названию. Повреждённую
        # связь нельзя молча заменить другой после удаления столбца.
        reserved = set(self.selected.values())
        suggested: dict[str, int] = {}
        for key, spec in self.fields.items():
            if key in stored or key in roles:
                continue
            candidates = [
                ident
                for ident in self.targets[key]
                if ident not in reserved
                and name_key(self.columns[ident].name) == name_key(spec["label"])
            ]
            builtin = {
                "date": "settlement_date",
                "person:shifts": "shift_count",
                "arrival:comment": "notes",
            }.get(key)
            if not candidates and builtin and builtins.get(builtin) in self.targets[key]:
                candidates = [builtins[builtin]]
            if len(candidates) == 1 and candidates[0] not in reserved:
                suggested[key] = candidates[0]
        for key, ident in suggested.items():
            if list(suggested.values()).count(ident) == 1:
                self.selected[key] = ident
        self.revision = digest(
            {
                "fields": self.fields,
                "roles": roles,
                "saved": stored,
                "columns": [
                    (col.id, col.name, col.kind, col.options, col.archived, col.builtin_key)
                    for col in self.columns.values()
                ],
            }
        )

    def response(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "fields": [
                {
                    "id": key,
                    "label": spec["label"],
                    "kind": spec["kind"],
                    "system": self.columns[self.identity[key]].name
                    if key in self.identity
                    else None,
                    "targets": [
                        {
                            "id": ident,
                            "name": self.columns[ident].name,
                            "kind": self.columns[ident].kind,
                        }
                        for ident in self.targets[key]
                    ],
                    "target_id": self.selected.get(key) or None,
                }
                for key, spec in self.fields.items()
            ],
        }

    def save(self, payload: ArrivalMappingInput) -> None:
        if payload.revision != self.revision:
            raise HTTPException(409, "Настройки изменились. Обновите список полей.")
        if payload.mappings.keys() != self.fields.keys():
            raise HTTPException(422, "Проверьте соответствия для всех полей заезда.")
        used: set[int] = set()
        for key, target in payload.mappings.items():
            if target is None:
                continue
            if target not in self.targets[key]:
                raise HTTPException(422, "Выберите совместимый столбец «Притока» этого общежития.")
            if target in used:
                raise HTTPException(
                    422, "В один столбец «Притока» можно передать только одно поле."
                )
            used.add(target)
        self.dorm.transfer_column_mappings = {
            **(self.dorm.transfer_column_mappings or {}),
            ROUTE: {key: value or SKIP for key, value in payload.mappings.items()},
        }

    def row(self, values: dict[str, Any], employee_id: str) -> PersonnelInflow:
        fields: dict[str, Any] = {}
        custom: dict[str, Any] = {}
        missing: list[str] = []
        for key, spec in self.fields.items():
            value = values.get(key)
            if not filled(value):
                continue
            if key in self.roles and self.roles[key] != "phone":
                fields[self.roles[key]] = value
            if key in self.identity and self.roles[key] == "phone":
                custom[str(self.identity[key])] = normalize_value(
                    self.columns[self.identity[key]], value
                )
            target = self.selected.get(key)
            if target is None:
                # Автор — служебный атрибут строки, всегда доступен в самом плане.
                if key not in self.roles and key != "manager" and value is not False:
                    missing.append(spec["label"])
                continue
            if target == SKIP:
                continue
            col = self.columns[target]
            try:
                converted = convert(col, value)
                if col.builtin_key:
                    parsed = UpdateInflowRequest.model_validate({col.builtin_key: converted})
                    fields[col.builtin_key] = getattr(parsed, col.builtin_key)
                else:
                    custom[str(col.id)] = converted
            except (HTTPException, ValidationError) as err:
                raise HTTPException(
                    422,
                    {
                        "code": "arrival_mapping",
                        "message": f"Значение поля «{spec['label']}» не подходит "
                        f"для столбца «{col.name}». Проверьте формат и варианты списка.",
                    },
                ) from err
        if missing:
            raise HTTPException(
                409,
                {
                    "code": "arrival_mapping",
                    "message": "Выберите столбцы «Притока» для полей "
                    + ", ".join(f"«{name}»" for name in missing)
                    + ".",
                },
            )
        return PersonnelInflow(
            dormitory_id=self.dorm.id, employee_id=employee_id, custom_values=custom, **fields
        )


def confirm_arrival(
    db: Session,
    dorm: Dormitory,
    payload: VisitMark,
    actor_id: int,
) -> PersonnelInflow | None:
    plan = db.scalar(
        select(ArrivalPlan)
        .where(
            ArrivalPlan.id == str(payload.plan_id),
            ArrivalPlan.dormitory_id == dorm.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if plan is None:
        raise HTTPException(404, "Заезд не найден в этом общежитии.")
    person_id = str(payload.person_id)
    visit = arrival_workflow.visit_of(plan, person_id)
    if visit and visit.status == payload.status:
        return None
    arrival_workflow.check_revision(plan, payload.revision)
    if visit and visit.status not in ("expected", "no_show"):
        raise HTTPException(409, "Сотрудник уже отмечен. Обновите список заездов.")
    person = arrival_workflow.person_of(plan, person_id)
    row = None
    if payload.status == "arrived":
        if not person.get("employee_id"):
            raise HTTPException(422, "Сначала выберите карточку сотрудника в плане заездов.")
        cards, card_fields = plan_cards(db, [plan], include_fields=True)
        data = plan_response(plan, cards, card_fields)
        employee_id = data["employee_ids"].get(person_id)
        if not employee_id:
            raise HTTPException(409, "Карточка сотрудника недоступна. Проверьте план заездов.")
        employee, members = employee_group(db, employee_id)
        require_not_occupied(db, employee.id, dorm.id)
        if db.scalar(
            select(Resident.id).where(
                Resident.dormitory_id == dorm.id, Resident.employee_id.in_(members)
            )
        ):
            raise HTTPException(409, "Сотрудник уже проживает в этом общежитии.")
        if db.scalar(
            select(PersonnelInflow.id).where(
                PersonnelInflow.dormitory_id == dorm.id,
                PersonnelInflow.employee_id.in_(members),
                PersonnelInflow.processed_as.is_(None),
            )
        ):
            raise HTTPException(
                409,
                "В «Притоке» уже есть необработанная строка этого сотрудника. "
                "Проверьте её перед подтверждением.",
            )
        item = next(item for item in data["people"] if item["id"] == person_id)
        row = ArrivalInflowMapping(db, dorm).row(person_values(data, item), employee.id)
        db.add(row)
        db.flush()
        record_changed(db, row, actor_id, title="Приток · подтверждён приезд из плана заездов")
    arrival_workflow.mark(
        plan,
        person_id,
        payload.status,
        payload.revision,
        actor_id,
        inflow_id=row.id if row else None,
    )
    return row
