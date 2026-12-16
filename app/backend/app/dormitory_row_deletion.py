"""Предпросмотр и удаление строки с изменением связанных рабочих записей."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session, lazyload

from app import read_cache
from app.arrival_workflow import history as visit_history
from app.custom_tab_options import options_for
from app.dormitory_operation_conflict import OperationConflict
from app.hostel_occupancy import occupancy_today
from app.hostel_stays import ResidenceEvent, outflow_links
from app.inflow_settlement_cancellation import closed_settlement, moscow_day
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.custom_tab import CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelOccupancyChange
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import EmployeeEvent
from app.models.report import ReportRow
from app.models.resident import Resident, ResidentHistory
from app.outflow_departure_cancellation import (
    DepartureCancellationPlan,
    apply_departure_cancellation,
    linked_departure,
    prepare_departure_cancellation,
)
from app.outflow_departure_cancellation import (
    ambiguous as ambiguous_departure,
)
from app.personnel import (
    CANCELLED_SETTLEMENT_EVENT,
    digest,
    event,
    group_ids,
    identity_lock,
    record_changed,
    source_key,
)
from app.personnel_builder_dependencies import builder_dependencies
from app.resident_history import cancel_history
from app.table_data import (
    Record,
    ensure_columns,
    get_custom_tab,
    get_record,
    lock_dormitory,
    require_writable_table,
)

DeletionMode = Literal["delete", "cancel_departure", "delete_stay", "delete_inflow_only"]
INCOMPLETE_STAY_REASONS = frozenset(
    {
        "closed_settlement_link_missing",
        "closed_departure_mismatch",
        "closed_outflow_link_ambiguous",
        "closed_outflow_mismatch",
        "settlement_snapshot_missing",
        "closed_occupancy_evidence_missing",
        "outflow_residence_link_ambiguous",
        "occupancy_link_ambiguous",
        "possible_arrival_plan_link",
    }
)


class DeletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: DeletionMode
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")


class DeletionEffect(BaseModel):
    table: str
    dormitory_name: str
    count: int
    operation: Literal["delete", "restore", "update"]
    from_date: date | None = None
    to_date: date | None = None


class DeletionOption(BaseModel):
    mode: DeletionMode
    preview_token: str | None = None
    effects: list[DeletionEffect] = Field(default_factory=list)
    blocked_reason: str | None = None
    warnings: list[str] = Field(default_factory=list)


class DeletionPreview(BaseModel):
    options: list[DeletionOption]
    row_label: str | None


@dataclass
class StayDeletion:
    resident_id: int
    first_day: date
    closed_event: EmployeeEvent | ResidenceEvent | None
    history: list[ResidentHistory]
    occupancy: list[HostelOccupancyChange]
    visit: tuple[ArrivalVisit, ArrivalPlan] | None


@dataclass
class DeletionPlan:
    option: DeletionOption
    rows: list[Record] = field(default_factory=list)
    reset_inflow: list[PersonnelInflow] = field(default_factory=list)
    stay: StayDeletion | None = None
    departure: DepartureCancellationPlan | None = None


def snapshot(row: Any) -> dict[str, Any]:
    return {col.key: getattr(row, col.key) for col in row.__table__.columns}


def key_of(row: Record) -> str:
    return row.kind if isinstance(row, PaymentEntry) else source_key(row)


def inflow_sources(
    db: Session, dormitory: Dormitory, kind: Literal["residents", "outflow"], row_id: int
) -> list[PersonnelInflow]:
    return list(
        db.scalars(
            select(PersonnelInflow)
            .where(
                PersonnelInflow.dormitory_id == dormitory.id,
                PersonnelInflow.processed_as == kind,
                PersonnelInflow.processed_row_id == row_id,
            )
            .order_by(PersonnelInflow.id)
            .with_for_update()
        )
    )


def require_deletion_action(db: Session, dormitory: Dormitory, table: str) -> str:
    require_writable_table(db, dormitory.id, table, data=True)
    if table.startswith("custom_"):
        tab = get_custom_tab(
            db, dormitory.id, int(table.removeprefix("custom_")), require_table=True
        )
        if options_for(tab).row_actions:
            return tab.name
    elif any(
        not column.archived and column.builtin_key == "action_delete"
        for column in ensure_columns(db, dormitory.id, table)
    ):
        return table
    raise OperationConflict(
        "deletion_action_disabled", "Включите «Удалить строку» в настройках таблицы"
    )


def effect(
    dormitory: Dormitory,
    table: str,
    count: int,
    operation: Literal["delete", "restore", "update"],
    start: date | None = None,
    end: date | None = None,
) -> DeletionEffect:
    return DeletionEffect(
        table=table,
        dormitory_name=dormitory.name,
        count=count,
        operation=operation,
        from_date=start,
        to_date=end,
    )


def finish_plan(db: Session, dormitory: Dormitory, table_label: str, plan: DeletionPlan) -> None:
    option = plan.option
    tables = Counter(key_of(row) for row in plan.rows)
    for table, count in tables.items():
        require_writable_table(db, dormitory.id, table, data=True)
        option.effects.append(
            effect(
                dormitory, table_label if table.startswith("custom_") else table, count, "delete"
            )
        )
    if plan.reset_inflow:
        require_writable_table(db, dormitory.id, "inflow", data=True)
        option.effects.append(effect(dormitory, "inflow", len(plan.reset_inflow), "update"))
        tables["inflow"] += 1
    if plan.departure is not None:
        tables["residents"] += 1
    if plan.stay or plan.departure:
        tables["places"] += 1
    report_rows = [
        row
        for row in db.scalars(
            select(ReportRow).where(ReportRow.dormitory_id == dormitory.id).order_by(ReportRow.id)
        )
        if (row.link or {}).get("table_key") in tables
    ]
    if report_rows:
        option.effects.append(effect(dormitory, "report", len(report_rows), "update"))
    option.preview_token = digest(
        {
            "mode": option.mode,
            "dormitory": dormitory.id,
            "rows": [snapshot(row) for row in plan.rows],
            "inflow": [snapshot(row) for row in plan.reset_inflow],
            "effects": [item.model_dump() for item in option.effects],
            "warnings": option.warnings,
            "reports": [(row.id, row.link) for row in report_rows],
            "stay": None
            if plan.stay is None
            else {
                "id": plan.stay.resident_id,
                "departure": plan.stay.closed_event.id if plan.stay.closed_event else None,
                "history": [snapshot(row) for row in plan.stay.history],
                "occupancy": [snapshot(row) for row in plan.stay.occupancy],
                "visit": None
                if plan.stay.visit is None
                else (snapshot(plan.stay.visit[0]), plan.stay.visit[1].revision),
            },
            "undo": plan.departure.fingerprint if plan.departure else None,
        }
    )


def closed_occupancy_is_linked(rows: list[HostelOccupancyChange]) -> bool:
    balances: Counter[tuple[int, str, str]] = Counter()
    for row in rows:
        balances[row.hostel_id, "men", ""] += row.men
        balances[row.hostel_id, "women", ""] += row.women
        balances[row.hostel_id, "total", ""] += row.total
        for key, values in row.fields.items():
            for value, count in values.items():
                balances[row.hostel_id, key, value] += count
    return not any(balances.values())


def stay_deletion(
    db: Session,
    dormitory: Dormitory,
    mode: DeletionMode,
    resident: Resident | None,
    closed_event: EmployeeEvent | ResidenceEvent | None,
    outflow: PersonnelOutflow | None = None,
) -> DeletionPlan:
    resident_id = closed_event.source_id if closed_event is not None else None
    if resident is not None:
        resident_id = resident.id
    if resident_id is None:
        raise OperationConflict(
            "residence_link_ambiguous", "Не удалось однозначно определить проживание"
        )
    if db.scalar(
        select(EmployeeEvent.id)
        .where(
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.source_id == resident_id,
            or_(
                EmployeeEvent.dormitory_id != dormitory.id,
                EmployeeEvent.dormitory_id.is_(None),
                EmployeeEvent.kind == "transfer",
                EmployeeEvent.snapshot["transfer_inflow_id"].as_integer().is_not(None),
            ),
        )
        .limit(1)
    ):
        raise OperationConflict(
            "residence_transferred",
            "Проживание связано с переводом. Проверьте записи в обоих общежитиях.",
        )
    require_writable_table(db, dormitory.id, "residents", data=True)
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
    if any(row.dormitory_id != dormitory.id for row in history) or db.scalar(
        select(Hostel.id)
        .where(
            Hostel.id.in_({row.hostel_id for row in occupancy}), Hostel.dormitory_id != dormitory.id
        )
        .limit(1)
    ):
        raise OperationConflict(
            "history_other_dormitory", "История проживания связана с другим общежитием"
        )
    if resident is None:
        # У старых изменений численности может отсутствовать ID проживания.
        missing_start = False
        if closed_event is not None and closed_event.kind == "deleted":
            assigned_from = min(
                (item.starts_on for item in history if item.hostel_name is not None),
                default=None,
            )
            if assigned_from is None and closed_event.snapshot.get("hostel_id") is not None:
                assigned_from = closed_event.happened_on
            missing_start = assigned_from is not None and not any(
                change.total > 0 and change.day <= assigned_from for change in occupancy
            )
        if missing_start or not closed_occupancy_is_linked(occupancy):
            raise OperationConflict(
                "occupancy_link_ambiguous",
                "Не удалось однозначно связать историю размещения с проживанием",
            )

    payments = list(
        db.scalars(
            select(PaymentEntry)
            .where(PaymentEntry.source_resident_id == resident_id)
            .order_by(PaymentEntry.id)
            .with_for_update()
        )
    )
    if any(row.dormitory_id != dormitory.id for row in payments):
        raise OperationConflict(
            "payments_other_dormitory", "С проживанием связаны выплаты в другом общежитии"
        )
    arrival = db.execute(
        select(ArrivalVisit, ArrivalPlan)
        .options(lazyload(ArrivalVisit.resident))
        .join(ArrivalPlan)
        .where(ArrivalVisit.resident_id == resident_id)
        .with_for_update(of=(ArrivalVisit, ArrivalPlan))
    ).one_or_none()
    visit = None
    if arrival is not None:
        arrival_visit, arrival_plan = arrival
        if arrival_plan.dormitory_id != dormitory.id:
            raise OperationConflict(
                "arrival_plan_other_dormitory",
                "Проживание связано с планом заездов другого общежития",
            )
        visit = (arrival_visit, arrival_plan)
    if closed_event is not None and db.scalar(
        select(ArrivalVisit.id)
        .join(ArrivalPlan)
        .where(
            ArrivalPlan.dormitory_id == dormitory.id,
            ArrivalVisit.resident_id.is_(None),
            ArrivalVisit.employee_id.in_(group_ids(db, closed_event.employee_id)),
            ArrivalVisit.status == "settled",
        )
        .limit(1)
    ):
        raise OperationConflict(
            "possible_arrival_plan_link",
            "Возможна связь с планом заездов. Проверьте его перед удалением.",
        )

    sources = inflow_sources(db, dormitory, "residents", resident_id)
    if sources:
        employee_id = closed_event.employee_id if closed_event is not None else None
        if resident is not None:
            employee_id = resident.employee_id
        allowed = group_ids(db, employee_id) if employee_id else []
        if any(source.employee_id not in allowed for source in sources):
            raise OperationConflict(
                "inflow_source_link_changed", "Связь с исходной строкой притока изменилась"
            )
    last_day = occupancy_today()
    if closed_event is not None:
        departure_day = outflow.departure_date if outflow else None
        last_day = min(departure_day or closed_event.happened_on, last_day)
    first_event = db.scalar(
        select(EmployeeEvent.happened_on)
        .where(
            EmployeeEvent.dormitory_id == dormitory.id,
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.source_id == resident_id,
            EmployeeEvent.kind == "arrival",
        )
        .order_by(EmployeeEvent.id)
        .limit(1)
    )
    first_day = min(
        [last_day]
        + [row.settlement_date for row in sources if row.settlement_date is not None]
        + [row.starts_on for row in history]
        + [row.day for row in occupancy]
        + ([first_event] if first_event is not None else [])
        + ([moscow_day(resident.created_at)] if resident is not None else []),
    )
    option = DeletionOption(mode=mode)
    option.effects.extend(
        [
            effect(dormitory, "resident_history", 1, "delete", first_day, last_day),
            effect(dormitory, "places", 1, "update", first_day, last_day),
        ]
    )
    if visit:
        option.effects.append(effect(dormitory, "arrival_plan", 1, "update"))
    rows: list[Record] = [*sources, *payments]
    if outflow is not None:
        rows.append(outflow)
        rows.extend(inflow_sources(db, dormitory, "outflow", outflow.id))
    if resident is not None:
        rows.append(resident)
    return DeletionPlan(
        option,
        rows,
        stay=StayDeletion(resident_id, first_day, closed_event, history, occupancy, visit),
    )


def outflow_plans(
    db: Session, dormitory: Dormitory, row: PersonnelOutflow, *, from_inflow: bool = False
) -> list[DeletionPlan]:
    try:
        departure = linked_departure(db, dormitory, row)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        return [DeletionPlan(DeletionOption(mode="delete", blocked_reason=error.detail))]
    if departure is None:
        sources = inflow_sources(db, dormitory, "outflow", row.id)
        return [
            DeletionPlan(
                DeletionOption(mode="delete"),
                [row, *sources] if from_inflow else [row],
                [] if from_inflow else sources,
            )
        ]

    plans: list[DeletionPlan] = []
    if not from_inflow:
        try:
            undo = prepare_departure_cancellation(db, dormitory, row)
            assert undo is not None
            option = DeletionOption(
                mode="cancel_departure",
                effects=[
                    effect(dormitory, "residents", 1, "restore"),
                    effect(dormitory, "resident_history", 1, "update", undo.departure_day),
                    effect(dormitory, "places", 1, "update", undo.departure_day),
                ],
                warnings=[
                    "Ранее удалённые при выезде записи выплат потребуется проверить отдельно."
                ]
                if undo.payments_need_review
                else [],
            )
            plans.append(
                DeletionPlan(
                    option, [row], inflow_sources(db, dormitory, "outflow", row.id), departure=undo
                )
            )
        except HTTPException as error:
            if error.status_code != 409:
                raise
            plans.append(
                DeletionPlan(DeletionOption(mode="cancel_departure", blocked_reason=error.detail))
            )
    mode: DeletionMode = "delete" if from_inflow else "delete_stay"
    try:
        plans.append(stay_deletion(db, dormitory, mode, None, departure, row))
    except HTTPException as error:
        if error.status_code != 409:
            raise
        plans.append(DeletionPlan(DeletionOption(mode=mode, blocked_reason=error.detail)))
    return plans


def inflow_only_plans(row: PersonnelInflow, reason: str) -> list[DeletionPlan]:
    return [
        DeletionPlan(DeletionOption(mode="delete", blocked_reason=reason)),
        DeletionPlan(
            DeletionOption(
                mode="delete_inflow_only",
                warnings=[
                    "Удалится только строка «Притока». История проживания и связанные записи "
                    "сохранятся. Показатели, которые используют данные «Притока», пересчитаются."
                ],
            ),
            [row],
        ),
    ]


def plan_for_closed_inflow(
    db: Session, dormitory: Dormitory, row: PersonnelInflow, resident_id: int
) -> DeletionPlan:
    events = read_cache.residence_events(db, dormitory.id)
    outflow_ids = [
        outflow_id for outflow_id, origin in outflow_links(events).items() if origin == resident_id
    ]
    if len(outflow_ids) == 1:
        outflow = db.get(PersonnelOutflow, outflow_ids[0], with_for_update=True)
        if outflow is not None and (departure := linked_departure(db, dormitory, outflow)):
            if departure.source_id != resident_id:
                raise ambiguous_departure()
            return stay_deletion(db, dormitory, "delete", None, departure, outflow)
    if not outflow_ids and row.employee_id:
        # Старое удаление из «Проживающих» сохраняло закрытие без записи в «Оттоке».
        closed_event = next(
            (
                item
                for item in reversed(events)
                if item.source_table == "residents" and item.source_id == resident_id
            ),
            None,
        )
        if (
            closed_event is not None
            and closed_event.kind == "deleted"
            and closed_event.employee_id in group_ids(db, row.employee_id)
        ):
            return stay_deletion(db, dormitory, "delete", None, closed_event)

    # Для уже удалённого оттока остаётся проверяемая цепочка событий отмены заселения.
    closed = closed_settlement(db, dormitory, row)
    return stay_deletion(db, dormitory, "delete", None, closed.departure, closed.outflow)


def plan_for_processed_inflow(
    db: Session, dormitory: Dormitory, row: PersonnelInflow
) -> list[DeletionPlan]:
    row_id = row.processed_row_id
    if row_id is None:
        return inflow_only_plans(row, "Строка притока не связана с конкретной записью")
    if row.processed_as == "outflow":
        target = db.get(PersonnelOutflow, row_id, with_for_update=True)
        if target is None:
            return [DeletionPlan(DeletionOption(mode="delete"), [row])]
        if target.dormitory_id != dormitory.id:
            raise OperationConflict(
                "outflow_other_dormitory", "Связанный отток находится в другом общежитии"
            )
        return outflow_plans(db, dormitory, target, from_inflow=True)
    resident = db.get(Resident, row_id, with_for_update=True)
    if resident is not None:
        if resident.dormitory_id != dormitory.id:
            raise OperationConflict(
                "residence_transferred", "Проживание связано с переводом в другое общежитие"
            )
        return [stay_deletion(db, dormitory, "delete", resident, None)]

    try:
        return [plan_for_closed_inflow(db, dormitory, row, row_id)]
    except OperationConflict as error:
        if error.reason not in INCOMPLETE_STAY_REASONS:
            raise
        return inflow_only_plans(row, str(error.detail))


def prepare_deletion(
    db: Session, dormitory: Dormitory, table: str, row_id: int
) -> tuple[Record, list[DeletionPlan]]:
    lock_dormitory(db, dormitory.id)
    label = require_deletion_action(db, dormitory, table)
    row = get_record(db, dormitory.id, table, row_id)
    identity_lock(db)
    if isinstance(row, PersonnelOutflow):
        plans = outflow_plans(db, dormitory, row)
    elif isinstance(row, PersonnelInflow) and row.processed_as:
        plans = plan_for_processed_inflow(db, dormitory, row)
    elif isinstance(row, Resident):
        plans = [stay_deletion(db, dormitory, "delete", row, None)]
    else:
        plan = DeletionPlan(DeletionOption(mode="delete"), [row])
        if isinstance(row, CustomTabEntry) and (
            used := builder_dependencies(
                db, dormitory.id, {f"dorm:{dormitory.id}:{table}"}, row_id=str(row.id)
            )
        ):
            plan.option.effects.append(effect(dormitory, "cell_links", len(used), "update"))
            plan.option.warnings.extend(used)
        plans = [plan]
    for plan in plans:
        if plan.option.blocked_reason is None:
            try:
                finish_plan(db, dormitory, label, plan)
            except HTTPException as error:
                if error.status_code != 409:
                    raise
                plan.option.blocked_reason = error.detail
    return row, plans


def execute_deletion(db: Session, plan: DeletionPlan, actor_id: int) -> None:
    for source in plan.reset_inflow:
        source.processed_as = None
        source.processed_row_id = None
        source.processed_at = None
        record_changed(db, source, actor_id, kind="source", title="Строка возвращена в приток")
    if plan.departure is not None:
        apply_departure_cancellation(db, plan.departure, actor_id)
        return

    stay = plan.stay
    if stay:
        if stay.visit:
            visit, arrival_plan = stay.visit
            visit.resident_id = None
            visit.settlement = None
            visit.status = "arrived" if visit.arrived_on else "expected"
            visit_history(visit, "settlement_cancelled", actor_id)
            arrival_plan.revision += 1
        if stay.closed_event is not None:
            event(
                db,
                stay.closed_event.employee_id,
                CANCELLED_SETTLEMENT_EVENT,
                "Ошибочное проживание удалено",
                actor_id,
                dormitory_id=stay.closed_event.dormitory_id,
                source_table="residents",
                source_id=stay.resident_id,
                snapshot=stay.closed_event.snapshot,
                happened_on=stay.first_day,
            )
    for row in plan.rows:
        if isinstance(row, PaymentEntry):
            db.delete(row)
            continue
        if isinstance(row, Resident) and stay:
            cancel_history(row)
            record_changed(
                db,
                row,
                actor_id,
                kind=CANCELLED_SETTLEMENT_EVENT,
                title="Ошибочное проживание удалено",
                happened_on=stay.first_day,
            )
        elif row.employee_id is not None:
            record_changed(db, row, actor_id, kind="deleted", title="Удалена исходная запись")
        db.delete(row)
    if stay:
        db.flush()
        db.execute(delete(ResidentHistory).where(ResidentHistory.resident_id == stay.resident_id))
        db.execute(
            delete(HostelOccupancyChange).where(
                HostelOccupancyChange.resident_id == stay.resident_id
            )
        )
