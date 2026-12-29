"""CRM-карточки физических и юридических лиц организации."""

from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.access import SUBSCRIBED_USER_RESPONSES, SubscribedUser
from app.api.organization import Membership
from app.db import get_db
from app.models.crm import CrmCard
from app.role_permissions import permissions_for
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
from app.schemas.user import ErrorResponse

router = APIRouter(
    prefix="/crm/cards",
    tags=["crm"],
    responses={**SUBSCRIBED_USER_RESPONSES},
)
DbSession = Annotated[Session, Depends(get_db)]
EntityId = Annotated[int, Path(ge=1, le=2147483647)]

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
NOT_FOUND_RESPONSES: dict[int | str, dict[str, object]] = {
    404: {"model": ErrorResponse, "description": CARD_NOT_FOUND_DETAIL},
}


def _allowed_kinds(db: Session, role: str) -> list[CrmCardKind]:
    permissions = permissions_for(db, role)
    return [kind for kind in KIND_ORDER if getattr(permissions, KIND_PERMISSION_FIELDS[kind])]


def _require_kind_access(db: Session, role: str, kind: CrmCardKind) -> None:
    permissions = permissions_for(db, role)
    if not getattr(permissions, KIND_PERMISSION_FIELDS[kind]):
        raise HTTPException(403, KIND_FORBIDDEN_DETAILS[kind])


@router.get("", response_model=list[CrmCardResponse])
def list_cards(
    _user: SubscribedUser, membership: Membership, db: DbSession
) -> list[CrmCardResponse]:
    """Разрешённые виды карточек организации: сначала активные, затем архивные."""
    cards = db.scalars(
        select(CrmCard)
        .where(
            CrmCard.organization_id == membership.organization_id,
            CrmCard.kind.in_(_allowed_kinds(db, membership.role)),
        )
        .order_by(
            CrmCard.is_archived.asc(),
            CrmCard.created_at.desc(),
            CrmCard.id.desc(),
        )
    )
    return [CrmCardResponse.model_validate(card) for card in cards]


@router.post(
    "",
    response_model=CrmCardResponse,
    status_code=201,
    responses={422: {"model": ErrorResponse, "description": "Ошибка проверки карточки"}},
)
def create_card(
    payload: CrmCardCreate,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> CrmCard:
    """Создать карточку в организации из сессии; автора и организацию ставит сервер."""
    _require_kind_access(db, membership.role, payload.kind)
    try:
        data = validate_card(payload)
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None
    card = CrmCard(
        organization_id=membership.organization_id,
        created_by_id=user.id,
        kind=data.kind,
        name=data.name,
        phone=data.phone,
        email=data.email,
        inn=data.inn,
    )
    db.add(card)
    db.commit()
    db.refresh(card)
    return card


@router.get("/{card_id}", response_model=CrmCardResponse, responses=NOT_FOUND_RESPONSES)
def read_card(
    card_id: EntityId, _user: SubscribedUser, membership: Membership, db: DbSession
) -> CrmCard:
    """Карточка организации из сессии; чужая и несуществующая неразличимы — 404."""
    card = db.scalar(
        select(CrmCard).where(
            CrmCard.id == card_id,
            CrmCard.organization_id == membership.organization_id,
        )
    )
    if card is None:
        raise HTTPException(404, CARD_NOT_FOUND_DETAIL)
    _require_kind_access(db, membership.role, cast(CrmCardKind, card.kind))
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


@router.patch(
    "/{card_id}",
    response_model=CrmCardResponse,
    responses={
        **NOT_FOUND_RESPONSES,
        422: {"model": ErrorResponse, "description": "Ошибка проверки карточки"},
    },
)
def update_card(
    card_id: EntityId,
    payload: CrmCardUpdate,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> CrmCard:
    """Изменить переданные поля карточки и/или архивировать, восстановить её."""
    card = db.scalar(
        select(CrmCard).where(
            CrmCard.id == card_id,
            CrmCard.organization_id == membership.organization_id,
        )
    )
    if card is None:
        raise HTTPException(404, CARD_NOT_FOUND_DETAIL)
    _require_kind_access(db, membership.role, cast(CrmCardKind, card.kind))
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
