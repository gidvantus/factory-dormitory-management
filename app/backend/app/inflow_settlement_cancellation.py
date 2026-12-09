"""Отмена заселения и удаление строк, связанных с конкретным проживанием."""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import hostel_occupancy, read_cache
from app.hostel_resident_fields import set_occupancy_day
from app.hostel_stays import as_date, outflow_links
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelOccupancyChange
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import EmployeeEvent
from app.models.resident import Resident, ResidentHistory
from app.personnel import (
    CANCELLED_SETTLEMENT_EVENT,
    RESIDENT_OUTFLOW_TITLE,
    digest,
    event,
    group_ids,
    identity_lock,
    record_changed,
)
from app.preview_conflicts import CancellationConflictCode, PreviewConflict
from app.resident_history import cancel_history
from app.schemas.inflow import SettlementCancellationImpact, SettlementCancellationPreview
from app.schemas.payment import PaymentKind
from app.section_state import locked_dormitory, require_section_writable


@dataclass
class ClosedSettlement:
    arrival: EmployeeEvent
    departure: EmployeeEvent
    outflow_id: int
    outflow: PersonnelOutflow | None
    history: list[ResidentHistory]
    occupancy: list[HostelOccupancyChange]
    first_day: date


@dataclass
class CancellationPlan:
    inflow: PersonnelInflow
    resident: Resident | None
    closed: ClosedSettlement | None
    payments: list[PaymentEntry]
    first_occupancy_day: date
    preview: SettlementCancellationPreview


def closed_conflict(code: str) -> PreviewConflict:
    return PreviewConflict(
        code,
        "Проживание уже закрыто или удалено. Для отмены нужно отдельно проверить связанные записи.",
    )


def moscow_day(moment: datetime) -> date:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(ZoneInfo("Europe/Moscow")).date()


def closed_settlement(
    db: Session, dormitory: Dormitory, source: PersonnelInflow
) -> ClosedSettlement:
    resident_id = source.processed_row_id
    if resident_id is None or source.employee_id is None:
        raise closed_conflict(CancellationConflictCode.CLOSED_MISSING_LINK)
    employee_ids = group_ids(db, source.employee_id)
    if db.scalar(
        select(EmployeeEvent.id)
        .where(
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.source_id == resident_id,
            or_(
                EmployeeEvent.dormitory_id != dormitory.id,
                EmployeeEvent.dormitory_id.is_(None),
                EmployeeEvent.kind == "transfer",
            ),
        )
        .limit(1)
    ):
        raise closed_conflict(CancellationConflictCode.CLOSED_TRANSFER)

    events = read_cache.residence_events(db, dormitory.id)
    resident_events = [
        item
        for item in events
        if item.source_table == "residents" and item.source_id == resident_id
    ]
    if (
        not resident_events
        or (departure := resident_events[-1]).kind != "outflow"
        or departure.title != RESIDENT_OUTFLOW_TITLE
        or departure.employee_id not in employee_ids
    ):
        raise closed_conflict(CancellationConflictCode.CLOSED_NOT_OUTFLOW)
    outflow_ids = [
        outflow_id for outflow_id, origin in outflow_links(events).items() if origin == resident_id
    ]
    if len(outflow_ids) != 1:
        raise closed_conflict(CancellationConflictCode.CLOSED_OUTFLOW_AMBIGUOUS)
    outflow_id = outflow_ids[0]
    outflow = db.get(PersonnelOutflow, outflow_id, populate_existing=True)
    if outflow is not None and (
        outflow.dormitory_id != dormitory.id
        or outflow.employee_id not in employee_ids
        or outflow.evicted_at is not None
    ):
        raise closed_conflict(CancellationConflictCode.CLOSED_OUTFLOW_MISMATCH)

    arrival = next(
        (
            item
            for item in db.scalars(
                select(EmployeeEvent)
                .where(
                    EmployeeEvent.dormitory_id == dormitory.id,
                    EmployeeEvent.source_table == "inflow",
                    EmployeeEvent.source_id == source.id,
                    EmployeeEvent.kind == "source",
                    EmployeeEvent.id < departure.id,
                )
                .order_by(EmployeeEvent.id)
            )
            if item.employee_id in employee_ids
            and item.snapshot.get("processed_as") == "residents"
            and item.snapshot.get("processed_row_id") == resident_id
            and "settlement_date" in item.snapshot
        ),
        None,
    )
    if arrival is None:
        raise closed_conflict(CancellationConflictCode.CLOSED_SOURCE_EVENT_MISSING)

    first_day = min(
        as_date(arrival.snapshot["settlement_date"]) or arrival.happened_on, arrival.happened_on
    )
    last_day = min(departure.happened_on, moscow_day(departure.created_at))
    if db.scalar(
        select(ArrivalVisit.id)
        .join(ArrivalPlan)
        .where(
            ArrivalPlan.dormitory_id == dormitory.id,
            ArrivalVisit.resident_id.is_(None),
            ArrivalVisit.employee_id.in_(employee_ids),
            ArrivalVisit.status == "settled",
        )
        .limit(1)
    ):
        # После удаления проживающего FK плана обнуляется, точную связь не проверить.
        raise PreviewConflict(
            CancellationConflictCode.CLOSED_ARRIVAL_PLAN_LINK,
            "Возможна связь с планом заездов. Проверьте его перед отменой.",
        )

    history = list(
        db.scalars(
            select(ResidentHistory)
            .where(ResidentHistory.resident_id == resident_id)
            .order_by(ResidentHistory.id)
        )
    )
    occupancy = list(
        db.scalars(
            select(HostelOccupancyChange)
            .where(HostelOccupancyChange.resident_id == resident_id)
            .order_by(HostelOccupancyChange.id)
        )
    )
    occupancy_hostels = {item.hostel_id for item in occupancy}
    if any(item.dormitory_id != dormitory.id for item in history) or (
        occupancy_hostels
        and db.scalar(
            select(Hostel.id)
            .where(Hostel.id.in_(occupancy_hostels), Hostel.dormitory_id != dormitory.id)
            .limit(1)
        )
    ):
        raise closed_conflict(CancellationConflictCode.CLOSED_OTHER_DORMITORY)

    balance: Counter[tuple[int, str, str]] = Counter()
    for item in occupancy:
        balance[item.hostel_id, "men", ""] += item.men
        balance[item.hostel_id, "women", ""] += item.women
        balance[item.hostel_id, "total", ""] += item.total
        for field, changes in item.fields.items():
            for value, count in changes.items():
                balance[item.hostel_id, field, value] += count
    same_day = first_day == last_day and not history
    exact = any(
        item.source_table == "outflow"
        and item.source_id == outflow_id
        and item.kind == "outflow"
        and item.snapshot.get("source_resident_id") == resident_id
        for item in events
    )
    assigned_on = [
        first_day if item.kind == "arrival" else min(item.happened_on, last_day)
        for item in resident_events
        if item.snapshot.get("hostel_id") is not None
    ] + [item.starts_on for item in history if item.hostel_name is not None]
    if any(balance.values()) or (
        not same_day
        and (
            not exact
            or (
                assigned_on
                and (not occupancy or min(item.day for item in occupancy) > min(assigned_on))
            )
        )
    ):
        raise PreviewConflict(
            CancellationConflictCode.CLOSED_OCCUPANCY_UNLINKED,
            "История размещения за этот период не связана с конкретным заселением. "
            "Её нужно проверить отдельно.",
        )
    return ClosedSettlement(arrival, departure, outflow_id, outflow, history, occupancy, first_day)


def prepare_cancellation(db: Session, dormitory: Dormitory, row_id: int) -> CancellationPlan:
    def linked_rows() -> tuple[PersonnelInflow, Resident | None, list[PaymentEntry]]:
        source = db.get(PersonnelInflow, row_id, populate_existing=True)
        if source is None or source.dormitory_id != dormitory.id:
            raise HTTPException(404, "Строка притока не найдена")
        if source.processed_as != "residents" or source.processed_row_id is None:
            raise PreviewConflict(
                CancellationConflictCode.NOT_SETTLED,
                "По этой строке нет заселения для отмены",
            )
        resident = db.get(Resident, source.processed_row_id, populate_existing=True)
        if resident is None:
            return source, None, []
        payments = list(
            db.scalars(
                select(PaymentEntry)
                .where(PaymentEntry.source_resident_id == resident.id)
                .order_by(PaymentEntry.id)
                .execution_options(populate_existing=True)
            )
        )
        return source, resident, payments

    _, current, payments = linked_rows()
    identifiers = {dormitory.id, *(item.dormitory_id for item in payments)}
    if current is not None:
        identifiers.add(current.dormitory_id)
    allowed = {
        item.id: item
        for item in db.scalars(
            select(Dormitory).where(
                Dormitory.id.in_(identifiers),
                Dormitory.organization_id == dormitory.organization_id,
            )
        )
    }
    if allowed.keys() != identifiers:
        raise PreviewConflict(
            CancellationConflictCode.RECORDS_UNAVAILABLE,
            "Часть связанных записей недоступна в этой организации",
        )
    for identifier in sorted(identifiers):
        locked_dormitory(db, identifier)
    identity_lock(db)
    source, resident, payments = linked_rows()
    try:
        require_section_writable(db, dormitory.id, "inflow")
    except HTTPException as error:
        if error.status_code != 409:
            raise
        raise PreviewConflict(
            CancellationConflictCode.TABLE_NOT_WRITABLE, str(error.detail)
        ) from error
    impact: Counter[tuple[int, Literal["residents", "advance", "settlement", "outflow"]]] = (
        Counter()
    )
    closed = None
    if resident is None:
        try:
            require_section_writable(db, dormitory.id, "residents")
        except HTTPException as error:
            if error.status_code != 409:
                raise
            raise PreviewConflict(
                CancellationConflictCode.TABLE_NOT_WRITABLE, str(error.detail)
            ) from error
        closed = closed_settlement(db, dormitory, source)
        if closed.outflow is not None:
            impact[dormitory.id, "outflow"] = 1
        first_day = closed.first_day
    else:
        if resident.dormitory_id not in allowed or any(
            item.dormitory_id not in allowed for item in payments
        ):
            raise PreviewConflict(
                CancellationConflictCode.RECORDS_CHANGED,
                "Связанные записи изменились. Повторите проверку.",
            )
        if source.employee_id is None or resident.employee_id not in group_ids(
            db, source.employee_id
        ):
            raise PreviewConflict(
                CancellationConflictCode.EMPLOYEE_MISMATCH,
                "Связь с карточкой сотрудника изменилась. Проверьте заселение.",
            )
        if db.scalar(select(ArrivalVisit.id).where(ArrivalVisit.resident_id == resident.id)):
            raise PreviewConflict(
                CancellationConflictCode.ARRIVAL_PLAN_LINK,
                "Проживание связано с планом заездов. Проверьте его перед отменой.",
            )
        impact[resident.dormitory_id, "residents"] = 1
        today = hostel_occupancy.occupancy_today()
        first_day = db.scalar(
            select(func.min(HostelOccupancyChange.day)).where(
                HostelOccupancyChange.resident_id == resident.id
            )
        ) or min(source.settlement_date or today, today)
    for item in payments:
        assert item.kind in ("advance", "settlement")
        impact[item.dormitory_id, cast(PaymentKind, item.kind)] += 1
    for scope, table in impact:
        try:
            require_section_writable(db, scope, table)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            raise PreviewConflict(
                CancellationConflictCode.TABLE_NOT_WRITABLE, str(error.detail)
            ) from error

    def snapshot(
        row: PersonnelInflow
        | Resident
        | PaymentEntry
        | PersonnelOutflow
        | ResidentHistory
        | HostelOccupancyChange,
    ) -> dict[str, Any]:
        return {column.key: getattr(row, column.key) for column in row.__table__.columns}

    preview = SettlementCancellationPreview(
        preview_token=digest(
            {
                "inflow": snapshot(source),
                "resident": snapshot(resident) if resident is not None else None,
                "payments": [snapshot(item) for item in payments],
                "first_occupancy_day": first_day,
                "closed": None
                if closed is None
                else {
                    "arrival": closed.arrival.id,
                    "departure": closed.departure.id,
                    "outflow_id": closed.outflow_id,
                    "outflow": snapshot(closed.outflow) if closed.outflow is not None else None,
                    "history": [snapshot(item) for item in closed.history],
                    "occupancy": [snapshot(item) for item in closed.occupancy],
                },
            }
        ),
        deletes=[
            SettlementCancellationImpact(
                dormitory_name=allowed[scope].name, table=table, count=count
            )
            for (scope, table), count in sorted(impact.items())
        ],
    )
    return CancellationPlan(source, resident, closed, payments, first_day, preview)


def cancel_settlement(
    db: Session, plan: CancellationPlan, preview_token: str, actor_id: int
) -> None:
    if plan.preview.preview_token != preview_token:
        raise HTTPException(409, "Связанные записи изменились. Повторите проверку.")
    if plan.resident is not None:
        record_changed(
            db,
            plan.resident,
            actor_id,
            kind=CANCELLED_SETTLEMENT_EVENT,
            title="Ошибочное заселение отменено",
            happened_on=plan.first_occupancy_day,
        )
        for payment in plan.payments:
            db.delete(payment)
        db.flush()
        set_occupancy_day(plan.resident, plan.first_occupancy_day)
        cancel_history(plan.resident)
        db.delete(plan.resident)
    else:
        closed = plan.closed
        assert closed is not None
        departure = closed.departure
        if closed.outflow is not None:
            record_changed(
                db,
                closed.outflow,
                actor_id,
                kind="deleted",
                title="Удалена запись оттока · отмена заселения",
            )
            db.delete(closed.outflow)
        event(
            db,
            departure.employee_id,
            CANCELLED_SETTLEMENT_EVENT,
            "Ошибочное заселение отменено",
            actor_id,
            dormitory_id=departure.dormitory_id,
            source_table="residents",
            source_id=departure.source_id,
            snapshot=departure.snapshot,
            happened_on=plan.first_occupancy_day,
        )
        for row in [*closed.history, *closed.occupancy]:
            db.delete(row)
    plan.inflow.processed_as = None
    plan.inflow.processed_row_id = None
    plan.inflow.processed_at = None
    plan.inflow.resident_values = {
        **(plan.inflow.resident_values or {}),
        "settlement_cancelled": True,
    }
    record_changed(
        db, plan.inflow, actor_id, kind="source", title="Заселение отменено · возврат в приток"
    )
