"""Записи о притоке персонала."""

from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notification_rules, push_events
from app.access import (
    SUBSCRIBED_USER_RESPONSES,
    OwnDormitory,
    SubscribedUser,
    own_dormitory,
    scoped_dormitories,
)
from app.api.organization import Membership
from app.db import get_db
from app.dormitory_curator import curator_scope_blocks
from app.dormitory_operation_conflict import log_preview_conflict
from app.employee_card_columns import CARD_COLUMN_KINDS, configured_fields
from app.hostel_occupancy import occupancy_today
from app.hostel_resident_fields import set_occupancy_day
from app.inflow_actions import InflowAction, InflowPlan, prepare_inflow_action
from app.inflow_entry import copy_entry_to_inflow, entry_form, resident_data
from app.inflow_settlement_cancellation import cancel_settlement, prepare_cancellation
from app.inflow_status import residence_ids_in_outflow
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.resident import Resident
from app.occupancy import require_not_occupied
from app.outflow_fields import apply_outflow_fields
from app.personnel import (
    IDENTITY_FIELDS,
    employee_in_scope,
    event,
    fulfill_arrival,
    group_ids,
    normalized,
    record_changed,
)
from app.resident_identity import write_entry_identity
from app.schemas.inflow import (
    InflowActionPreview,
    InflowActionRequest,
    InflowActionResponse,
    InflowEntryForm,
    InflowEntryRequest,
    InflowListRow,
    InflowResponse,
    SettlementCancellationPreview,
    SettlementCancellationRequest,
    TransferDepartureCorrection,
    UpdateInflowRequest,
)
from app.schemas.resident import UpdateResidentRequest
from app.section_state import require_section_writable, require_standard_add_row
from app.standard_period_filters import filter_period
from app.table_data import (
    columns_for,
    ensure_columns,
    lock_dormitory,
    named_phone_column,
    normalize_value,
    record_value,
)
from app.table_pagination import Paging, TablePage, record_page
from app.transfer_departure import correct_transfer_departure

router = APIRouter(
    prefix="/dormitories/{dormitory_id}/inflow",
    tags=["inflow"],
    responses={**SUBSCRIBED_USER_RESPONSES},
)
DbSession = Annotated[Session, Depends(get_db)]
DormitoryId = Annotated[int, Path(ge=1, le=2147483647)]
InflowId = Annotated[int, Path(ge=1, le=2147483647)]
SEARCH_FIELD_KINDS = {role: CARD_COLUMN_KINDS[role] for role in ("full_name", "personnel_number")}
SEARCH_FIELD_NAMES = {
    "фио": "full_name",
    "ф и о": "full_name",
    "фамилия имя отчество": "full_name",
    "фио сотрудника": "full_name",
    "т н": "personnel_number",
    "тн": "personnel_number",
    "табельный номер": "personnel_number",
    "таб номер": "personnel_number",
}


def get_inflow(db: Session, dormitory_id: int, row_id: int) -> PersonnelInflow:
    row = db.get(PersonnelInflow, row_id)
    if row is None or row.dormitory_id != dormitory_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Строка притока не найдена")
    return row


@router.post("/{row_id}/settlement/cancel/preview", response_model=SettlementCancellationPreview)
def preview_settlement_cancellation(
    row_id: InflowId, _user: SubscribedUser, db: DbSession, dormitory: OwnDormitory
) -> SettlementCancellationPreview:
    with log_preview_conflict("settlement_cancellation", dormitory.id, "inflow", row_id):
        plan = prepare_cancellation(db, dormitory, row_id)
    db.commit()
    return plan.preview


@router.post("/{row_id}/settlement/cancel", response_model=InflowResponse)
def cancel_inflow_settlement(
    row_id: InflowId,
    payload: SettlementCancellationRequest,
    user: SubscribedUser,
    db: DbSession,
    dormitory: OwnDormitory,
) -> PersonnelInflow:
    plan = prepare_cancellation(db, dormitory, row_id)
    cancel_settlement(db, plan, payload.preview_token, user.id)
    db.commit()
    return plan.inflow


@router.get(
    "", response_model=list[InflowListRow] | TablePage[InflowListRow], summary="Приток за период"
)
def list_inflow(
    dormitory_id: DormitoryId,
    _user: SubscribedUser,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    dormitory: OwnDormitory,
    paging: Paging,
) -> list[InflowListRow] | TablePage[InflowListRow]:
    query = (
        select(PersonnelInflow)
        .where(PersonnelInflow.dormitory_id == dormitory_id)
        .order_by(PersonnelInflow.id.desc())
    )
    query = filter_period(db, dormitory, "inflow", query, PersonnelInflow, from_date, to_date)
    columns = (
        columns_for(db, dormitory_id, "inflow")
        if paging.page is not None and paging.q.strip()
        else []
    )
    mapped_roles = {
        column_id: role for role, column_id in configured_fields(dormitory, "inflow").items()
    }
    search_columns = [
        column
        for column in columns
        if not column.archived
        and not column.fill
        and column.kind
        in SEARCH_FIELD_KINDS.get(
            column.builtin_key
            or mapped_roles.get(column.id)
            or SEARCH_FIELD_NAMES.get(normalized("label", column.name), ""),
            (),
        )
    ]

    def searchable(row: PersonnelInflow) -> Iterable[Any]:
        if not columns:
            # В ещё не настроенной вкладке действуют стандартные столбцы.
            return row.full_name, row.personnel_number
        return (record_value(row, column) for column in search_columns)

    page = (
        record_page(db, dormitory, "inflow", query, paging, search=searchable)
        if paging.page is not None
        else None
    )
    rows = page.rows if page is not None else list(db.scalars(query))
    moved: set[int] = set()
    if any(row.processed_as == "residents" for row in rows):
        visible = (
            query if page is None else query.where(PersonnelInflow.id.in_([r.id for r in rows]))
        )
        moved = residence_ids_in_outflow(db, dormitory.organization_id, visible)

    def render(row: PersonnelInflow) -> InflowListRow:
        response = InflowListRow.model_validate(row)
        response.moved_to_outflow = (
            row.processed_as == "residents" and row.processed_row_id in moved
        )
        return response

    return [render(row) for row in rows] if page is None else page.response(render)


@router.post(
    "",
    response_model=InflowResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить строку притока",
)
def create_inflow(
    dormitory_id: DormitoryId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PersonnelInflow:
    require_standard_add_row(db, dormitory_id, "inflow")
    row = PersonnelInflow(dormitory_id=dormitory_id)
    db.add(row)
    db.commit()
    db.refresh(row)
    # Legacy-маршрут для внутренних сценариев; карточку не создаёт (#350).
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="inflow", row_id=row.id, actor_id=_user.id
    )
    return row


@router.post("/{row_id}/{action}/preview", response_model=InflowActionPreview)
def preview_action(
    dormitory_id: DormitoryId,
    row_id: InflowId,
    action: InflowAction,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> InflowActionPreview:
    plan = prepare_inflow_action(db, dormitory_id, row_id, action)
    if plan.preview.transfer_departure_date:
        source_id = plan.source.resident_values["transfer"].get("source_dormitory_id")
        source = db.get(Dormitory, source_id) if isinstance(source_id, int) else None
        plan.preview.can_correct_transfer_departure = (
            source is not None
            and source.organization_id == membership.organization_id
            and not curator_scope_blocks(membership, source)
            and not source.is_archived
            and not _dormitory.is_archived
        )
    db.commit()
    return plan.preview


@router.patch("/{row_id}/transfer-departure", status_code=204)
def change_transfer_departure(
    dormitory_id: DormitoryId,
    row_id: InflowId,
    payload: TransferDepartureCorrection,
    user: SubscribedUser,
    membership: Membership,
    dormitory: OwnDormitory,
    db: DbSession,
) -> None:
    inflow = get_inflow(db, dormitory_id, row_id)
    source_id = ((inflow.resident_values or {}).get("transfer") or {}).get("source_dormitory_id")
    if not isinstance(source_id, int):
        raise HTTPException(409, "Запись притока не связана с переводом")
    source = own_dormitory(db, source_id, membership)
    outflow = correct_transfer_departure(db, source, dormitory, row_id, payload, user.id)
    outflow_id = outflow.id
    db.commit()
    notification_rules.notify_row_written(
        db, dormitory_id=source_id, table_key="outflow", row_id=outflow_id, actor_id=user.id
    )
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="inflow", row_id=row_id, actor_id=user.id
    )


@router.get("/entry-form", response_model=InflowEntryForm)
def read_entry_form(
    dormitory_id: DormitoryId,
    month: Annotated[date, Query()],
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> InflowEntryForm:
    result = entry_form(db, dormitory_id, month)
    db.commit()
    return result


@router.post("/entries", response_model=InflowResponse, status_code=201)
def create_entry(
    dormitory_id: DormitoryId,
    payload: InflowEntryRequest,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PersonnelInflow:
    lock_dormitory(db, dormitory_id)
    require_standard_add_row(db, dormitory_id, "inflow")
    form = entry_form(db, dormitory_id, payload.month)
    if form.schema_token != payload.schema_token:
        raise HTTPException(409, "Столбцы или места проживания изменились. Проверьте форму ещё раз")
    columns = ensure_columns(db, dormitory_id, "residents")
    fields, custom, saved = resident_data(columns, payload.values, {h.id for h in form.hostels})
    if payload.employee_id is not None:
        employee = employee_in_scope(
            db,
            str(payload.employee_id),
            [item.id for item in scoped_dormitories(db, membership.organization_id)],
            organization_id=membership.organization_id,
        )
    else:
        assert payload.identity is not None and payload.identity.employee_id is not None
        employee = employee_in_scope(
            db,
            str(payload.identity.employee_id),
            [item.id for item in scoped_dormitories(db, membership.organization_id)],
            organization_id=membership.organization_id,
        )
    require_not_occupied(db, employee.id, dormitory_id)
    identity_values = {field: getattr(employee, field) for field in IDENTITY_FIELDS}
    for field, column_id in form.identity_columns.items():
        key = str(column_id)
        if key in custom and custom[key] is None and identity_values[field] is not None:
            custom[key] = identity_values[field]
            saved[key]["value"] = custom[key]
    # Из выбранной карточки можно подставить известные данные в оставленные пустыми поля.
    for column in columns:
        identity_field = column.builtin_key
        if (
            not column.archived
            and identity_field is not None
            and identity_field in IDENTITY_FIELDS
            and not fields.get(identity_field)
        ):
            fields[identity_field] = identity_values[identity_field]
    try:
        resident_fields = UpdateResidentRequest.model_validate(fields)
    except ValidationError as exc:
        raise HTTPException(422, "Проверьте данные сотрудника и формат телефона") from exc
    for column in columns:
        if str(column.id) in saved and column.builtin_key:
            saved[str(column.id)]["value"] = resident_fields.model_dump(mode="json")[
                column.builtin_key
            ]
    resident = Resident(custom_values=custom, **resident_fields.model_dump(exclude_unset=True))
    inflow_columns = ensure_columns(db, dormitory_id, "inflow")
    inflow_fields, inflow_custom = copy_entry_to_inflow(resident, columns, inflow_columns)
    phone_column = named_phone_column(inflow_columns, include_archived=True)
    if phone_column is not None and employee.phone:
        # Телефон притока — системный named-столбец; пишется только непустой
        # телефон карточки, пустой табличный не затирает (#350, #366).
        inflow_custom[str(phone_column.id)] = normalize_value(phone_column, employee.phone)
    for field in ("full_name", "personnel_number"):
        if not inflow_fields.get(field) and any(
            not col.archived and col.builtin_key == field for col in inflow_columns
        ):
            inflow_fields[field] = identity_values[field]
    row = PersonnelInflow(
        dormitory_id=dormitory_id,
        employee_id=employee.id,
        custom_values=inflow_custom,
        resident_values={"month": payload.month.isoformat(), "columns": saved},
        **inflow_fields,
    )
    db.add(row)
    db.flush()
    record_changed(db, row, user.id)
    event(
        db,
        employee.id,
        "identity",
        "Создана строка по карточке сотрудника",
        user.id,
        dormitory_id=dormitory_id,
        source_table="inflow",
        source_id=row.id,
        snapshot={"employee_id": employee.id},
    )
    db.commit()
    db.refresh(row)
    # Новая строка притока: правила этой таблицы ставятся после коммита.
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="inflow", row_id=row.id, actor_id=user.id
    )
    # Сотрудник из другого общежития: уведомляем коменданта того общежития.
    push_events.safe_notify_inflow_created(
        db,
        organization_id=membership.organization_id,
        new_dormitory_id=dormitory_id,
        row_id=row.id,
        employee_id=row.employee_id,
    )
    return row


def set_transfer_arrival(plan: InflowPlan, payload: InflowActionRequest) -> None:
    departure = plan.preview.transfer_departure_date
    has_hostel_choice = "hostel_id" in payload.model_fields_set
    if departure is None:
        if {"settlement_date", "hostel_id"} & payload.model_fields_set:
            raise HTTPException(422, "Эти поля доступны при заселении после перевода")
        return
    actual = payload.settlement_date or plan.source.settlement_date
    if actual is None:
        raise HTTPException(422, "Укажите дату заселения")
    if actual < departure:
        raise HTTPException(422, "Дата заселения раньше даты выезда из прежнего общежития")
    if actual > occupancy_today():
        raise HTTPException(422, "Дата заселения не может быть позже сегодняшнего дня")
    month = actual.replace(day=1)
    available = [
        hostel.id
        for hostel in plan.preview.transfer_hostels
        if hostel.active_from_month <= month
        and (hostel.active_until_month is None or month < hostel.active_until_month)
    ]
    if has_hostel_choice:
        if payload.hostel_id is not None and payload.hostel_id not in available:
            raise HTTPException(422, "Место проживания недоступно в месяце заселения")
        plan.fields["hostel_id"] = payload.hostel_id
    elif plan.fields.get("hostel_id") not in available:
        plan.fields["hostel_id"] = available[0] if len(available) == 1 else None
    plan.source.settlement_date = actual


@router.post("/{row_id}/{action}", response_model=InflowActionResponse, status_code=201)
def process_inflow(
    dormitory_id: DormitoryId,
    row_id: InflowId,
    action: InflowAction,
    payload: InflowActionRequest,
    user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> InflowActionResponse:
    plan = prepare_inflow_action(db, dormitory_id, row_id, action)
    if payload.preview_token != plan.preview.preview_token:
        raise HTTPException(409, "Данные или столбцы изменились. Подтвердите действие ещё раз")
    values = payload.model_dump(exclude_unset=True, include={"reason", "departure_date"})
    if action == "outflow":
        available = plan.preview.fields
        if available and available.reason_column and not values.get("reason"):
            raise HTTPException(422, "Укажите причину оттока")
        if (
            available
            and available.departure_column
            and not (values.get("departure_date") or plan.fields.get("departure_date"))
        ):
            raise HTTPException(422, "Укажите дату оттока")
        apply_outflow_fields(db, dormitory_id, plan.fields, plan.custom, values)
    elif values:
        raise HTTPException(422, "Причина и дата оттока не используются при заселении")
    set_transfer_arrival(plan, payload)
    record_changed(db, plan.source, user.id)
    if not plan.source.employee_id:
        raise HTTPException(422, "Заполните данные сотрудника в притоке")
    if action == "settle" and db.scalar(
        select(Resident.id).where(Resident.employee_id.in_(group_ids(db, plan.source.employee_id)))
    ):
        raise HTTPException(
            409, "Этот сотрудник уже есть в «Проживающих». Сначала оформите его выезд или перевод"
        )
    model = Resident if action == "settle" else PersonnelOutflow
    target = model(
        dormitory_id=dormitory_id,
        employee_id=plan.source.employee_id,
        custom_values=plan.custom,
        **plan.fields,
    )
    settlement_date = None
    if isinstance(target, Resident):
        settlement_date = plan.source.settlement_date
        set_occupancy_day(target, settlement_date)
    db.add(target)
    db.flush()
    if isinstance(target, Resident):
        # Связанные столбцы личности у нового проживающего получают данные карточки
        # даже если в снимке притока остались старые значения (#350).
        write_entry_identity(db, target, {"full_name", "phone"})
        db.flush()
    record_changed(
        db,
        target,
        user.id,
        happened_on=settlement_date,
        snapshot_extra={"transfer_settlement": True}
        if plan.preview.transfer_departure_date
        else None,
    )
    if isinstance(target, Resident):
        fulfill_arrival(db, target, user.id)
    plan.source.processed_as = plan.preview.destination
    plan.source.processed_row_id = target.id
    plan.source.processed_at = datetime.now(UTC)
    record_changed(
        db,
        plan.source,
        user.id,
        kind="source",
        title="Приток · заселён в общежитие" if action == "settle" else "Приток · записан в отток",
    )
    db.commit()
    # События двух таблиц: обработанная строка притока и созданная ею строка
    # назначения. Обе записи уже закоммичены, хуки идут после коммита.
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="inflow", row_id=plan.source.id, actor_id=user.id
    )
    notification_rules.notify_row_written(
        db,
        dormitory_id=dormitory_id,
        table_key="residents" if action == "settle" else "outflow",
        row_id=target.id,
        actor_id=user.id,
    )
    return InflowActionResponse(
        inflow=InflowResponse.model_validate(plan.source),
        destination=plan.preview.destination,
        row_id=target.id,
    )


@router.patch("/{row_id}", response_model=InflowResponse, summary="Сохранить строку притока")
def update_inflow(
    dormitory_id: DormitoryId,
    row_id: InflowId,
    payload: UpdateInflowRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PersonnelInflow:
    require_section_writable(db, dormitory_id, "inflow")
    lock_dormitory(db, dormitory_id)
    row = get_inflow(db, dormitory_id, row_id)
    changes = payload.model_dump(exclude_unset=True)
    if (
        row.processed_as == "residents"
        and (row.resident_values or {}).get("transfer")
        and "settlement_date" in changes
        and changes["settlement_date"] != row.settlement_date
    ):
        raise HTTPException(409, "Чтобы изменить дату, отмените заселение и оформите его заново")
    for field, value in changes.items():
        setattr(row, field, value)
    record_changed(db, row, _user.id)
    db.commit()
    db.refresh(row)
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="inflow", row_id=row.id, actor_id=_user.id
    )
    return row


@router.delete(
    "/{row_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить строку притока"
)
def delete_inflow(
    dormitory_id: DormitoryId,
    row_id: InflowId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    require_section_writable(db, dormitory_id, "inflow")
    lock_dormitory(db, dormitory_id)
    row = get_inflow(db, dormitory_id, row_id)
    if row.processed_as:
        raise HTTPException(409, "Строка притока уже обработана. Действия по ней недоступны")
    record_changed(db, row, _user.id, kind="deleted", title="Удалена исходная запись притока")
    db.delete(row)
    db.commit()
