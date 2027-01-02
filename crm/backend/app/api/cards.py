"""CRM-карточки физических и юридических лиц организации."""

from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.crm import CrmCard, CrmEvent, CrmSettings, CrmStatus
from app.schemas.crm import (
    CrmCardCreate,
    CrmCardData,
    CrmCardKind,
    CrmCardResponse,
    CrmCardUpdate,
    CrmCardValidationError,
    normalize_phone_digits,
    validate_card,
    validate_card_update,
)
from app.schemas.settings import (
    CardSettings,
    HistoryEntry,
    Message,
    SettingsResponse,
    default_settings,
    merge_values,
    validate_settings,
)
from app.schemas.statuses import CARD_STATUS_MESSAGE
from app.security import CrmContext, CrmContextDep

SECTION_FORBIDDEN_DETAIL = "Доступ к разделу «CRM» отключён для вашей должности"
CARD_NOT_FOUND_DETAIL = "Карточка не найдена"
PHONE_CONFLICT_DETAIL = "Карточка с этим телефоном уже существует"
KIND_PERMISSION_FIELDS: dict[CrmCardKind, str] = {
    "individual": "crm_individual",
    "legal_entity": "crm_legal_entity",
}
KIND_FORBIDDEN_DETAILS: dict[CrmCardKind, str] = {
    "individual": "Доступ к карточкам физических лиц отключён для вашей должности",
    "legal_entity": "Доступ к карточкам юридических лиц отключён для вашей должности",
}
KIND_EDIT_FORBIDDEN_DETAILS: dict[CrmCardKind, str] = {
    "individual": "Нет права на изменение раздела «CRM — физические лица»",
    "legal_entity": "Нет права на изменение раздела «CRM — юридические лица»",
}
KIND_ORDER: tuple[CrmCardKind, ...] = ("individual", "legal_entity")


def _has_view(context: CrmContext, kind: CrmCardKind) -> bool:
    return context.permissions.get(KIND_PERMISSION_FIELDS[kind]) in ("view", "edit")


def _has_edit(context: CrmContext, kind: CrmCardKind) -> bool:
    return context.permissions.get(KIND_PERMISSION_FIELDS[kind]) == "edit"


def require_any_crm_access(context: CrmContextDep) -> CrmContext:
    """Хотя бы одно право вида (view или edit) обязательно."""
    if not any(_has_view(context, kind) for kind in KIND_ORDER):
        raise HTTPException(403, SECTION_FORBIDDEN_DETAIL)
    return context


def _allowed_kinds(context: CrmContext) -> list[CrmCardKind]:
    return [kind for kind in KIND_ORDER if _has_view(context, kind)]


def _require_kind_access(context: CrmContext, kind: CrmCardKind) -> None:
    if not _has_view(context, kind):
        raise HTTPException(403, KIND_FORBIDDEN_DETAILS[kind])


def _require_kind_edit(context: CrmContext, kind: CrmCardKind) -> None:
    if not _has_view(context, kind):
        raise HTTPException(403, KIND_FORBIDDEN_DETAILS[kind])
    if not _has_edit(context, kind):
        raise HTTPException(403, KIND_EDIT_FORBIDDEN_DETAILS[kind])


router = APIRouter(
    prefix="/crm",
    tags=["crm"],
    dependencies=[Depends(require_any_crm_access)],
)
DbSession = Annotated[Session, Depends(get_db)]
EntityId = Annotated[int, Path(ge=1, le=2147483647)]


def _settings(db: Session, organization_id: int, *, lock: bool = False) -> CardSettings:
    row = db.get(CrmSettings, organization_id, with_for_update=lock)
    if row is None:
        return default_settings()
    return CardSettings.model_validate(row, from_attributes=True)


def _settings_response(settings: CardSettings, context: CrmContext) -> SettingsResponse:
    return SettingsResponse(**settings.model_dump(), author=context.author)


def _responsible_role_id(db: Session, organization_id: int) -> int | None:
    row = db.get(CrmSettings, organization_id)
    return row.responsible_role_id if row is not None else None


def _is_visibility_restricted(context: CrmContext, db: Session) -> bool:
    """Ограничение видимости: роль из настроек и совпадение роли из контекста."""
    if context.role == "owner":
        return False
    role_id = _responsible_role_id(db, context.organization_id)
    return role_id is not None and context.role_id == role_id


@router.get("/settings", response_model=SettingsResponse, response_model_exclude_none=True)
def read_settings(context: CrmContextDep, db: DbSession) -> SettingsResponse:
    return _settings_response(_settings(db, context.organization_id), context)


@router.put("/settings", response_model=SettingsResponse, response_model_exclude_none=True)
def update_settings(
    payload: CardSettings, context: CrmContextDep, db: DbSession
) -> SettingsResponse:
    _require_kind_edit(context, "individual")
    previous = _settings(db, context.organization_id, lock=True)
    conflict = "Настройки уже изменились. Откройте раздел заново."
    if previous.revision != payload.revision:
        raise HTTPException(409, conflict)
    try:
        validate_settings(previous, payload)
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None
    payload.revision += 1
    row = db.get(CrmSettings, context.organization_id)
    if not previous.revision:
        if row is not None and row.revision != 0:
            raise HTTPException(409, conflict)
        if row is None:
            row = CrmSettings(organization_id=context.organization_id)
            db.add(row)
    assert row is not None
    row.revision = payload.revision
    row.fields = [field.model_dump(exclude_none=True) for field in payload.fields]
    row.tile_field_ids = payload.tile_field_ids
    try:
        db.commit()
    except IntegrityError:
        # Два менеджера одновременно впервые сохранили настройки организации.
        db.rollback()
        raise HTTPException(409, conflict) from None
    return _settings_response(payload, context)


def _event(card: CrmCard, context: CrmContext, action: str) -> CrmEvent:
    return CrmEvent(
        card_id=card.id, action=action, created_by_id=context.user_id, author=context.author
    )


def _phone_taken(
    db: Session,
    organization_id: int,
    phone_normalized: str | None,
    *,
    exclude_id: int | None = None,
) -> bool:
    if phone_normalized is None:
        return False
    query = select(CrmCard.id).where(
        CrmCard.organization_id == organization_id,
        CrmCard.kind == "individual",
        CrmCard.phone_normalized == phone_normalized,
    )
    if exclude_id is not None:
        query = query.where(CrmCard.id != exclude_id)
    return db.scalar(query.limit(1)) is not None


def _status_names(db: Session, organization_id: int, status_ids: set[int]) -> dict[int, str]:
    if not status_ids:
        return {}
    rows = db.scalars(
        select(CrmStatus).where(
            CrmStatus.organization_id == organization_id,
            CrmStatus.id.in_(status_ids),
        )
    )
    return {status.id: status.name for status in rows}


def _organization_status(db: Session, context: CrmContext, status_id: int) -> CrmStatus:
    status = db.scalar(
        select(CrmStatus).where(
            CrmStatus.id == status_id,
            CrmStatus.organization_id == context.organization_id,
        )
    )
    if status is None:
        raise HTTPException(422, CARD_STATUS_MESSAGE)
    return status


def _card_response(card: CrmCard, names: dict[int, str]) -> CrmCardResponse:
    response = CrmCardResponse.model_validate(card)
    response.status_name = names.get(card.status_id) if card.status_id is not None else None
    return response


@router.get("/cards", response_model=list[CrmCardResponse])
def list_cards(context: CrmContextDep, db: DbSession) -> list[CrmCardResponse]:
    """Разрешённые виды карточек организации: сначала активные, затем архивные."""
    query = select(CrmCard).where(
        CrmCard.organization_id == context.organization_id,
        CrmCard.kind.in_(_allowed_kinds(context)),
    )
    if _is_visibility_restricted(context, db):
        query = query.where(CrmCard.responsible_user_id == context.user_id)
    cards = list(
        db.scalars(
            query.order_by(
                CrmCard.is_archived.asc(),
                CrmCard.created_at.desc(),
                CrmCard.id.desc(),
            )
        )
    )
    names = _status_names(
        db,
        context.organization_id,
        {card.status_id for card in cards if card.status_id is not None},
    )
    return [_card_response(card, names) for card in cards]


@router.post("/cards", response_model=CrmCardResponse, status_code=201)
def create_card(payload: CrmCardCreate, context: CrmContextDep, db: DbSession) -> CrmCardResponse:
    """Создать карточку в организации из контекста; автора и организацию ставит сервер."""
    _require_kind_edit(context, payload.kind)
    try:
        data = validate_card(payload)
        custom = merge_values({}, payload.custom_values, _settings(db, context.organization_id))
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None
    names: dict[int, str] = {}
    if payload.status_id is not None:
        status = _organization_status(db, context, payload.status_id)
        names[status.id] = status.name
    phone_normalized = normalize_phone_digits(data.phone) if data.kind == "individual" else None
    if _phone_taken(db, context.organization_id, phone_normalized):
        raise HTTPException(409, PHONE_CONFLICT_DETAIL)
    responsible_user_id = data.responsible_user_id
    responsible_name = data.responsible_name
    if responsible_user_id is None and _is_visibility_restricted(context, db):
        responsible_user_id = context.user_id
        responsible_name = context.author
    card = CrmCard(
        organization_id=context.organization_id,
        created_by_id=context.user_id,
        kind=data.kind,
        name=data.name,
        phone=data.phone,
        phone_normalized=phone_normalized,
        email=data.email,
        inn=data.inn,
        status_id=payload.status_id,
        is_archived=False,
        responsible_user_id=responsible_user_id,
        responsible_name=responsible_name,
        custom_values=custom,
    )
    db.add(card)
    try:
        db.flush()
        db.add(_event(card, context, "created"))
        db.commit()
    except IntegrityError:
        # Гонка двух одновременных создания: последний уникальный индекс.
        db.rollback()
        raise HTTPException(409, PHONE_CONFLICT_DETAIL) from None
    db.refresh(card)
    return _card_response(card, names)


@router.get("/cards/{card_id}", response_model=CrmCardResponse)
def read_card(card_id: EntityId, context: CrmContextDep, db: DbSession) -> CrmCardResponse:
    """Карточка организации из контекста; чужая и несуществующая неразличимы — 404."""
    card = _find_card(card_id, context, db)
    names = _status_names(
        db, context.organization_id, {card.status_id} if card.status_id is not None else set()
    )
    return _card_response(card, names)


def _find_card(card_id: int, context: CrmContext, db: Session, *, lock: bool = False) -> CrmCard:
    query = select(CrmCard).where(
        CrmCard.id == card_id,
        CrmCard.organization_id == context.organization_id,
    )
    if _is_visibility_restricted(context, db):
        query = query.where(CrmCard.responsible_user_id == context.user_id)
    card = db.scalar(query.with_for_update() if lock else query)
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
        responsible_user_id=card.responsible_user_id,
        responsible_name=card.responsible_name,
    )


@router.patch("/cards/{card_id}", response_model=CrmCardResponse)
def update_card(
    card_id: EntityId,
    payload: CrmCardUpdate,
    context: CrmContextDep,
    db: DbSession,
) -> CrmCardResponse:
    """Изменить переданные поля карточки и/или архивировать, восстановить её."""
    card = _find_card(card_id, context, db, lock=True)
    _require_kind_edit(context, cast(CrmCardKind, card.kind))
    if payload.revision is not None and payload.revision != card.revision:
        raise HTTPException(409, "Карточка уже изменена. Откройте её заново перед правкой.")
    if card.is_archived and payload.model_fields_set - {"is_archived", "revision"}:
        raise HTTPException(409, "Сначала восстановите карточку из архива")
    settings = _settings(db, context.organization_id)
    try:
        data = validate_card_update(_card_data(card), payload)
        custom = merge_values(card.custom_values, payload.custom_values, settings)
    except CrmCardValidationError as error:
        raise HTTPException(422, str(error)) from None
    requested = payload.model_fields_set
    status_changed = "status_id" in requested
    new_status_id = card.status_id
    referenced = {card.status_id} if card.status_id is not None else set()
    if "status_id" in requested and payload.status_id is not None:
        referenced.add(payload.status_id)
    names = _status_names(db, context.organization_id, referenced)
    if "status_id" in requested:
        if payload.status_id is None:
            new_status_id = None
        else:
            status = _organization_status(db, context, payload.status_id)
            new_status_id = status.id
            names[status.id] = status.name
    phone_normalized = normalize_phone_digits(data.phone) if data.kind == "individual" else None
    if _phone_taken(db, context.organization_id, phone_normalized, exclude_id=card.id):
        raise HTTPException(409, PHONE_CONFLICT_DETAIL)
    before = {
        **card.custom_values,
        "name": card.name,
        "phone": card.phone or "",
        "email": card.email or "",
        "inn": card.inn or "",
    }
    after = {
        **custom,
        "name": data.name,
        "phone": data.phone or "",
        "email": data.email or "",
        "inn": data.inn or "",
    }
    status_changed = status_changed and new_status_id != card.status_id
    responsible_changed = (card.responsible_user_id, card.responsible_name) != (
        data.responsible_user_id,
        data.responsible_name,
    )
    if (
        before == after
        and card.is_archived == data.is_archived
        and not status_changed
        and not responsible_changed
    ):
        return _card_response(card, names)
    for field in settings.fields:
        if before.get(field.id, "") != after.get(field.id, ""):
            event = _event(card, context, "changed")
            event.field = {"id": field.id, "title": field.title, "format": field.format}
            event.before = before.get(field.id, "")
            event.after = after.get(field.id, "")
            db.add(event)
    if before["inn"] != after["inn"]:
        event = _event(card, context, "changed")
        event.field = {"id": "inn", "title": "ИНН", "format": "text"}
        event.before, event.after = before["inn"], after["inn"]
        db.add(event)
    if status_changed:
        event = _event(card, context, "changed")
        event.field = {"id": "status", "title": "Статус", "format": "select"}
        event.before = names.get(card.status_id, "") if card.status_id is not None else ""
        event.after = names.get(new_status_id, "") if new_status_id is not None else ""
        db.add(event)
    if responsible_changed:
        event = _event(card, context, "changed")
        event.field = {"id": "responsible", "title": "Ответственный", "format": "text"}
        event.before = card.responsible_name or ""
        event.after = data.responsible_name or ""
        db.add(event)
    if card.is_archived != data.is_archived:
        db.add(_event(card, context, "archived" if data.is_archived else "restored"))
    card.revision += 1
    card.custom_values = custom
    card.name = data.name
    card.phone = data.phone
    card.phone_normalized = phone_normalized
    card.email = data.email
    card.inn = data.inn
    card.status_id = new_status_id
    card.responsible_user_id = data.responsible_user_id
    card.responsible_name = data.responsible_name
    card.is_archived = data.is_archived
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, PHONE_CONFLICT_DETAIL) from None
    db.refresh(card)
    return _card_response(card, names)


@router.get("/cards/{card_id}/history", response_model_exclude_none=True)
def card_history(card_id: EntityId, context: CrmContextDep, db: DbSession) -> list[HistoryEntry]:
    card = _find_card(card_id, context, db)
    rows = db.scalars(
        select(CrmEvent).where(CrmEvent.card_id == card.id).order_by(CrmEvent.id.desc())
    )
    history = [HistoryEntry.model_validate(row) for row in rows]
    if not history or history[-1].action != "created":
        # Для прежних карточек известны только время создания и идентификатор автора.
        history.append(
            HistoryEntry(
                at=card.created_at,
                action="created",
                author=f"Сотрудник №{card.created_by_id}" if card.created_by_id else "Не указан",
            )
        )
    return history


@router.post("/cards/{card_id}/messages", status_code=201, response_model_exclude_none=True)
def post_message(
    card_id: EntityId,
    payload: Message,
    context: CrmContextDep,
    db: DbSession,
) -> HistoryEntry:
    card = _find_card(card_id, context, db, lock=True)
    _require_kind_edit(context, cast(CrmCardKind, card.kind))
    if card.is_archived:
        raise HTTPException(409, "Сначала восстановите карточку из архива")
    text = payload.text.strip()
    if not text or "\x00" in text:
        raise HTTPException(422, "Введите сообщение")
    event = _event(card, context, "message")
    event.text = text
    db.add(event)
    db.commit()
    db.refresh(event)
    return HistoryEntry.model_validate(event)
