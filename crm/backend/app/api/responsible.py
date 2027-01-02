"""Настройка роли сотрудников, которые могут быть ответственными за лиды."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.cards import _require_kind_edit, require_any_crm_access
from app.db import get_db
from app.models.crm import CrmSettings
from app.schemas.crm import ENTITY_ID_MAX
from app.schemas.responsible import (
    ROLE_REQUIRED_MESSAGE,
    ResponsibleRolePayload,
    ResponsibleRoleResponse,
)
from app.schemas.settings import default_settings
from app.security import CrmContextDep

router = APIRouter(
    prefix="/crm",
    tags=["crm"],
    dependencies=[Depends(require_any_crm_access)],
)
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/responsible-role", response_model=ResponsibleRoleResponse)
def read_responsible_role(context: CrmContextDep, db: DbSession) -> ResponsibleRoleResponse:
    row = db.get(CrmSettings, context.organization_id)
    return ResponsibleRoleResponse(role_id=row.responsible_role_id if row is not None else None)


@router.put("/responsible-role", response_model=ResponsibleRoleResponse)
def save_responsible_role(
    payload: ResponsibleRolePayload, context: CrmContextDep, db: DbSession
) -> ResponsibleRoleResponse:
    _require_kind_edit(context, "individual")
    if payload.role_id is not None and not 1 <= payload.role_id <= ENTITY_ID_MAX:
        raise HTTPException(422, ROLE_REQUIRED_MESSAGE)
    row = db.get(CrmSettings, context.organization_id)
    if row is None:
        base = default_settings()
        row = CrmSettings(
            organization_id=context.organization_id,
            revision=base.revision,
            fields=[field.model_dump(exclude_none=True) for field in base.fields],
            tile_field_ids=base.tile_field_ids,
            responsible_role_id=payload.role_id,
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            # Параллельно создали строку настроек: обновляем уже существующую.
            db.rollback()
            row = db.get(CrmSettings, context.organization_id)
            if row is None:  # pragma: no cover - строка только что была занята уникальным ключом
                raise
            row.responsible_role_id = payload.role_id
            db.commit()
    else:
        row.responsible_role_id = payload.role_id
        db.commit()
    return ResponsibleRoleResponse(role_id=row.responsible_role_id)
