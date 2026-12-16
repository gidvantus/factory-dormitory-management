"""Восстановление проживания после ошибочного перевода в отток или выселения."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import DateTime, insert, or_, select
from sqlalchemy.orm import Session

from app.dormitory_operation_conflict import OperationConflict
from app.hostel_occupancy import occupancy_today
from app.hostel_resident_fields import BUILTIN_FIELDS, field_changes, resident_fields
from app.hostel_stays import CANCELLED_DEPARTURE_EVENT, as_date
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelOccupancyChange
from app.models.outflow import PersonnelOutflow
from app.models.personnel import EmployeeEvent
from app.models.resident import Resident, ResidentHistory
from app.personnel import (
    RESIDENT_OUTFLOW_TITLE,
    digest,
    event,
    group_ids,
    identity_lock,
    row_values,
    source_spec,
    stringify_temporal,
)
from app.section_state import require_section_writable

RESIDENT_EVICTION_TITLE = "Проживание завершено · выселение"
OUTFLOW_EVICTION_TITLE = "Сотрудник выселен"


@dataclass(frozen=True)
class DepartureCancellationPlan:
    outflow: PersonnelOutflow
    resident_id: int
    departure_day: date
    resident_values: dict[str, Any]
    terminal_history: ResidentHistory | None
    terminal_occupancy: HostelOccupancyChange | None
    payments_need_review: bool
    fingerprint: str


def conflict(detail: str) -> HTTPException:
    return HTTPException(409, detail)


def ambiguous() -> OperationConflict:
    return OperationConflict(
        "outflow_residence_link_ambiguous",
        "Не удалось однозначно определить проживание, связанное с этой записью оттока",
    )


def resident_restore_snapshot(resident: Resident) -> dict[str, Any]:
    spec = source_spec(Resident)
    values = {key: getattr(resident, key) for key in spec.keys}
    stringify_temporal(values, spec)
    return values


def outflow_events(db: Session, outflow: PersonnelOutflow) -> list[EmployeeEvent]:
    return list(
        db.scalars(
            select(EmployeeEvent)
            .where(
                EmployeeEvent.dormitory_id == outflow.dormitory_id,
                EmployeeEvent.source_table == "outflow",
                EmployeeEvent.source_id == outflow.id,
                EmployeeEvent.kind == "outflow",
            )
            .order_by(EmployeeEvent.id)
        )
    )


def legacy_previous(
    db: Session, outflow_event: EmployeeEvent, employee_ids: list[str], title: str, offset: int = 1
) -> EmployeeEvent | None:
    previous = db.get(EmployeeEvent, outflow_event.id - offset)
    if (
        previous is not None
        and previous.source_table == "residents"
        and previous.source_id is not None
        and previous.kind == "outflow"
        and previous.title == title
        and previous.dormitory_id == outflow_event.dormitory_id
        and previous.employee_id in employee_ids
        and previous.actor_id == outflow_event.actor_id
        and previous.created_at == outflow_event.created_at
    ):
        return previous
    return None


def linked_departure(
    db: Session, dormitory: Dormitory, outflow: PersonnelOutflow
) -> EmployeeEvent | None:
    """Найти единственное закрытие по происхождению строки, включая старые операции."""
    if outflow.dormitory_id != dormitory.id:
        raise HTTPException(404, "Строка оттока не найдена")
    sources = outflow_events(db, outflow)
    if not sources or outflow.employee_id is None:
        if outflow.evicted_at is not None:
            raise ambiguous()
        return None
    employee_ids = group_ids(db, outflow.employee_id)
    departures: dict[int, EmployeeEvent] = {}
    zero_eviction = False
    for source in sources:
        if source.employee_id not in employee_ids:
            raise ambiguous()
        if source.title == OUTFLOW_EVICTION_TITLE:
            title = RESIDENT_EVICTION_TITLE
            exact = source.snapshot.get("evicted_resident_ids")
            if exact is None:
                previous = legacy_previous(db, source, employee_ids, title)
                if previous is not None:
                    if legacy_previous(db, source, employee_ids, title, offset=2) is not None:
                        raise ambiguous()
                    departures[previous.id] = previous
                continue
            if not isinstance(exact, list) or len(exact) > 1:
                raise ambiguous()
            if not exact:
                zero_eviction = True
                continue
            resident_id = exact[0]
        else:
            title = RESIDENT_OUTFLOW_TITLE
            resident_id = source.snapshot.get("source_resident_id")
            if resident_id is None:
                previous = legacy_previous(db, source, employee_ids, title)
                if previous is not None:
                    departures[previous.id] = previous
                continue
        if not isinstance(resident_id, int):
            raise ambiguous()
        departure = db.scalar(
            select(EmployeeEvent)
            .where(
                EmployeeEvent.id < source.id,
                EmployeeEvent.dormitory_id == dormitory.id,
                EmployeeEvent.employee_id.in_(employee_ids),
                EmployeeEvent.source_table == "residents",
                EmployeeEvent.source_id == resident_id,
                EmployeeEvent.kind == "outflow",
                EmployeeEvent.title == title,
            )
            .order_by(EmployeeEvent.id.desc())
            .limit(1)
        )
        if departure is None:
            raise ambiguous()
        departures[departure.id] = departure
    if len(departures) > 1 or (not departures and outflow.evicted_at and not zero_eviction):
        raise ambiguous()
    return next(iter(departures.values()), None)


def snapshot_dates(snapshot: dict[str, Any]) -> dict[str, Any]:
    values = {}
    for column in Resident.__table__.columns:
        key = column.key
        if key not in snapshot:
            continue
        value = snapshot[key]
        if value is not None and key in source_spec(Resident).temporal:
            if not isinstance(value, str):
                raise ambiguous()
            try:
                value = (
                    datetime.fromisoformat(value)
                    if isinstance(column.type, DateTime)
                    else date.fromisoformat(value)
                )
            except ValueError as exc:
                raise ambiguous() from exc
        values[key] = value
    return values


def departure_days(
    db: Session, outflow: PersonnelOutflow, departure: EmployeeEvent
) -> tuple[date, date]:
    recorded_at = departure.created_at
    if recorded_at.tzinfo is None:
        recorded_at = recorded_at.replace(tzinfo=UTC)
    recorded = recorded_at.astimezone(ZoneInfo("Europe/Moscow")).date()
    if departure.title != RESIDENT_EVICTION_TITLE:
        effective = min(departure.happened_on, recorded)
        return effective, effective
    eviction = next(
        (item for item in outflow_events(db, outflow) if item.title == OUTFLOW_EVICTION_TITLE), None
    )
    if eviction is None:
        raise ambiguous()
    effective = min(as_date(eviction.snapshot.get("departure_date")) or recorded, recorded)
    occupancy = effective if eviction.snapshot.get("occupancy_backdated") is True else recorded
    return effective, occupancy


def ensure_no_later_residence(
    db: Session, dormitory: Dormitory, departure: EmployeeEvent, resident_id: int
) -> None:
    employee_ids = group_ids(db, departure.employee_id)
    if db.get(Resident, resident_id, populate_existing=True) is not None or db.scalar(
        select(Resident.id)
        .join(Dormitory)
        .where(
            Dormitory.organization_id == dormitory.organization_id,
            Resident.employee_id.in_(employee_ids),
        )
        .limit(1)
    ):
        raise conflict(
            "У сотрудника уже есть действующее проживание. Проверьте его перед отменой выезда"
        )
    if db.scalar(
        select(EmployeeEvent.id)
        .join(Dormitory, Dormitory.id == EmployeeEvent.dormitory_id)
        .where(
            Dormitory.organization_id == dormitory.organization_id,
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.id > departure.id,
            or_(
                EmployeeEvent.source_id == resident_id,
                EmployeeEvent.employee_id.in_(employee_ids)
                & EmployeeEvent.kind.in_(("arrival", "transfer", "outflow")),
            ),
        )
        .limit(1)
    ):
        raise conflict(
            "После этого выезда есть другой заезд или перевод. Проверьте историю проживания"
        )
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
        raise conflict("Возможна связь с планом заездов. Проверьте его перед отменой выезда")


def history_closure(
    db: Session,
    dormitory: Dormitory,
    resident_id: int,
    started: date,
    ends: date,
) -> ResidentHistory | None:
    visible_start = max(started, dormitory.resident_history_since)
    if started > ends:
        raise conflict("После даты выезда менялось размещение. Проверьте историю проживания")
    periods = list(
        db.scalars(
            select(ResidentHistory).where(
                ResidentHistory.resident_id == resident_id,
                ResidentHistory.dormitory_id == dormitory.id,
                ResidentHistory.ends_on > visible_start,
            )
        )
    )
    if visible_start >= ends and not periods:
        return None
    if len(periods) != 1 or periods[0].starts_on != visible_start or periods[0].ends_on != ends:
        raise conflict("Не удалось однозначно восстановить период проживания")
    return periods[0]


def occupancy_closure(
    db: Session,
    dormitory: Dormitory,
    departure: EmployeeEvent,
    values: dict[str, Any],
    ends: date,
) -> HostelOccupancyChange | None:
    hostel_id = values["hostel_id"]
    if hostel_id is None:
        return None
    month = occupancy_today().replace(day=1)
    hostel = db.get(Hostel, hostel_id, populate_existing=True)
    if (
        hostel is None
        or hostel.dormitory_id != dormitory.id
        or hostel.active_from_month > month
        or (hostel.active_until_month is not None and hostel.active_until_month <= month)
    ):
        raise conflict("Место проживания больше недоступно. Проверьте хостел перед отменой выезда")
    if db.scalar(
        select(EmployeeEvent.id)
        .where(
            EmployeeEvent.dormitory_id == dormitory.id,
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.source_id == departure.source_id,
            EmployeeEvent.id < departure.id,
            EmployeeEvent.happened_on > ends,
            EmployeeEvent.kind.in_(("source", "transfer")),
        )
        .limit(1)
    ):
        raise conflict("После даты выезда менялись данные строки. Проверьте историю размещения")
    last = db.scalar(
        select(HostelOccupancyChange)
        .where(HostelOccupancyChange.resident_id == departure.source_id)
        .order_by(HostelOccupancyChange.id.desc())
        .limit(1)
    )
    fields = resident_fields((values.get(key) for key in BUILTIN_FIELDS), values["custom_values"])
    if (
        last is None
        or last.hostel_id != hostel_id
        or last.day != ends
        or last.total != -1
        or last.men != -int(fields.get("gender") == "М")
        or last.women != -int(fields.get("gender") == "Ж")
        or last.fields != field_changes(fields, {})
    ):
        raise conflict("Не удалось однозначно восстановить данные размещения")
    return last


def prepare_departure_cancellation(
    db: Session, dormitory: Dormitory, outflow: PersonnelOutflow
) -> DepartureCancellationPlan | None:
    identity_lock(db)
    departure = linked_departure(db, dormitory, outflow)
    if departure is None:
        return None
    if departure.snapshot.get("transfer_inflow_id") is not None:
        raise conflict("Выезд оформлен переводом. Проверьте записи в обоих общежитиях")
    require_section_writable(db, dormitory.id, "residents")
    resident_id = departure.source_id
    if resident_id is None:
        raise ambiguous()
    ensure_no_later_residence(db, dormitory, departure, resident_id)
    snapshot = departure.snapshot.get("resident_record", departure.snapshot)
    if (
        not isinstance(snapshot, dict)
        or not {
            "id",
            "dormitory_id",
            "hostel_id",
            "custom_values",
            "history_started_on",
            "created_at",
        }
        <= snapshot.keys()
    ):
        raise ambiguous()
    values = snapshot_dates(snapshot)
    if values["id"] != resident_id or values["dormitory_id"] != dormitory.id:
        raise ambiguous()
    values["employee_id"] = departure.employee_id
    history_day, occupancy_day = departure_days(db, outflow, departure)
    started = values["history_started_on"] or dormitory.resident_history_since
    history = history_closure(db, dormitory, resident_id, started, history_day)
    occupancy = occupancy_closure(db, dormitory, departure, values, occupancy_day)
    # При обычном переносе и выселении выплаты могли удалиться. Журнал карточки
    # не хранит снимки сумм и не позволяет однозначно восстановить эти строки.
    payment_count = departure.snapshot.get("deleted_payment_count")
    payments_need_review = payment_count != 0
    day = min(history_day, occupancy_day, outflow.departure_date or history_day)
    fingerprint = digest(
        {
            "outflow": {col.key: getattr(outflow, col.key) for col in outflow.__table__.columns},
            "departure": departure.id,
            "resident": values,
            "history": (history.id, history.starts_on, history.ends_on) if history else None,
            "occupancy": (occupancy.id, occupancy.day, occupancy.fields) if occupancy else None,
            "day": day,
            "payments_need_review": payments_need_review,
        }
    )
    return DepartureCancellationPlan(
        outflow, resident_id, day, values, history, occupancy, payments_need_review, fingerprint
    )


def apply_departure_cancellation(
    db: Session, plan: DepartureCancellationPlan, actor_id: int | None
) -> None:
    outflow = plan.outflow
    employee_id = plan.resident_values["employee_id"]
    # Восстанавливаем тот же ID и прежнее начало периода. ORM-событие о новом
    # заселении добавило бы второй приход в уже существующую историю размещения.
    db.execute(insert(Resident).values(**plan.resident_values))
    if plan.terminal_history is not None:
        db.delete(plan.terminal_history)
    if plan.terminal_occupancy is not None:
        db.delete(plan.terminal_occupancy)
    resident = db.get(Resident, plan.resident_id)
    assert resident is not None
    event(
        db,
        employee_id,
        "source",
        "Проживание восстановлено · отмена выезда",
        actor_id,
        dormitory_id=outflow.dormitory_id,
        source_table="residents",
        source_id=resident.id,
        snapshot=row_values(db, resident),
        happened_on=plan.departure_day,
    )
    event(
        db,
        employee_id,
        CANCELLED_DEPARTURE_EVENT,
        "Ошибочный выезд отменён",
        actor_id,
        dormitory_id=outflow.dormitory_id,
        source_table="outflow",
        source_id=outflow.id,
        snapshot=row_values(db, outflow),
        happened_on=plan.departure_day,
    )
    db.delete(outflow)
