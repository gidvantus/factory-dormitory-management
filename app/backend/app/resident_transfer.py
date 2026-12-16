"""Перевод по текущей структуре таблиц с проверкой подтверждённого снимка."""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.hostel_resident_fields import set_occupancy_day
from app.inflow_entry import copy_entry_to_inflow
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.resident import Resident
from app.outflow_departure_cancellation import resident_restore_snapshot
from app.outflow_fields import apply_outflow_fields
from app.personnel import (
    RESIDENT_OUTFLOW_TITLE,
    digest,
    employee_by_number,
    employee_group,
    record_changed,
    resident_number_is_ambiguous,
)
from app.resident_outflow import OutflowPlan, prepare_outflow
from app.schemas.resident import UpdateResidentRequest
from app.schemas.resident_transfer import (
    TransferPreviewResponse,
    TransferResidentRequest,
    TransferResidentResponse,
)
from app.schemas.table_column import ColumnResponse
from app.schemas.transfer_columns import TransferWarning
from app.section_state import require_section_writable
from app.table_data import ensure_columns, lock_dormitory, named_phone_column, normalize_value
from app.transfer_columns import TransferColumns, matching_value, normalized_name


@dataclass
class TransferPlan:
    outflow: OutflowPlan
    employee_id: str
    inflow_fields: dict[str, Any]
    inflow_custom: dict[str, Any]
    resident_values: dict[str, Any]
    preview: TransferPreviewResponse


def hostel_value(db: Session, resident: Resident, target_id: int, month: date) -> int | None:
    if resident.hostel_id is None:
        return None
    source = db.get(Hostel, resident.hostel_id)
    hostels = db.scalars(
        select(Hostel)
        .where(
            Hostel.dormitory_id == target_id,
            Hostel.active_from_month <= month,
            or_(Hostel.active_until_month.is_(None), Hostel.active_until_month > month),
        )
        .with_for_update()
    )
    matches = [
        hostel
        for hostel in hostels
        if source is not None and normalized_name(hostel.name) == normalized_name(source.name)
    ]
    if len(matches) != 1:
        raise HTTPException(422, "В новом общежитии нет действующего хостела с таким названием")
    return matches[0].id


def prepare_transfer(
    db: Session, source_id: int, resident_id: int, target_id: int, month: date
) -> TransferPlan:
    if source_id == target_id:
        raise HTTPException(422, "Выберите другое общежитие")
    # Единый порядок замков исключает взаимную блокировку встречных переводов.
    for dormitory_id in sorted((source_id, target_id)):
        lock_dormitory(db, dormitory_id)
        require_section_writable(db, dormitory_id, "residents")
    require_section_writable(db, target_id, "inflow")
    target_dormitory = db.get(Dormitory, target_id)
    assert target_dormitory is not None
    if target_dormitory.is_archived:
        raise HTTPException(409, "Нельзя перевести в архивное общежитие. Сначала восстановите его")
    resident = db.scalar(
        select(Resident)
        .where(Resident.id == resident_id, Resident.dormitory_id == source_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if resident is None:
        raise HTTPException(404, "Проживающий не найден в исходном общежитии")
    sources = ensure_columns(db, source_id, "residents")
    targets = ensure_columns(db, target_id, "residents")
    mapping = TransferColumns(db, sources, targets)
    fields: dict[str, Any] = {}
    custom: dict[str, Any] = {}
    matched: list[str] = []
    warnings: list[TransferWarning] = []
    used: set[int] = set()
    copied: set[int] = set()
    occupied: set[int] = set()
    for source in sources:
        if source.kind == "action":
            continue
        raw_value = (
            getattr(resident, source.builtin_key, None)
            if source.builtin_key
            else resident.custom_values.get(str(source.id))
        )
        if source.archived:
            if raw_value is not None and raw_value != "":
                warnings.append(
                    TransferWarning(column=source.name, reason="Столбец скрыт в исходной таблице")
                )
            continue
        matches = mapping.matches(source)
        if not matches:
            warnings.append(
                TransferWarning(column=source.name, reason="В новом общежитии нет этого столбца")
            )
            continue
        if mapping.ambiguous(source, matches):
            warnings.append(
                TransferWarning(column=source.name, reason="Совпадение названий неоднозначно")
            )
            continue
        target = matches[0]
        if source.kind != target.kind:
            warnings.append(
                TransferWarning(column=source.name, reason="В новом общежитии другой тип столбца")
            )
            continue
        try:
            value = (
                hostel_value(db, resident, target_id, month)
                if source.kind == "hostel"
                else matching_value(source, target, resident)
            )
            if target.builtin_key:
                validated = UpdateResidentRequest.model_validate({target.builtin_key: value})
                fields[target.builtin_key] = getattr(validated, target.builtin_key)
            elif value is not None:
                custom[str(target.id)] = value
            used.add(target.id)
            copied.add(source.id)
            if value is not None:
                occupied.add(target.id)
            matched.append(source.name)
        except HTTPException as caught:
            warnings.append(TransferWarning(column=source.name, reason=str(caught.detail)))
        except ValidationError:
            warnings.append(
                TransferWarning(
                    column=source.name, reason="Значение не подходит для нового столбца"
                )
            )
    if (
        fields.get("shift_start") is not None
        and fields.get("shift_end") is not None
        and fields["shift_end"] < fields["shift_start"]
    ):
        for key in ("shift_start", "shift_end"):
            col = next(col for col in targets if col.builtin_key == key)
            fields.pop(key)
            used.discard(col.id)
            if col.name in matched:
                matched.remove(col.name)
            warnings.append(TransferWarning(column=col.name, reason="Конец вахты раньше начала"))
    empty = [
        col.name
        for col in targets
        if not col.archived and col.kind != "action" and col.id not in used
    ]
    # Тот же человек узнаётся по карточке, а не по изменяемому номеру (#348).
    employee_id = resident.employee_id
    if employee_id is None:
        if (number := fields.get("personnel_number")) and db.scalar(
            select(Resident.id).where(
                Resident.dormitory_id == target_id,
                func.lower(func.trim(Resident.personnel_number)) == number.lower(),
            )
        ) is not None:
            raise HTTPException(409, "В новом общежитии уже есть проживающий с этим Т/н")
        legacy_employee = employee_by_number(
            db, target_dormitory.organization_id, resident.personnel_number
        )
        if (
            legacy_employee is None
            or resident_number_is_ambiguous(
                db, source_id, resident.personnel_number, exclude_id=resident.id
            )
            or (
                resident.full_name
                and legacy_employee.full_name
                and normalized_name(resident.full_name)
                != normalized_name(legacy_employee.full_name)
            )
        ):
            raise HTTPException(409, "Перед переводом привяжите проживающего к карточке сотрудника")
        employee_id = legacy_employee.id
    employee, employee_ids = employee_group(db, employee_id)
    if (
        db.scalar(
            select(Resident.id).where(
                Resident.dormitory_id == target_id, Resident.employee_id.in_(employee_ids)
            )
        )
        is not None
    ):
        raise HTTPException(409, "В новом общежитии уже есть проживание этого сотрудника")
    outflow = prepare_outflow(db, source_id, resident_id, legacy_employee_id=employee_id)
    inflow_columns = ensure_columns(db, target_id, "inflow")
    future_resident = Resident(custom_values=custom, **fields)
    inflow_fields, inflow_custom = copy_entry_to_inflow(future_resident, targets, inflow_columns)
    inflow_fields.pop("settlement_date", None)
    for role in ("full_name", "personnel_number"):
        if not inflow_fields.get(role):
            inflow_fields[role] = getattr(employee, role, None) or getattr(resident, role)
    phone_column = named_phone_column(inflow_columns, include_archived=True)
    phone = employee.phone or fields.get("phone") or resident.phone
    if phone_column is not None and phone:
        inflow_custom[str(phone_column.id)] = normalize_value(phone_column, phone)
    json_fields = UpdateResidentRequest.model_validate(fields).model_dump(
        mode="json", exclude_unset=True
    )
    resident_values = {
        "month": month.isoformat(),
        "columns": {
            str(col.id): {
                "kind": col.kind,
                "value": json_fields[col.builtin_key] if col.builtin_key else custom[str(col.id)],
            }
            for col in targets
            if not col.archived and (col.builtin_key in json_fields or str(col.id) in custom)
        },
    }
    snapshot = {
        "source": source_id,
        "resident_id": resident_id,
        "target": target_id,
        "month": month,
        "employee_id": employee_id,
        "resident": {key: getattr(resident, key) for key in UpdateResidentRequest.model_fields},
        "custom_values": resident.custom_values,
        "sources": [ColumnResponse.model_validate(col).model_dump() for col in sources],
        "targets": [ColumnResponse.model_validate(col).model_dump() for col in targets],
        "inflow_columns": [
            ColumnResponse.model_validate(col).model_dump() for col in inflow_columns
        ],
        "inflow_fields": inflow_fields,
        "inflow_custom": inflow_custom,
        "outflow_token": outflow.preview.preview_token,
        "fields": fields,
        "custom": custom,
        "column_mappings": mapping.stored,
        "warnings": [warning.model_dump() for warning in warnings],
    }
    return TransferPlan(
        outflow=outflow,
        employee_id=employee_id,
        inflow_fields=inflow_fields,
        inflow_custom=inflow_custom,
        resident_values=resident_values,
        preview=TransferPreviewResponse(
            target_dormitory_id=target_id,
            matched_columns=matched,
            warnings=warnings,
            empty_columns=empty,
            preview_token=digest(snapshot),
            column_choices=mapping.choices(
                resident, copied=copied, occupied=occupied, schema=UpdateResidentRequest
            ),
            outflow=outflow.preview,
        ),
    )


def execute_transfer(
    db: Session, plan: TransferPlan, payload: TransferResidentRequest, actor_id: int
) -> TransferResidentResponse:
    if payload.preview_token != plan.preview.preview_token:
        raise HTTPException(
            409, "Данные, столбцы или выплаты изменились. Повторно проверьте перевод"
        )
    if (plan.preview.warnings or plan.outflow.preview.warnings) and not payload.confirm_loss:
        raise HTTPException(409, "Подтвердите перевод без перечисленных полей")
    resident = plan.outflow.resident
    source_id = resident.dormitory_id
    arrived = db.scalar(
        select(func.max(PersonnelInflow.settlement_date)).where(
            PersonnelInflow.dormitory_id == source_id,
            PersonnelInflow.processed_as == "residents",
            PersonnelInflow.processed_row_id == resident.id,
        )
    )
    if arrived is not None and payload.departure_date < arrived:
        raise HTTPException(422, "Дата выезда раньше даты заселения в текущее общежитие")
    apply_outflow_fields(
        db,
        source_id,
        plan.outflow.fields,
        plan.outflow.custom,
        {"reason": payload.reason, "departure_date": payload.departure_date},
    )
    outflow = PersonnelOutflow(
        dormitory_id=source_id,
        employee_id=plan.employee_id,
        custom_values=plan.outflow.custom,
        **plan.outflow.fields,
    )
    db.add(outflow)
    db.flush()
    inflow = PersonnelInflow(
        dormitory_id=payload.target_dormitory_id,
        employee_id=plan.employee_id,
        custom_values=plan.inflow_custom,
        resident_values={
            **plan.resident_values,
            "transfer": {
                "source_dormitory_id": source_id,
                "source_outflow_id": outflow.id,
                "source_resident_id": resident.id,
                "departure_date": payload.departure_date.isoformat(),
            },
        },
        **plan.inflow_fields,
    )
    db.add(inflow)
    db.flush()
    resident.employee_id = plan.employee_id
    record_changed(
        db,
        resident,
        actor_id,
        kind="outflow",
        title=RESIDENT_OUTFLOW_TITLE,
        happened_on=payload.departure_date,
        snapshot_extra={
            "resident_record": resident_restore_snapshot(resident),
            "deleted_payment_count": len(plan.outflow.payments),
            "source_resident_id": resident.id,
            "transfer_inflow_id": inflow.id,
            "departure_inclusive": True,
        },
    )
    record_changed(
        db,
        outflow,
        actor_id,
        snapshot_extra={"source_resident_id": resident.id, "transfer_inflow_id": inflow.id},
    )
    record_changed(db, inflow, actor_id)
    for payment in plan.outflow.payments:
        db.delete(payment)
    set_occupancy_day(resident, payload.departure_date + timedelta(days=1), allow_future=True)
    db.delete(resident)
    return TransferResidentResponse(outflow_id=outflow.id, inflow_id=inflow.id)
