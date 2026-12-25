"""Дата перевода и синхронное исправление выезда до заселения в новом общежитии."""

from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import hostel_occupancy
from app.inflow_actions import prepare_inflow_action
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelOccupancyChange
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.personnel import EmployeeEvent
from app.models.resident import ResidentHistory
from app.outflow_departure_cancellation import linked_departure, outflow_events
from app.outflow_fields import apply_outflow_fields
from app.personnel import identity_lock, record_changed
from app.schemas.inflow import TransferDepartureCorrection
from app.section_state import require_section_writable
from app.table_data import lock_dormitory


def validate_transfer_departure(db: Session, source_id: int, resident_id: int, day: date) -> None:
    if day > hostel_occupancy.occupancy_today():
        raise HTTPException(422, "Дата оттока при переводе не может быть позже сегодняшнего дня")
    arrived = db.scalar(
        select(func.max(PersonnelInflow.settlement_date)).where(
            PersonnelInflow.dormitory_id == source_id,
            PersonnelInflow.processed_as == "residents",
            PersonnelInflow.processed_row_id == resident_id,
        )
    )
    if arrived is not None and day < arrived:
        raise HTTPException(422, "Дата выезда раньше даты заселения в текущее общежитие")


def inconsistent_transfer() -> HTTPException:
    return HTTPException(
        409, "Не удалось однозначно связать перевод с выездом. Проверьте историю проживания"
    )


def reschedule_closure(db: Session, source: Dormitory, departure: EmployeeEvent, day: date) -> None:
    # День выезда при переводе включён в проживание. История и счётчики
    # заканчивают учитывать сотрудника только со следующего дня.
    old_end = departure.happened_on + timedelta(days=1)
    end = day + timedelta(days=1)
    periods = list(
        db.scalars(
            select(ResidentHistory)
            .where(
                ResidentHistory.dormitory_id == source.id,
                ResidentHistory.resident_id == departure.source_id,
            )
            .order_by(ResidentHistory.ends_on)
        )
    )
    changes = list(
        db.scalars(
            select(HostelOccupancyChange)
            .join(Hostel)
            .where(
                Hostel.dormitory_id == source.id,
                HostelOccupancyChange.resident_id == departure.source_id,
            )
            .order_by(HostelOccupancyChange.id)
        )
    )
    hostel_id = departure.snapshot.get("hostel_id")
    if hostel_id is not None and (
        not changes
        or changes[-1].hostel_id != hostel_id
        or changes[-1].day != old_end
        or changes[-1].total != -1
    ):
        raise inconsistent_transfer()
    if any(change.day > old_end for change in changes) or (
        periods and periods[-1].ends_on > old_end
    ):
        raise inconsistent_transfer()
    if end > old_end:
        # При закрытии задним числом могли схлопнуться смены хостела.
        # Нельзя восстанавливать отсутствующие периоды догадкой.
        if end > source.resident_history_since:
            if not periods or periods[-1].ends_on != old_end:
                raise inconsistent_transfer()
            periods[-1].ends_on = end
        if any(
            change.day == old_end for change in (changes[:-1] if hostel_id is not None else changes)
        ):
            raise inconsistent_transfer()
        if hostel_id is not None:
            changes[-1].day = end
    else:
        # Как при выезде задним числом, обрезаем все последующие интервалы
        # именно этого проживания, в том числе при смене хостела.
        for period in periods:
            if period.starts_on >= end:
                db.delete(period)
            elif period.ends_on > end:
                period.ends_on = end
        for change in changes:
            if change.day > end:
                change.day = end


def correct_transfer_departure(
    db: Session,
    source: Dormitory,
    target: Dormitory,
    row_id: int,
    payload: TransferDepartureCorrection,
    actor_id: int,
) -> PersonnelOutflow:
    if source.id == target.id:
        raise inconsistent_transfer()
    for dormitory_id in sorted((source.id, target.id)):
        lock_dormitory(db, dormitory_id)
    if source.is_archived or target.is_archived:
        raise HTTPException(409, "Сначала восстановите общежитие из архива")
    require_section_writable(db, source.id, "residents")
    require_section_writable(db, source.id, "outflow")
    plan = prepare_inflow_action(db, target.id, row_id, "settle")
    if payload.preview_token != plan.preview.preview_token:
        raise HTTPException(409, "Данные перевода изменились. Проверьте их ещё раз")
    inflow = plan.source
    transfer = inflow.resident_values.get("transfer") or {}
    previous = plan.preview.transfer_departure_date
    resident_id = transfer.get("source_resident_id")
    outflow_id = transfer.get("source_outflow_id")
    if (
        previous is None
        or transfer.get("source_dormitory_id") != source.id
        or not isinstance(resident_id, int)
        or not isinstance(outflow_id, int)
    ):
        raise inconsistent_transfer()
    day = payload.departure_date
    validate_transfer_departure(db, source.id, resident_id, day)
    if day == previous:
        raise HTTPException(422, "Укажите другую дату выезда")
    outflow = db.scalar(
        select(PersonnelOutflow)
        .where(PersonnelOutflow.dormitory_id == source.id, PersonnelOutflow.id == outflow_id)
        .with_for_update()
    )
    if (
        outflow is None
        or not inflow.employee_id
        or outflow.employee_id != inflow.employee_id
        or outflow.departure_date != previous
    ):
        raise inconsistent_transfer()
    identity_lock(db)
    departure = linked_departure(db, source, outflow)
    events = outflow_events(db, outflow)
    if (
        departure is None
        or departure.source_id != resident_id
        or departure.happened_on != previous
        or departure.snapshot.get("departure_inclusive") is not True
        or departure.snapshot.get("transfer_inflow_id") != row_id
        or len(events) != 1
        or events[0].snapshot.get("transfer_inflow_id") != row_id
        or events[0].snapshot.get("source_resident_id") != resident_id
    ):
        raise inconsistent_transfer()

    custom = dict(outflow.custom_values or {})
    apply_outflow_fields(db, source.id, {}, custom, {"departure_date": day})
    reschedule_closure(db, source, departure, day)
    outflow.custom_values = custom
    outflow.departure_date = day
    inflow.resident_values = {
        **inflow.resident_values,
        "transfer": {**transfer, "departure_date": day.isoformat()},
    }
    # Даты событий используются в расчёте периодов и в карточке. Исходные
    # снимки оставляем в журнале, исправление фиксируем с автором отдельно.
    departure.happened_on = events[0].happened_on = day
    for row in (outflow, inflow):
        record_changed(
            db,
            row,
            actor_id,
            kind="source",
            title="Исправлена дата выезда при переводе",
            snapshot_extra={
                "previous_departure_date": previous.isoformat(),
                "transfer_departure_date": day.isoformat(),
            },
        )
    return outflow
