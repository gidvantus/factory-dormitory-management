"""Записи об оттоке персонала."""

from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notification_rules
from app.access import SUBSCRIBED_USER_RESPONSES, OwnDormitory, SubscribedUser
from app.db import get_db
from app.hostel_resident_fields import set_occupancy_day
from app.models.outflow import PersonnelOutflow
from app.outflow_departure_cancellation import (
    OUTFLOW_EVICTION_TITLE,
    RESIDENT_EVICTION_TITLE,
    resident_restore_snapshot,
)
from app.outflow_eviction import prepare_eviction
from app.outflow_fields import field_columns, outflow_fields, remember_reason
from app.personnel import record_changed
from app.schemas.outflow import (
    OutflowEvictionPreview,
    OutflowEvictionRequest,
    OutflowFields,
    OutflowResponse,
    UpdateOutflowRequest,
)
from app.section_state import require_section_writable, require_standard_add_row
from app.standard_period_filters import filter_period
from app.table_data import ensure_columns, lock_dormitory
from app.table_pagination import Paging, TablePage, record_page

router = APIRouter(
    prefix="/dormitories/{dormitory_id}/outflow",
    tags=["outflow"],
    responses={**SUBSCRIBED_USER_RESPONSES},
)
DbSession = Annotated[Session, Depends(get_db)]
DormitoryId = Annotated[int, Path(ge=1, le=2147483647)]
OutflowId = Annotated[int, Path(ge=1, le=2147483647)]


def get_outflow(db: Session, dormitory_id: int, row_id: int) -> PersonnelOutflow:
    row = db.get(PersonnelOutflow, row_id)
    if row is None or row.dormitory_id != dormitory_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Строка оттока не найдена")
    return row


@router.get(
    "",
    response_model=list[OutflowResponse] | TablePage[OutflowResponse],
    summary="Отток персонала за период",
)
def list_outflow(
    dormitory_id: DormitoryId,
    _user: SubscribedUser,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    dormitory: OwnDormitory,
    paging: Paging,
) -> list[PersonnelOutflow] | TablePage[OutflowResponse]:
    query = (
        select(PersonnelOutflow)
        .where(PersonnelOutflow.dormitory_id == dormitory_id)
        .order_by(PersonnelOutflow.id.desc())
    )
    query = filter_period(db, dormitory, "outflow", query, PersonnelOutflow, from_date, to_date)
    if paging.page is None:
        return list(db.scalars(query))
    return record_page(db, dormitory, "outflow", query, paging).response(
        OutflowResponse.model_validate
    )


@router.post(
    "",
    response_model=OutflowResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить строку оттока",
)
def create_outflow(
    dormitory_id: DormitoryId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PersonnelOutflow:
    require_standard_add_row(db, dormitory_id, "outflow")
    row = PersonnelOutflow(dormitory_id=dormitory_id)
    db.add(row)
    db.commit()
    db.refresh(row)
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="outflow", row_id=row.id, actor_id=_user.id
    )
    return row


@router.get("/fields", response_model=OutflowFields)
def read_fields(
    dormitory_id: DormitoryId, _user: SubscribedUser, db: DbSession, _dormitory: OwnDormitory
) -> OutflowFields:
    result = outflow_fields(db, dormitory_id)
    db.commit()
    return result


@router.patch("/{row_id}", response_model=OutflowResponse, summary="Сохранить строку оттока")
def update_outflow(
    dormitory_id: DormitoryId,
    row_id: OutflowId,
    payload: UpdateOutflowRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PersonnelOutflow:
    require_section_writable(db, dormitory_id, "outflow")
    lock_dormitory(db, dormitory_id)
    row = get_outflow(db, dormitory_id, row_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        if field == "reason" and value:
            reason, _ = field_columns(ensure_columns(db, dormitory_id, "outflow"))
            if reason and reason.kind == "text" and reason.builtin_key == "reason":
                value = remember_reason(db, reason, value)
        setattr(row, field, value)
    record_changed(db, row, _user.id)
    db.commit()
    db.refresh(row)
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="outflow", row_id=row.id, actor_id=_user.id
    )
    return row


@router.delete("/{row_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить строку оттока")
def delete_outflow(
    dormitory_id: DormitoryId,
    row_id: OutflowId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    require_section_writable(db, dormitory_id, "outflow")
    lock_dormitory(db, dormitory_id)
    row = get_outflow(db, dormitory_id, row_id)
    if row.evicted_at:
        raise HTTPException(409, "Сотрудник уже выселен. Действия по этой строке недоступны")
    record_changed(db, row, _user.id, kind="deleted", title="Удалена исходная запись оттока")
    db.delete(row)
    db.commit()


@router.post("/{row_id}/evict/preview", response_model=OutflowEvictionPreview)
def preview_eviction(
    dormitory_id: DormitoryId,
    row_id: OutflowId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> OutflowEvictionPreview:
    plan = prepare_eviction(db, dormitory_id, row_id)
    db.commit()
    return plan.preview


@router.post("/{row_id}/evict", response_model=OutflowResponse, summary="Выселить сотрудника")
def evict_employee(
    dormitory_id: DormitoryId,
    row_id: OutflowId,
    payload: OutflowEvictionRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PersonnelOutflow:
    plan = prepare_eviction(db, dormitory_id, row_id)
    if payload.preview_token != plan.preview.preview_token:
        raise HTTPException(409, "Проживание или выплаты изменились. Повторно проверьте выселение")
    for resident in plan.residents:
        record_changed(
            db,
            resident,
            _user.id,
            kind="outflow",
            title=RESIDENT_EVICTION_TITLE,
            snapshot_extra={
                "resident_record": resident_restore_snapshot(resident),
                "deleted_payment_count": len(plan.payments),
            },
        )
    for payment in plan.payments:
        db.delete(payment)
    # Удаляем выплаты до проживающих, чтобы сохранить порядок внешних ключей.
    db.flush()
    for resident in plan.residents:
        set_occupancy_day(resident, plan.row.departure_date)
        db.delete(resident)
    plan.row.evicted_at = datetime.now(UTC)
    record_changed(
        db,
        plan.row,
        _user.id,
        kind="outflow",
        title=OUTFLOW_EVICTION_TITLE,
        snapshot_extra={
            "evicted_resident_ids": [resident.id for resident in plan.residents],
            "occupancy_backdated": True,
        },
    )
    db.commit()
    db.refresh(plan.row)
    return plan.row
