"""Дубли карточек персонала для кабинета оператора (#423).

Платформенный контур: ручки открывает сервисный токен `X-Operator-Token`
(`require_operator_service`), cookie основного кабинета их не открывает.
Список и слияние работают по всем организациям сразу; группировка и слияние
всегда остаются внутри организации.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.personnel_merge import (
    CARD_NOT_FOUND_DETAIL,
    CHOOSE_CARDS_DETAIL,
    DUPLICATES_CHANGED_DETAIL,
    list_duplicates,
    merge_duplicates,
)
from app.schemas.platform_personnel import (
    DuplicatesMergeRequest,
    DuplicatesMergeResponse,
    DuplicatesResponse,
)
from app.schemas.user import ErrorResponse
from app.security import INVALID_OPERATOR_TOKEN_DETAIL, require_operator_service

router = APIRouter(
    prefix="/platform/personnel",
    tags=["platform"],
    dependencies=[Depends(require_operator_service)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": INVALID_OPERATOR_TOKEN_DETAIL,
        },
    },
)
DbSession = Annotated[Session, Depends(get_db)]

LIST_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_200_OK: {
        "description": "Обе выборки дублей: по табельному номеру и по ФИО",
    },
}

MERGE_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": CARD_NOT_FOUND_DETAIL,
    },
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": DUPLICATES_CHANGED_DETAIL,
    },
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": CHOOSE_CARDS_DETAIL,
    },
}


@router.get(
    "/duplicates",
    response_model=DuplicatesResponse,
    summary="Дубли карточек персонала",
    responses=LIST_RESPONSES,
)
def read_duplicates(db: DbSession) -> DuplicatesResponse:
    """Группы дублей по табельному номеру и по ФИО по всем организациям."""
    return list_duplicates(db)


@router.post(
    "/duplicates/merge",
    response_model=DuplicatesMergeResponse,
    summary="Объединить дубли карточек персонала",
    responses=MERGE_RESPONSES,
)
def merge_duplicate_cards(
    payload: DuplicatesMergeRequest, db: DbSession
) -> DuplicatesMergeResponse:
    """Перенести ссылки и историю удаляемых карточек на оставляемую."""
    return merge_duplicates(db, payload.keep_id, payload.remove_ids)
