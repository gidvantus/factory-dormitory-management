"""Список проживающих, общий для пользователей общежития."""

import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from sqlalchemy import func, or_, select, union_all
from sqlalchemy.orm import Session, lazyload

from app import notification_rules
from app.access import SUBSCRIBED_USER_RESPONSES, OwnDormitory, SubscribedUser, own_dormitory
from app.api.organization import Membership
from app.db import get_db
from app.hostel_occupancy import occupancy_today
from app.hostel_resident_fields import set_occupancy_day
from app.models.arrival_plan import ArrivalVisit
from app.models.hostel import Hostel
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.resident import Resident, ResidentHistory
from app.outflow_departure_cancellation import resident_restore_snapshot
from app.outflow_fields import apply_outflow_fields
from app.personnel import RESIDENT_OUTFLOW_TITLE, record_changed
from app.resident_history import name_columns
from app.resident_identity import entry_fields
from app.resident_outflow import prepare_outflow
from app.resident_payments import copy_payment_values, existing_payment
from app.resident_transfer import prepare_transfer
from app.schemas.outflow import OutflowResponse
from app.schemas.payment import (
    PaymentColumnsRequired,
    PaymentKind,
    PaymentResponse,
    RegisterPaymentRequest,
    ResidentPaymentResponse,
)
from app.schemas.resident import (
    HostelOption,
    ResidentHistoryPage,
    ResidentHistoryRow,
    ResidentResponse,
    ResidentsResponse,
    UpdateResidentRequest,
)
from app.schemas.resident_outflow import ResidentOutflowPreview, ResidentOutflowRequest
from app.schemas.resident_transfer import (
    TransferPreviewRequest,
    TransferPreviewResponse,
    TransferResidentRequest,
)
from app.section_state import require_section, require_section_writable, require_standard_add_row
from app.standard_period_filters import filter_period
from app.table_data import columns_for, lock_dormitory, validate_resident_gender
from app.table_pagination import PAGE_SIZE, Paging, page_number, record_page

router = APIRouter(
    prefix="/dormitories/{dormitory_id}/residents",
    tags=["residents"],
    responses={**SUBSCRIBED_USER_RESPONSES},
)
DbSession = Annotated[Session, Depends(get_db)]
DormitoryId = Annotated[int, Path(ge=1, le=2147483647)]
ResidentId = Annotated[int, Path(ge=1, le=2147483647)]


def get_resident(db: Session, dormitory_id: int, resident_id: int) -> Resident:
    resident = db.get(Resident, resident_id)
    if resident is None or resident.dormitory_id != dormitory_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Проживающий не найден")
    return resident


def resident_response(
    db: Session, resident: Resident, arrival_sources: dict[int, dict[str, Any]] | None = None
) -> ResidentResponse:
    hostel = db.get(Hostel, resident.hostel_id) if resident.hostel_id else None
    if arrival_sources is not None:
        source = arrival_sources.get(resident.id)
    else:
        visit = db.scalar(select(ArrivalVisit).where(ArrivalVisit.resident_id == resident.id))
        source = (visit.settlement or {}).get("source") if visit else None
    return ResidentResponse.model_validate(
        {
            **resident.__dict__,
            "hostel_name": hostel.name if hostel else None,
            "arrival_source": source,
        }
    )


class ResidentsPage(ResidentsResponse):
    total: int
    page: int


@router.get("/history", response_model=ResidentHistoryPage, summary="Состав проживающих на дату")
def residents_on_day(
    dormitory_id: DormitoryId,
    day: Annotated[date, Query()],
    _user: SubscribedUser,
    db: DbSession,
    dormitory: OwnDormitory,
    paging: Paging,
) -> ResidentHistoryPage:
    require_section(db, dormitory_id, "residents")
    since = dormitory.resident_history_since
    if day < since:
        return ResidentHistoryPage(since=since, availability="before_history")
    if day > occupancy_today():
        return ResidentHistoryPage(since=since, availability="future")

    column = name_columns(db, [dormitory_id]).get(dormitory_id)
    name = (
        func.coalesce(
            func.nullif(Resident.custom_values[str(column)].as_string(), ""), Resident.full_name
        )
        if column is not None
        else Resident.full_name
    )
    active = (
        select(
            Resident.id,
            name.label("full_name"),
            Resident.personnel_number,
            Hostel.name.label("hostel_name"),
        )
        .outerjoin(Hostel, Hostel.id == Resident.hostel_id)
        .where(
            Resident.dormitory_id == dormitory_id,
            or_(Resident.history_started_on.is_(None), Resident.history_started_on <= day),
        )
    )
    closed = select(
        ResidentHistory.resident_id,
        ResidentHistory.full_name,
        ResidentHistory.personnel_number,
        ResidentHistory.hostel_name,
    ).where(
        ResidentHistory.dormitory_id == dormitory_id,
        ResidentHistory.starts_on <= day,
        ResidentHistory.ends_on > day,
    )
    composition = union_all(active, closed).subquery()
    query = select(composition)
    for word in paging.q.split():
        query = query.where(
            or_(
                composition.c.full_name.icontains(word, autoescape=True),
                composition.c.personnel_number.icontains(word, autoescape=True),
                composition.c.hostel_name.icontains(word, autoescape=True),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    page = page_number(paging.page, total)
    rows = db.execute(
        query.order_by(composition.c.id.desc()).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
    ).mappings()
    return ResidentHistoryPage(
        since=since,
        availability="available",
        rows=[ResidentHistoryRow.model_validate(row) for row in rows],
        total=total,
        page=page,
    )


@router.get(
    "",
    response_model=ResidentsResponse | ResidentsPage,
    summary="Проживающие и действующие хостелы",
)
def list_residents(
    dormitory_id: DormitoryId,
    _user: SubscribedUser,
    db: DbSession,
    month: Annotated[date, Query()],
    dormitory: OwnDormitory,
    paging: Paging,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
) -> ResidentsResponse | ResidentsPage:
    if month.day != 1:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Укажите первый день месяца")
    query = (
        select(Resident).where(Resident.dormitory_id == dormitory_id).order_by(Resident.id.desc())
    )
    query = filter_period(db, dormitory, "residents", query, Resident, from_date, to_date)
    selected = None
    if paging.page is None:
        residents = db.scalars(query).all()
    else:
        columns = columns_for(db, dormitory_id, "residents") if paging.q.strip() else []
        mapped = entry_fields(db, dormitory_id, columns) if columns else {}
        custom = {col.id for col in columns if not col.builtin_key}

        def searchable(row: Resident) -> Iterable[str | None]:
            name, phone = row.full_name, row.phone
            if mapped.get("full_name") in custom:
                name = row.custom_values.get(str(mapped["full_name"]), name)
            if mapped.get("phone") in custom:
                phone = row.custom_values.get(str(mapped["phone"]), phone)
            return name, phone, row.personnel_number, re.sub(r"[^0-9]", "", str(phone or ""))

        if re.fullmatch(r"[+0-9\s()-]+", paging.q) and re.search(r"[0-9]", paging.q):
            paging = replace(paging, q=re.sub(r"[^0-9]", "", paging.q))
        selected = record_page(db, dormitory, "residents", query, paging, search=searchable)
        residents = selected.rows
    hostels = db.scalars(
        select(Hostel)
        .where(
            Hostel.dormitory_id == dormitory_id,
            Hostel.active_from_month <= month,
            or_(Hostel.active_until_month.is_(None), Hostel.active_until_month > month),
        )
        .order_by(Hostel.name, Hostel.id)
    ).all()
    arrival_sources = {
        visit.resident_id: visit.settlement["source"]
        for visit in db.scalars(
            select(ArrivalVisit)
            .options(lazyload(ArrivalVisit.resident))
            .where(ArrivalVisit.resident_id.in_([resident.id for resident in residents]))
        )
        if visit.resident_id is not None and visit.settlement and "source" in visit.settlement
    }
    response = ResidentsResponse(
        residents=[resident_response(db, resident, arrival_sources) for resident in residents],
        hostels=[HostelOption(id=hostel.id, name=hostel.name) for hostel in hostels],
    )
    if selected:
        return ResidentsPage(**response.model_dump(), total=selected.total, page=selected.page)
    return response


@router.post(
    "",
    response_model=ResidentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить строку",
)
def create_resident(
    dormitory_id: DormitoryId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> ResidentResponse:
    require_standard_add_row(db, dormitory_id, "residents")
    resident = Resident(dormitory_id=dormitory_id)
    db.add(resident)
    db.commit()
    db.refresh(resident)
    # Legacy-маршрут создания пустой строки сохранён для внутренних сценариев
    # (ячейки, подготовка данных). Карточку он не создаёт (#350).
    notification_rules.notify_row_written(
        db,
        dormitory_id=dormitory_id,
        table_key="residents",
        row_id=resident.id,
        actor_id=_user.id,
    )
    return resident_response(db, resident)


@router.post(
    "/{resident_id}/payments/{kind}",
    response_model=ResidentPaymentResponse | PaymentColumnsRequired,
    status_code=status.HTTP_201_CREATED,
    summary="Записать проживающего на аванс или расчёт",
)
def register_payment(
    dormitory_id: DormitoryId,
    resident_id: ResidentId,
    kind: PaymentKind,
    response: Response,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
    payload: RegisterPaymentRequest | None = None,
) -> ResidentPaymentResponse | PaymentColumnsRequired:
    # Один замок защищает сравнение и вставку от одновременных нажатий,
    # а также от изменения пользовательских столбцов и значений во время копирования.
    require_section_writable(db, dormitory_id, "residents")
    require_section_writable(db, dormitory_id, kind)
    lock_dormitory(db, dormitory_id)
    resident = get_resident(db, dormitory_id, resident_id)
    preview_only = bool(payload and payload.preview_only)
    fields, custom, copied, skipped, choices = copy_payment_values(
        db,
        dormitory_id,
        resident,
        kind,
        check_columns=preview_only or bool(payload and payload.check_columns),
    )
    existing = existing_payment(db, dormitory_id, resident, kind, fields)
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        db.commit()
        return ResidentPaymentResponse(
            payment=PaymentResponse.model_validate(existing),
            created=False,
            copied_columns=[],
            skipped_columns=[],
        )
    if choices or preview_only:
        response.status_code = status.HTTP_200_OK
        db.commit()
        return PaymentColumnsRequired(column_choices=choices, can_continue=bool(copied))
    if not copied:
        raise HTTPException(422, "Нет заполненных столбцов с совпадающим названием и типом")
    row = PaymentEntry(
        dormitory_id=dormitory_id,
        kind=kind,
        source_resident_id=resident_id,
        employee_id=resident.employee_id,
        custom_values=custom,
        **fields,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    # Строка «На аванс»/«На расчёт» записана в свою таблицу — правила этой
    # таблицы ставятся после коммита. Ветка «строка уже есть» выше доставок не
    # создаёт: новой записи там нет.
    notification_rules.notify_row_written(
        db,
        dormitory_id=dormitory_id,
        table_key=kind,
        row_id=row.id,
        actor_id=_user.id,
    )
    return ResidentPaymentResponse(
        payment=PaymentResponse.model_validate(row),
        created=True,
        copied_columns=copied,
        skipped_columns=skipped,
    )


@router.post("/{resident_id}/transfer/preview", response_model=TransferPreviewResponse)
def preview_transfer(
    dormitory_id: DormitoryId,
    resident_id: ResidentId,
    payload: TransferPreviewRequest,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> TransferPreviewResponse:
    # Перевод идёт в другое общежитие из тела: оно тоже обязано быть своим.
    own_dormitory(db, payload.target_dormitory_id, membership)
    plan = prepare_transfer(
        db, dormitory_id, resident_id, payload.target_dormitory_id, payload.month
    )
    db.commit()
    return plan.preview


@router.post("/{resident_id}/transfer", response_model=ResidentResponse)
def transfer_resident(
    dormitory_id: DormitoryId,
    resident_id: ResidentId,
    payload: TransferResidentRequest,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> ResidentResponse:
    own_dormitory(db, payload.target_dormitory_id, membership)
    plan = prepare_transfer(
        db, dormitory_id, resident_id, payload.target_dormitory_id, payload.month
    )
    if payload.preview_token != plan.preview.preview_token:
        raise HTTPException(409, "Данные или столбцы изменились. Повторно проверьте перевод")
    if plan.preview.warnings and not payload.confirm_loss:
        raise HTTPException(409, "Подтвердите перевод без перечисленных полей")
    record_changed(
        db, plan.resident, _user.id, kind="transfer", title="Перевод · предыдущее проживание"
    )
    for field in UpdateResidentRequest.model_fields:
        setattr(plan.resident, field, plan.fields.get(field))
    plan.resident.custom_values = plan.custom
    plan.resident.dormitory_id = payload.target_dormitory_id
    record_changed(db, plan.resident, _user.id, kind="transfer", title="Перевод · новое проживание")
    db.commit()
    db.refresh(plan.resident)
    # Перевод — штатный путь появления строки «Проживающих» в целевом общежитии,
    # поэтому правило срабатывает у **целевого** общежития: строка теперь живёт
    # в нём. Источник события не получает — там строка ушла.
    notification_rules.notify_row_written(
        db,
        dormitory_id=payload.target_dormitory_id,
        table_key="residents",
        row_id=plan.resident.id,
        actor_id=_user.id,
    )
    return resident_response(db, plan.resident)


@router.post("/{resident_id}/outflow/preview", response_model=ResidentOutflowPreview)
def preview_outflow(
    dormitory_id: DormitoryId,
    resident_id: ResidentId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> ResidentOutflowPreview:
    require_section_writable(db, dormitory_id, "residents")
    plan = prepare_outflow(db, dormitory_id, resident_id)
    db.commit()
    return plan.preview


@router.post(
    "/{resident_id}/outflow", response_model=OutflowResponse, status_code=status.HTTP_201_CREATED
)
def move_to_outflow(
    dormitory_id: DormitoryId,
    resident_id: ResidentId,
    payload: ResidentOutflowRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> PersonnelOutflow:
    require_section_writable(db, dormitory_id, "residents")
    plan = prepare_outflow(db, dormitory_id, resident_id)
    if payload.preview_token != plan.preview.preview_token:
        raise HTTPException(409, "Данные, столбцы или выплаты изменились. Повторно проверьте отток")
    if plan.preview.warnings and not payload.confirm_loss:
        raise HTTPException(409, "Подтвердите перенос в отток без перечисленных полей")
    apply_outflow_fields(
        db,
        dormitory_id,
        plan.fields,
        plan.custom,
        payload.model_dump(exclude_unset=True, include={"reason", "departure_date"}),
    )
    departure_date = plan.fields.get("departure_date")
    record_changed(
        db,
        plan.resident,
        _user.id,
        kind="outflow",
        title=RESIDENT_OUTFLOW_TITLE,
        happened_on=departure_date,
        snapshot_extra={
            "resident_record": resident_restore_snapshot(plan.resident),
            "deleted_payment_count": len(plan.payments),
        },
    )
    row = PersonnelOutflow(
        dormitory_id=dormitory_id,
        employee_id=plan.resident.employee_id,
        custom_values=plan.custom,
        **plan.fields,
    )
    db.add(row)
    db.flush()
    record_changed(db, row, _user.id, snapshot_extra={"source_resident_id": resident_id})
    for payment in plan.payments:
        db.delete(payment)
    set_occupancy_day(plan.resident, departure_date)
    db.delete(plan.resident)
    db.commit()
    db.refresh(row)
    # Перенос «Проживающие → Отток» пишет строку в таблицу «Отток»: правило этой
    # таблицы срабатывает так же, как у строки, добавленной кнопкой «+».
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="outflow", row_id=row.id, actor_id=_user.id
    )
    db.refresh(row)
    return row


@router.patch(
    "/{resident_id}", response_model=ResidentResponse, summary="Сохранить поля проживающего"
)
def update_resident(
    dormitory_id: DormitoryId,
    resident_id: ResidentId,
    payload: UpdateResidentRequest,
    _user: SubscribedUser,
    db: DbSession,
    month: Annotated[date, Query()],
    _dormitory: OwnDormitory,
) -> ResidentResponse:
    require_section_writable(db, dormitory_id, "residents")
    lock_dormitory(db, dormitory_id)
    resident = get_resident(db, dormitory_id, resident_id)
    if month.day != 1:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Укажите первый день месяца")
    changes = payload.model_dump(exclude_unset=True)
    if "gender" in changes:
        validate_resident_gender(db, dormitory_id, payload.gender, previous=resident.gender)
    if "hostel_id" in changes and changes["hostel_id"] is not None:
        hostel = db.get(Hostel, changes["hostel_id"])
        if (
            hostel is None
            or hostel.dormitory_id != dormitory_id
            or hostel.active_from_month > month
            or (hostel.active_until_month is not None and hostel.active_until_month <= month)
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Хостел не действует в этом месяце"
            )
    start = changes.get("shift_start", resident.shift_start)
    end = changes.get("shift_end", resident.shift_end)
    if start is not None and end is not None and end < start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Конец вахты раньше начала")
    for field, value in changes.items():
        setattr(resident, field, value)
    if {"full_name", "phone"} & changes.keys():
        from app.resident_identity import write_entry_identity

        write_entry_identity(db, resident, set(changes))
    record_changed(db, resident, _user.id)
    db.commit()
    db.refresh(resident)
    # Правка строки уже подтверждена: правила ставятся после коммита, а их
    # падение не меняет ответ ручки.
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="residents", row_id=resident.id, actor_id=_user.id
    )
    return resident_response(db, resident)


@router.delete("/{resident_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить строку")
def delete_resident(
    dormitory_id: DormitoryId,
    resident_id: ResidentId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    require_section_writable(db, dormitory_id, "residents")
    lock_dormitory(db, dormitory_id)
    resident = get_resident(db, dormitory_id, resident_id)
    record_changed(
        db, resident, _user.id, kind="deleted", title="Удалена исходная запись проживания"
    )
    db.delete(resident)
    db.commit()
