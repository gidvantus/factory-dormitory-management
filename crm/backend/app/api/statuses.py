"""Статусы лида организации: CRUD с проверкой прав, уникальности и занятости."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.cards import _require_kind_edit, require_any_crm_access
from app.db import get_db
from app.models.crm import CrmCard, CrmFunnelStatus, CrmStatus
from app.schemas.crm import CrmCardValidationError
from app.schemas.statuses import (
    StatusPayload,
    StatusResponse,
    name_key,
    normalize_status_name,
)
from app.security import CrmContext, CrmContextDep

STATUS_NOT_FOUND_DETAIL = "Статус не найден"
STATUS_NAME_CONFLICT_DETAIL = "Статус с таким названием уже есть"
STATUS_IN_USE_DETAIL = "Статус используется в воронке или карточке"

router = APIRouter(
    prefix="/crm",
    tags=["crm"],
    dependencies=[Depends(require_any_crm_access)],
)
DbSession = Annotated[Session, Depends(get_db)]
StatusId = Annotated[int, Path(ge=1, le=2147483647)]


def find_status(status_id: int, context: CrmContext, db: Session) -> CrmStatus:
    status = db.scalar(
        select(CrmStatus).where(
            CrmStatus.id == status_id,
            CrmStatus.organization_id == context.organization_id,
        )
    )
    if status is None:
        raise HTTPException(404, STATUS_NOT_FOUND_DETAIL)
    return status


def status_name_taken(
    db: Session,
    organization_id: int,
    key: str,
    *,
    exclude_id: int | None = None,
) -> bool:
    query = select(CrmStatus).where(CrmStatus.organization_id == organization_id)
    if exclude_id is not None:
        query = query.where(CrmStatus.id != exclude_id)
    return any(name_key(status.name) == key for status in db.scalars(query))


def organization_statuses(db: Session, organization_id: int) -> list[CrmStatus]:
    return list(
        db.scalars(
            select(CrmStatus)
            .where(CrmStatus.organization_id == organization_id)
            .order_by(CrmStatus.id)
        )
    )


@router.get("/statuses", response_model=list[StatusResponse])
def list_statuses(context: CrmContextDep, db: DbSession) -> list[CrmStatus]:
    return organization_statuses(db, context.organization_id)


@router.post("/statuses", response_model=StatusResponse, status_code=201)
def create_status(payload: StatusPayload, context: CrmContextDep, db: DbSession) -> CrmStatus:
    _require_kind_edit(context, "individual")
    try:
        name = normalize_status_name(payload.name)
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None
    if status_name_taken(db, context.organization_id, name_key(name)):
        raise HTTPException(409, STATUS_NAME_CONFLICT_DETAIL)
    status = CrmStatus(organization_id=context.organization_id, name=name)
    db.add(status)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, STATUS_NAME_CONFLICT_DETAIL) from None
    db.refresh(status)
    return status


@router.patch("/statuses/{status_id}", response_model=StatusResponse)
def rename_status(
    status_id: StatusId,
    payload: StatusPayload,
    context: CrmContextDep,
    db: DbSession,
) -> CrmStatus:
    _require_kind_edit(context, "individual")
    status = find_status(status_id, context, db)
    try:
        name = normalize_status_name(payload.name)
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None
    if status_name_taken(db, context.organization_id, name_key(name), exclude_id=status.id):
        raise HTTPException(409, STATUS_NAME_CONFLICT_DETAIL)
    status.name = name
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, STATUS_NAME_CONFLICT_DETAIL) from None
    db.refresh(status)
    return status


@router.delete("/statuses/{status_id}", status_code=204)
def delete_status(status_id: StatusId, context: CrmContextDep, db: DbSession) -> Response:
    _require_kind_edit(context, "individual")
    status = find_status(status_id, context, db)
    used_in_funnel = db.scalar(
        select(CrmFunnelStatus.status_id).where(CrmFunnelStatus.status_id == status.id).limit(1)
    )
    used_in_card = db.scalar(select(CrmCard.id).where(CrmCard.status_id == status.id).limit(1))
    if used_in_funnel is not None or used_in_card is not None:
        raise HTTPException(409, STATUS_IN_USE_DETAIL)
    db.delete(status)
    db.commit()
    return Response(status_code=204)
