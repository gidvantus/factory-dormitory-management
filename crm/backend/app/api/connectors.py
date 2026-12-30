"""Ручки коннекторов Avito Job: CRUD, проверка и постановка синхронизации."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import avito, connector_sync, crypto
from app.api.cards import require_any_crm_access
from app.db import get_db
from app.models.crm import CrmConnector, CrmConnectorApplication
from app.schemas.connectors import (
    CONNECTOR_DISABLED_DETAIL,
    CONNECTOR_DUPLICATE_DETAIL,
    CONNECTOR_NOT_FOUND_DETAIL,
    CONNECTORS_FORBIDDEN_DETAIL,
    ConnectorCreate,
    ConnectorResponse,
    ConnectorUpdate,
    ConnectorValidationError,
    validate_create,
    validate_update,
)
from app.security import CrmContext, CrmContextDep

AVITO_PROVIDER = "avito"
ADMIN_ROLES = frozenset({"owner", "admin"})


def require_connector_admin(context: CrmContextDep) -> CrmContext:
    if context.role not in ADMIN_ROLES:
        raise HTTPException(403, CONNECTORS_FORBIDDEN_DETAIL)
    return context


AdminContext = Annotated[CrmContext, Depends(require_connector_admin)]
DbSession = Annotated[Session, Depends(get_db)]
EntityId = Annotated[int, Path(ge=1, le=2147483647)]

# `require_any_crm_access` уже проверен зависимостью роутера, роль — этой.
router = APIRouter(
    prefix="/crm/connectors",
    tags=["crm"],
    dependencies=[Depends(require_any_crm_access)],
)


def _ensure_crypto() -> None:
    if not crypto.is_configured():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, crypto.NOT_CONFIGURED_DETAIL)


def _find_connector(connector_id: int, context: CrmContext, db: Session) -> CrmConnector:
    connector = db.scalar(
        select(CrmConnector).where(
            CrmConnector.id == connector_id,
            CrmConnector.organization_id == context.organization_id,
        )
    )
    if connector is None:
        raise HTTPException(404, CONNECTOR_NOT_FOUND_DETAIL)
    return connector


@router.get("", response_model=list[ConnectorResponse])
def list_connectors(context: AdminContext, db: DbSession) -> list[CrmConnector]:
    """Коннекторы своей организации: сначала активные, затем по id."""
    rows = db.scalars(
        select(CrmConnector)
        .where(
            CrmConnector.organization_id == context.organization_id,
            CrmConnector.provider == AVITO_PROVIDER,
        )
        .order_by(CrmConnector.is_active.desc(), CrmConnector.id.asc())
    )
    return list(rows)


@router.post("", response_model=ConnectorResponse, status_code=201)
def create_connector(
    payload: ConnectorCreate, context: AdminContext, db: DbSession
) -> CrmConnector:
    _ensure_crypto()
    try:
        data = validate_create(payload)
    except ConnectorValidationError as error:
        raise HTTPException(422, str(error)) from None
    duplicate = db.scalar(
        select(CrmConnector.id).where(
            CrmConnector.organization_id == context.organization_id,
            CrmConnector.provider == AVITO_PROVIDER,
            CrmConnector.client_id == data.client_id,
        )
    )
    if duplicate is not None:
        raise HTTPException(409, CONNECTOR_DUPLICATE_DETAIL)
    connector = CrmConnector(
        organization_id=context.organization_id,
        provider=AVITO_PROVIDER,
        name=data.name,
        client_id=data.client_id,
        client_secret_encrypted=crypto.encrypt_secret(data.client_secret),
        fetch_limit=data.fetch_limit,
        is_active=data.is_active,
        created_by_id=context.user_id,
    )
    db.add(connector)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, CONNECTOR_DUPLICATE_DETAIL) from None
    db.refresh(connector)
    return connector


@router.patch("/{connector_id}", response_model=ConnectorResponse)
def update_connector(
    connector_id: EntityId, payload: ConnectorUpdate, context: AdminContext, db: DbSession
) -> CrmConnector:
    _ensure_crypto()
    connector = _find_connector(connector_id, context, db)
    try:
        values = validate_update(payload)
    except ConnectorValidationError as error:
        raise HTTPException(422, str(error)) from None
    if "client_id" in values and values["client_id"] != connector.client_id:
        duplicate = db.scalar(
            select(CrmConnector.id).where(
                CrmConnector.organization_id == context.organization_id,
                CrmConnector.provider == AVITO_PROVIDER,
                CrmConnector.client_id == values["client_id"],
                CrmConnector.id != connector.id,
            )
        )
        if duplicate is not None:
            raise HTTPException(409, CONNECTOR_DUPLICATE_DETAIL)
    if "client_secret" in values:
        connector.client_secret_encrypted = crypto.encrypt_secret(values.pop("client_secret"))
    for field, value in values.items():
        setattr(connector, field, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, CONNECTOR_DUPLICATE_DETAIL) from None
    db.refresh(connector)
    return connector


@router.delete("/{connector_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connector(connector_id: EntityId, context: AdminContext, db: DbSession) -> Response:
    connector = _find_connector(connector_id, context, db)
    # Связи откликов коннектора удаляются, карточки остаются.
    db.execute(
        delete(CrmConnectorApplication).where(CrmConnectorApplication.connector_id == connector.id)
    )
    db.delete(connector)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{connector_id}/test")
def test_connector(
    connector_id: EntityId, context: AdminContext, db: DbSession
) -> dict[str, object]:
    _ensure_crypto()
    connector = _find_connector(connector_id, context, db)
    try:
        outcome = connector_sync.check_connector(db, connector)
    except avito.AvitoTimeoutError as error:
        raise HTTPException(422, error.detail) from None
    except avito.AvitoError as error:
        raise HTTPException(422, error.detail) from None
    except crypto.ConnectorCryptoNotConfigured as error:
        raise HTTPException(503, str(error)) from None
    except crypto.ConnectorSecretDecryptError as error:
        raise HTTPException(422, str(error)) from None
    if outcome.imported:
        return {
            "ok": True,
            "imported": 1,
            "card_id": outcome.card_id,
            "detail": connector_sync.DETAIL_IMPORTED,
        }
    if outcome.processed:
        # Отклик у Avito есть, но в карточку не сохранён (например, без телефона).
        return {
            "ok": True,
            "imported": 0,
            "card_id": None,
            "detail": connector_sync.DETAIL_APPLICATION_SKIPPED,
        }
    return {
        "ok": True,
        "imported": 0,
        "card_id": None,
        "detail": connector_sync.DETAIL_NO_APPLICATIONS,
    }


@router.post("/{connector_id}/sync", status_code=status.HTTP_202_ACCEPTED)
def queue_sync(connector_id: EntityId, context: AdminContext, db: DbSession) -> dict[str, bool]:
    connector = _find_connector(connector_id, context, db)
    if not connector.is_active:
        raise HTTPException(409, CONNECTOR_DISABLED_DETAIL)
    connector.sync_requested_at = datetime.now(UTC)
    db.commit()
    return {"queued": True}
