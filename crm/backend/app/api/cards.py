"""CRM-карточки физических и юридических лиц организации."""

from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.crm import CrmCard
from app.schemas.crm import (
    CrmCardCreate,
    CrmCardData,
    CrmCardKind,
    CrmCardResponse,
    CrmCardUpdate,
    CrmCardValidationError,
    validate_card,
    validate_card_update,
)
from app.security import CrmContext, CrmContextDep

SECTION_FORBIDDEN_DETAIL = "Доступ к разделу «CRM» отключён для вашей должности"
CARD_NOT_FOUND_DETAIL = "Карточка не найдена"
KIND_PERMISSION_FIELDS: dict[CrmCardKind, str] = {
    "individual": "crm_individual_enabled",
    "legal_entity": "crm_legal_entity_enabled",
}
KIND_FORBIDDEN_DETAILS: dict[CrmCardKind, str] = {
    "individual": "Доступ к карточкам физических лиц отключён для вашей должности",
    "legal_entity": "Доступ к карточкам юридических лиц отключён для вашей должности",
}
KIND_ORDER: tuple[CrmCardKind, ...] = ("individual", "legal_entity")


def require_any_crm_access(context: CrmContextDep) -> CrmContext:
    """Хотя бы одно право вида обязательно: иначе закрыт весь раздел."""
    if not any(context.permissions[field] for field in KIND_PERMISSION_FIELDS.values()):
        raise HTTPException(403, SECTION_FORBIDDEN_DETAIL)
    return context


def _allowed_kinds(context: CrmContext) -> list[CrmCardKind]:
    return [kind for kind in KIND_ORDER if context.permissions[KIND_PERMISSION_FIELDS[kind]]]


def _require_kind_access(context: CrmContext, kind: CrmCardKind) -> None:
    if not context.permissions[KIND_PERMISSION_FIELDS[kind]]:
        raise HTTPException(403, KIND_FORBIDDEN_DETAILS[kind])


router = APIRouter(
    prefix="/crm/cards",
    tags=["crm"],
    dependencies=[Depends(require_any_crm_access)],
)
DbSession = Annotated[Session, Depends(get_db)]
EntityId = Annotated[int, Path(ge=1, le=2147483647)]


@router.get("", response_model=list[CrmCardResponse])
def list_cards(context: CrmContextDep, db: DbSession) -> list[CrmCardResponse]:
    """Разрешённые виды карточек организации: сначала активные, затем архивные."""
    cards = db.scalars(
        select(CrmCard)
        .where(
            CrmCard.organization_id == context.organization_id,
            CrmCard.kind.in_(_allowed_kinds(context)),
        )
        .order_by(
            CrmCard.is_archived.asc(),
            CrmCard.created_at.desc(),
            CrmCard.id.desc(),
        )
    )
    return [CrmCardResponse.model_validate(card) for card in cards]


@router.post("", response_model=CrmCardResponse, status_code=201)
def create_card(payload: CrmCardCreate, context: CrmContextDep, db: DbSession) -> CrmCard:
    """Создать карточку в организации из контекста; автора и организацию ставит сервер."""
    _require_kind_access(context, payload.kind)
    try:
        data = validate_card(payload)
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None
    card = CrmCard(
        organization_id=context.organization_id,
        created_by_id=context.user_id,
        kind=data.kind,
        name=data.name,
        phone=data.phone,
        email=data.email,
        inn=data.inn,
        is_archived=False,
    )
    db.add(card)
    db.commit()
    db.refresh(card)
    return card


@router.get("/{card_id}", response_model=CrmCardResponse)
def read_card(card_id: EntityId, context: CrmContextDep, db: DbSession) -> CrmCard:
    """Карточка организации из контекста; чужая и несуществующая неразличимы — 404."""
    card = db.scalar(
        select(CrmCard).where(
            CrmCard.id == card_id,
            CrmCard.organization_id == context.organization_id,
        )
    )
    if card is None:
        raise HTTPException(404, CARD_NOT_FOUND_DETAIL)
    _require_kind_access(context, cast(CrmCardKind, card.kind))
    return card


def _card_data(card: CrmCard) -> CrmCardData:
    return CrmCardData(
        kind=cast(CrmCardKind, card.kind),
        name=card.name,
        phone=card.phone,
        email=card.email,
        inn=card.inn,
        is_archived=card.is_archived,
    )


@router.patch("/{card_id}", response_model=CrmCardResponse)
def update_card(
    card_id: EntityId,
    payload: CrmCardUpdate,
    context: CrmContextDep,
    db: DbSession,
) -> CrmCard:
    """Изменить переданные поля карточки и/или архивировать, восстановить её."""
    card = db.scalar(
        select(CrmCard).where(
            CrmCard.id == card_id,
            CrmCard.organization_id == context.organization_id,
        )
    )
    if card is None:
        raise HTTPException(404, CARD_NOT_FOUND_DETAIL)
    _require_kind_access(context, cast(CrmCardKind, card.kind))
    try:
        data = validate_card_update(_card_data(card), payload)
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None
    card.name = data.name
    card.phone = data.phone
    card.email = data.email
    card.inn = data.inn
    card.is_archived = data.is_archived
    db.commit()
    db.refresh(card)
    return card
