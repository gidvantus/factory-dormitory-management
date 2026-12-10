"""Записи на аванс и расчёт по общежитию."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import notification_rules
from app.access import SUBSCRIBED_USER_RESPONSES, OwnDormitory, SubscribedUser
from app.db import get_db
from app.models.dormitory import Dormitory
from app.models.payment import PaymentEntry
from app.personnel import employee_by_number, resident_number_is_ambiguous
from app.schemas.payment import PaymentKind, PaymentResponse, UpdatePaymentRequest
from app.section_state import require_clear_list, require_section_writable, require_standard_add_row
from app.standard_period_filters import filter_period
from app.table_data import lock_dormitory
from app.table_pagination import Paging, TablePage, record_page

router = APIRouter(
    prefix="/dormitories/{dormitory_id}/payments",
    tags=["payments"],
    responses={**SUBSCRIBED_USER_RESPONSES},
)
DbSession = Annotated[Session, Depends(get_db)]
DormitoryId = Annotated[int, Path(ge=1, le=2147483647)]
PaymentId = Annotated[int, Path(ge=1, le=2147483647)]


def get_payment(db: Session, dormitory_id: int, kind: PaymentKind, row_id: int) -> PaymentEntry:
    row = db.get(PaymentEntry, row_id)
    if row is None or row.dormitory_id != dormitory_id or row.kind != kind:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Строка выплаты не найдена")
    return row


@router.get(
    "/{kind}",
    response_model=list[PaymentResponse] | TablePage[PaymentResponse],
    summary="Список на аванс или расчёт",
)
def list_payments(
    dormitory_id: DormitoryId,
    kind: PaymentKind,
    _user: SubscribedUser,
    db: DbSession,
    dormitory: OwnDormitory,
    paging: Paging,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
) -> list[PaymentEntry] | TablePage[PaymentResponse]:
    query = select(PaymentEntry).where(
        PaymentEntry.dormitory_id == dormitory_id, PaymentEntry.kind == kind
    )
    query = filter_period(
        db, dormitory, kind, query, PaymentEntry, from_date, to_date, required=kind == "settlement"
    )
    query = query.order_by(PaymentEntry.id)
    if paging.page is None:
        return list(db.scalars(query))
    return record_page(db, dormitory, kind, query, paging).response(PaymentResponse.model_validate)


@router.post(
    "/{kind}",
    response_model=PaymentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить строку выплаты",
)
def create_payment(
    dormitory_id: DormitoryId,
    kind: PaymentKind,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PaymentEntry:
    require_standard_add_row(db, dormitory_id, kind)
    lock_dormitory(db, dormitory_id)
    row = PaymentEntry(dormitory_id=dormitory_id, kind=kind)
    db.add(row)
    db.commit()
    db.refresh(row)
    # Правило на таблицу «На аванс»/«На расчёт» срабатывает на её же строку.
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key=kind, row_id=row.id, actor_id=_user.id
    )
    return row


@router.patch(
    "/{kind}/{row_id}", response_model=PaymentResponse, summary="Сохранить строку выплаты"
)
def update_payment(
    dormitory_id: DormitoryId,
    kind: PaymentKind,
    row_id: PaymentId,
    payload: UpdatePaymentRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PaymentEntry:
    require_section_writable(db, dormitory_id, kind)
    lock_dormitory(db, dormitory_id)
    row = get_payment(db, dormitory_id, kind, row_id)
    changes = payload.model_dump(exclude_unset=True)
    if kind == "advance" and "settlement_date" in changes:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Дата расчёта недоступна для аванса"
        )
    if kind == "settlement" and "advance_amount" in changes:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Сумма аванса недоступна для расчёта"
        )
    for field, value in changes.items():
        setattr(row, field, value)
    # Ручная выплата сверяется по карточке: номер её только находит (#348).
    # Ненайденный или неоднозначный номер не отвязывает уже найденную карточку:
    # иначе выплата перестала бы удаляться при выселении (ревью #348).
    if row.source_resident_id is None and "personnel_number" in changes:
        if changes["personnel_number"] is None:
            row.employee_id = None
        else:
            number = changes["personnel_number"]
            dormitory = db.get(Dormitory, dormitory_id)
            # Номер, который носят несколько проживающих общежития, карточку не
            # определяет: привязка к одной из них удаляла бы чужую выплату.
            if (
                dormitory is not None
                and dormitory.organization_id is not None
                and not resident_number_is_ambiguous(db, dormitory_id, number)
            ):
                employee = employee_by_number(db, dormitory.organization_id, number)
                if employee is not None:
                    row.employee_id = employee.id
    db.commit()
    db.refresh(row)
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key=kind, row_id=row.id, actor_id=_user.id
    )
    return row


@router.delete(
    "/{kind}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Очистить весь список аванса или расчёта",
)
def clear_payments(
    dormitory_id: DormitoryId,
    kind: PaymentKind,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    require_clear_list(db, dormitory_id, kind)
    db.execute(
        delete(PaymentEntry).where(
            PaymentEntry.dormitory_id == dormitory_id, PaymentEntry.kind == kind
        )
    )
    db.commit()


@router.delete(
    "/{kind}/{row_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить строку выплаты"
)
def delete_payment(
    dormitory_id: DormitoryId,
    kind: PaymentKind,
    row_id: PaymentId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    require_section_writable(db, dormitory_id, kind)
    lock_dormitory(db, dormitory_id)
    db.delete(get_payment(db, dormitory_id, kind, row_id))
    db.commit()
