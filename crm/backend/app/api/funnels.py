"""Воронки продаж организации: CRUD с упорядоченным набором статусов."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.cards import _require_kind_edit, require_any_crm_access
from app.api.statuses import organization_statuses
from app.db import get_db
from app.models.crm import CrmFunnel, CrmFunnelStatus
from app.schemas.crm import CrmCardValidationError
from app.schemas.statuses import (
    FunnelCreate,
    FunnelResponse,
    FunnelUpdate,
    name_key,
    normalize_funnel_name,
    validate_funnel_status_ids,
)
from app.security import CrmContext, CrmContextDep

FUNNEL_NOT_FOUND_DETAIL = "Воронка не найдена"
FUNNEL_NAME_CONFLICT_DETAIL = "Воронка с таким названием уже есть"

router = APIRouter(
    prefix="/crm",
    tags=["crm"],
    dependencies=[Depends(require_any_crm_access)],
)
DbSession = Annotated[Session, Depends(get_db)]
FunnelId = Annotated[int, Path(ge=1, le=2147483647)]


def _find_funnel(funnel_id: int, context: CrmContext, db: Session) -> CrmFunnel:
    funnel = db.scalar(
        select(CrmFunnel).where(
            CrmFunnel.id == funnel_id,
            CrmFunnel.organization_id == context.organization_id,
        )
    )
    if funnel is None:
        raise HTTPException(404, FUNNEL_NOT_FOUND_DETAIL)
    return funnel


def _funnel_name_taken(
    db: Session,
    organization_id: int,
    key: str,
    *,
    exclude_id: int | None = None,
) -> bool:
    query = select(CrmFunnel).where(CrmFunnel.organization_id == organization_id)
    if exclude_id is not None:
        query = query.where(CrmFunnel.id != exclude_id)
    return any(name_key(funnel.name) == key for funnel in db.scalars(query))


def _funnel_status_ids(db: Session, funnel_id: int) -> list[int]:
    return list(
        db.scalars(
            select(CrmFunnelStatus.status_id)
            .where(CrmFunnelStatus.funnel_id == funnel_id)
            .order_by(CrmFunnelStatus.position, CrmFunnelStatus.status_id)
        )
    )


def _response(funnel: CrmFunnel, status_ids: list[int]) -> FunnelResponse:
    return FunnelResponse(id=funnel.id, name=funnel.name, status_ids=status_ids)


def _known_status_ids(db: Session, organization_id: int) -> set[int]:
    return {status.id for status in organization_statuses(db, organization_id)}


def _validate_statuses(
    db: Session, organization_id: int, status_ids: list[int] | None
) -> list[int]:
    try:
        return validate_funnel_status_ids(status_ids, _known_status_ids(db, organization_id))
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None


def _validate_name(value: str | None) -> str:
    try:
        return normalize_funnel_name(value)
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None


def _replace_statuses(db: Session, funnel_id: int, status_ids: list[int]) -> None:
    db.execute(delete(CrmFunnelStatus).where(CrmFunnelStatus.funnel_id == funnel_id))
    db.add_all(
        CrmFunnelStatus(funnel_id=funnel_id, status_id=status_id, position=position)
        for position, status_id in enumerate(status_ids)
    )


@router.get("/funnels", response_model=list[FunnelResponse])
def list_funnels(context: CrmContextDep, db: DbSession) -> list[FunnelResponse]:
    funnels = list(
        db.scalars(
            select(CrmFunnel)
            .where(CrmFunnel.organization_id == context.organization_id)
            .order_by(CrmFunnel.id)
        )
    )
    return [_response(funnel, _funnel_status_ids(db, funnel.id)) for funnel in funnels]


@router.post("/funnels", response_model=FunnelResponse, status_code=201)
def create_funnel(payload: FunnelCreate, context: CrmContextDep, db: DbSession) -> FunnelResponse:
    _require_kind_edit(context, "individual")
    name = _validate_name(payload.name)
    status_ids = _validate_statuses(db, context.organization_id, payload.status_ids)
    if _funnel_name_taken(db, context.organization_id, name_key(name)):
        raise HTTPException(409, FUNNEL_NAME_CONFLICT_DETAIL)
    funnel = CrmFunnel(organization_id=context.organization_id, name=name)
    db.add(funnel)
    try:
        db.flush()
        _replace_statuses(db, funnel.id, status_ids)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, FUNNEL_NAME_CONFLICT_DETAIL) from None
    db.refresh(funnel)
    return _response(funnel, status_ids)


@router.patch("/funnels/{funnel_id}", response_model=FunnelResponse)
def update_funnel(
    funnel_id: FunnelId,
    payload: FunnelUpdate,
    context: CrmContextDep,
    db: DbSession,
) -> FunnelResponse:
    _require_kind_edit(context, "individual")
    funnel = _find_funnel(funnel_id, context, db)
    fields = payload.model_fields_set
    if "name" in fields:
        name = _validate_name(payload.name)
        if _funnel_name_taken(db, context.organization_id, name_key(name), exclude_id=funnel.id):
            raise HTTPException(409, FUNNEL_NAME_CONFLICT_DETAIL)
        funnel.name = name
    status_ids: list[int] | None = None
    if "status_ids" in fields:
        status_ids = _validate_statuses(db, context.organization_id, payload.status_ids)
    if "name" in fields or status_ids is not None:
        if status_ids is not None:
            _replace_statuses(db, funnel.id, status_ids)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, FUNNEL_NAME_CONFLICT_DETAIL) from None
        db.refresh(funnel)
    if status_ids is None:
        status_ids = _funnel_status_ids(db, funnel.id)
    return _response(funnel, status_ids)


@router.delete("/funnels/{funnel_id}", status_code=204)
def delete_funnel(funnel_id: FunnelId, context: CrmContextDep, db: DbSession) -> Response:
    _require_kind_edit(context, "individual")
    funnel = _find_funnel(funnel_id, context, db)
    db.execute(delete(CrmFunnelStatus).where(CrmFunnelStatus.funnel_id == funnel.id))
    db.delete(funnel)
    db.commit()
    return Response(status_code=204)
