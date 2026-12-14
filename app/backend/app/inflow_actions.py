"""Приток остаётся журналом; результат создаётся из совпадающих активных столбцов."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.inflow_entry import saved_resident_data
from app.models.hostel import Hostel
from app.models.inflow import PersonnelInflow
from app.models.personnel import EmployeeEvent
from app.outflow_fields import manual_outflow_columns, outflow_fields, sync_copied_departure_date
from app.personnel import digest
from app.schemas.inflow import InflowActionPreview, TransferHostelOption, UpdateInflowRequest
from app.schemas.outflow import UpdateOutflowRequest
from app.schemas.resident import UpdateResidentRequest
from app.schemas.table_column import ColumnResponse
from app.schemas.transfer_columns import TransferWarning
from app.section_state import require_section_writable
from app.table_data import ensure_columns, lock_dormitory, named_phone_column
from app.transfer_columns import TransferColumns, matching_value

InflowAction = Literal["settle", "outflow"]


@dataclass
class InflowPlan:
    source: PersonnelInflow
    fields: dict[str, Any]
    custom: dict[str, Any]
    preview: InflowActionPreview


def previously_filled_cells(db: Session, row: PersonnelInflow) -> set[str]:
    """По истории строки отличить очищенные ячейки от изначально пустых."""
    snapshots: Iterable[dict[str, Any]] = db.scalars(
        select(EmployeeEvent.snapshot).where(
            EmployeeEvent.employee_id == row.employee_id,
            EmployeeEvent.dormitory_id == row.dormitory_id,
            EmployeeEvent.source_table == "inflow",
            EmployeeEvent.source_id == row.id,
        )
    )
    filled: set[str] = set()
    for snapshot in snapshots:
        filled.update(
            field
            for field in UpdateInflowRequest.model_fields
            if snapshot.get(field) not in (None, "")
        )
        filled.update(
            key
            for key, value in (snapshot.get("custom_values") or {}).items()
            if value not in (None, "")
        )
    return filled


def prepare_inflow_action(
    db: Session, dormitory_id: int, row_id: int, action: InflowAction
) -> InflowPlan:
    lock_dormitory(db, dormitory_id)
    destination: Literal["residents", "outflow"] = "residents" if action == "settle" else "outflow"
    require_section_writable(db, dormitory_id, "inflow")
    require_section_writable(db, dormitory_id, destination)
    row = db.scalar(
        select(PersonnelInflow)
        .where(PersonnelInflow.id == row_id, PersonnelInflow.dormitory_id == dormitory_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise HTTPException(404, "Строка притока не найдена")
    if row.processed_as:
        raise HTTPException(409, "Эта строка притока уже обработана. Обновите список")
    transfer = (row.resident_values or {}).get("transfer") if action == "settle" else None
    transfer_departure = date.fromisoformat(transfer["departure_date"]) if transfer else None
    filled_before = previously_filled_cells(db, row) if transfer else set()
    sources = ensure_columns(db, dormitory_id, "inflow")
    targets = ensure_columns(db, dormitory_id, destination)
    mapping = TransferColumns(
        db, sources, targets, manual_outflow_columns(targets) if action == "outflow" else None
    )
    fields, custom = saved_resident_data(db, row, targets) if action == "settle" else ({}, {})
    if action == "settle":
        # Строка притока хранит актуальную личность: sync_card_identity переписывает
        # её поля при правке карточки, а PATCH — при ручной правке строки. Снимок
        # `resident_values` может быть старее, поэтому уточняем уже перенесённые поля (#350).
        for field in ("full_name", "personnel_number"):
            value = getattr(row, field, None)
            if field in fields and value is not None:
                fields[field] = value
        # Телефона нет в модели строки: берём его из системного named-столбца притока.
        # Столбец может быть скрыт в архивные, но телефон карточки пишется и туда (#366),
        # поэтому читаем и архивные; пустой телефон карточки столбец не затирает — в
        # `fields["phone"]` попадает сохранённое значение строки.
        phone_column = named_phone_column(sources, include_archived=True)
        if phone_column is not None:
            phone = (row.custom_values or {}).get(str(phone_column.id))
            if not transfer or phone is not None or "phone" not in fields:
                fields["phone"] = phone
    matched: list[str] = []
    warnings: list[TransferWarning] = []
    used = {
        column.id for column in targets if column.builtin_key in fields or str(column.id) in custom
    }
    copied: set[int] = set()
    # Значение из формы заселения можно заменить выбранным значением из притока.
    occupied: set[int] = set()
    title = "Проживающие" if action == "settle" else "Отток"
    schema = UpdateResidentRequest if action == "settle" else UpdateOutflowRequest
    for source in sources:
        if source.archived or source.kind == "action":
            continue
        matches = mapping.matches(source)
        reason = ""
        if not matches:
            reason = f"В таблице «{title}» нет этого столбца"
        elif mapping.ambiguous(source, matches):
            reason = "Совпадение названий неоднозначно"
        elif source.kind != matches[0].kind:
            reason = "Типы столбцов отличаются"
        if reason:
            warnings.append(TransferWarning(column=source.name, reason=reason))
            continue
        target = matches[0]
        try:
            value = matching_value(source, target, row)
            current = (
                fields.get(target.builtin_key) if target.builtin_key else custom.get(str(target.id))
            )
            if (
                (transfer or target.id in mapping.reserved)
                and value is None
                and current not in (None, "")
                and (source.builtin_key or str(source.id)) not in filled_before
            ):
                continue
            if target.builtin_key:
                validated = schema.model_validate({target.builtin_key: value})
                fields[target.builtin_key] = getattr(validated, target.builtin_key)
            else:
                if value is None:
                    custom.pop(str(target.id), None)
                else:
                    custom[str(target.id)] = value
            used.add(target.id)
            copied.add(source.id)
            if value is not None:
                occupied.add(target.id)
            matched.append(source.name)
        except (HTTPException, ValidationError):
            warnings.append(
                TransferWarning(
                    column=source.name, reason="Значение не подходит для столбца назначения"
                )
            )
    if (
        fields.get("shift_start")
        and fields.get("shift_end")
        and fields["shift_end"] < fields["shift_start"]
    ):
        raise HTTPException(422, "Конец вахты раньше начала. Исправьте даты в притоке")
    form_fields = outflow_fields(db, dormitory_id, targets) if action == "outflow" else None
    if form_fields is not None:
        sync_copied_departure_date(form_fields.departure_column, fields, custom)
    transfer_hostels = (
        [
            TransferHostelOption.model_validate(hostel, from_attributes=True)
            for hostel in db.scalars(
                select(Hostel)
                .where(Hostel.dormitory_id == dormitory_id)
                .order_by(Hostel.name, Hostel.id)
            )
        ]
        if transfer_departure
        and any(col.builtin_key == "hostel_id" and not col.archived for col in targets)
        else []
    )
    # Место проживания берётся из формы добавления, а не из даты заселения.
    token = digest(
        {
            "dormitory": dormitory_id,
            "source_id": row_id,
            "action": action,
            "employee_id": row.employee_id,
            "source": {key: getattr(row, key) for key in UpdateInflowRequest.model_fields},
            "custom_values": row.custom_values,
            "resident_values": row.resident_values,
            "sources": [ColumnResponse.model_validate(col).model_dump() for col in sources],
            "targets": [ColumnResponse.model_validate(col).model_dump() for col in targets],
            "fields": fields,
            "custom": custom,
            "column_mappings": mapping.stored,
            "transfer_hostels": [hostel.model_dump() for hostel in transfer_hostels],
        }
    )
    return InflowPlan(
        row,
        fields,
        custom,
        InflowActionPreview(
            destination=destination,
            preview_token=token,
            matched_columns=matched,
            warnings=warnings,
            empty_columns=[
                col.name
                for col in targets
                if not col.archived and col.kind != "action" and col.id not in used
            ],
            fields=form_fields,
            departure_date=fields.get("departure_date"),
            settlement_date=row.settlement_date if action == "settle" else None,
            transfer_departure_date=transfer_departure,
            transfer_hostel_id=fields.get("hostel_id") if transfer else None,
            transfer_hostels=transfer_hostels,
            column_choices=mapping.choices(row, copied=copied, occupied=occupied, schema=schema),
        ),
    )
