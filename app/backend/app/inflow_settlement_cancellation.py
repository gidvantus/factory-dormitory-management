"""Отмена заселения и удаление строк, связанных с конкретным проживанием."""

from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, cast

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import hostel_occupancy
from app.hostel_resident_fields import set_occupancy_day
from app.models.arrival_plan import ArrivalVisit
from app.models.dormitory import Dormitory
from app.models.hostel import HostelOccupancyChange
from app.models.inflow import PersonnelInflow
from app.models.payment import PaymentEntry
from app.models.resident import Resident
from app.personnel import (
    CANCELLED_SETTLEMENT_EVENT,
    digest,
    group_ids,
    identity_lock,
    record_changed,
)
from app.resident_history import cancel_history
from app.schemas.inflow import SettlementCancellationImpact, SettlementCancellationPreview
from app.schemas.payment import PaymentKind
from app.section_state import locked_dormitory, require_section_writable


@dataclass
class CancellationPlan:
    inflow: PersonnelInflow
    resident: Resident
    payments: list[PaymentEntry]
    first_occupancy_day: date
    preview: SettlementCancellationPreview


def prepare_cancellation(db: Session, dormitory: Dormitory, row_id: int) -> CancellationPlan:
    def linked_rows() -> tuple[PersonnelInflow, Resident, list[PaymentEntry]]:
        source = db.get(PersonnelInflow, row_id, populate_existing=True)
        if source is None or source.dormitory_id != dormitory.id:
            raise HTTPException(404, "Строка притока не найдена")
        if source.processed_as != "residents" or source.processed_row_id is None:
            raise HTTPException(409, "По этой строке нет заселения для отмены")
        resident = db.get(Resident, source.processed_row_id, populate_existing=True)
        if resident is None:
            raise HTTPException(
                409,
                "Проживание уже закрыто или удалено. "
                "Для отмены нужно отдельно проверить связанные записи.",
            )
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
    identifiers = {dormitory.id, current.dormitory_id, *(item.dormitory_id for item in payments)}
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
        raise HTTPException(409, "Часть связанных записей недоступна в этой организации")
    for identifier in sorted(identifiers):
        locked_dormitory(db, identifier)
    identity_lock(db)
    source, resident, payments = linked_rows()
    if resident.dormitory_id not in allowed or any(
        item.dormitory_id not in allowed for item in payments
    ):
        raise HTTPException(409, "Связанные записи изменились. Повторите проверку.")
    if source.employee_id is None or resident.employee_id not in group_ids(db, source.employee_id):
        raise HTTPException(409, "Связь с карточкой сотрудника изменилась. Проверьте заселение.")
    if db.scalar(select(ArrivalVisit.id).where(ArrivalVisit.resident_id == resident.id)):
        raise HTTPException(
            409, "Проживание связано с планом заездов. Проверьте его перед отменой."
        )

    require_section_writable(db, dormitory.id, "inflow")
    require_section_writable(db, resident.dormitory_id, "residents")
    impact: Counter[tuple[int, Literal["residents", "advance", "settlement"]]] = Counter()
    impact[resident.dormitory_id, "residents"] = 1
    for item in payments:
        assert item.kind in ("advance", "settlement")
        impact[item.dormitory_id, cast(PaymentKind, item.kind)] += 1
    for scope, table in impact:
        if table != "residents":
            require_section_writable(db, scope, table)

    today = hostel_occupancy.occupancy_today()
    first_day = db.scalar(
        select(func.min(HostelOccupancyChange.day)).where(
            HostelOccupancyChange.resident_id == resident.id
        )
    ) or min(source.settlement_date or today, today)

    def snapshot(row: PersonnelInflow | Resident | PaymentEntry) -> dict[str, Any]:
        return {column.key: getattr(row, column.key) for column in row.__table__.columns}

    preview = SettlementCancellationPreview(
        preview_token=digest(
            {
                "inflow": snapshot(source),
                "resident": snapshot(resident),
                "payments": [snapshot(item) for item in payments],
                "first_occupancy_day": first_day,
            }
        ),
        deletes=[
            SettlementCancellationImpact(
                dormitory_name=allowed[scope].name, table=table, count=count
            )
            for (scope, table), count in sorted(impact.items())
        ],
    )
    return CancellationPlan(source, resident, payments, first_day, preview)


def cancel_settlement(
    db: Session, plan: CancellationPlan, preview_token: str, actor_id: int
) -> None:
    if plan.preview.preview_token != preview_token:
        raise HTTPException(409, "Связанные записи изменились. Повторите проверку.")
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
