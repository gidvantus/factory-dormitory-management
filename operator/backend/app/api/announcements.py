"""Объявления платформы: кабинет оператора — тонкий прокси к основному API.

Данных кабинет не хранит: список, создание и снятие с публикации идут в
основной API по внутренней сети (`http://api:8000`) с сервисным токеном в
заголовке `X-Operator-Token`. Здесь только HTTP: сессия кабинета, запрос наверх
и перевод отказов. Отказы не переписываются — текст `detail` приходит из
основного API дословно.
"""

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.main_api import (
    GATEWAY_RESPONSES,
    UNAUTHORIZED_RESPONSES,
    MainApiClient,
    call,
)
from app.schemas import (
    ErrorResponse,
    PlatformAnnouncement,
    PlatformAnnouncementCreate,
    PlatformAnnouncementPage,
    PlatformAnnouncementUpdate,
)
from app.security import CurrentOperator

router = APIRouter(prefix="/announcements", tags=["announcements"])

MAIN_API_ANNOUNCEMENTS_PATH = "/api/platform/announcements"

DEFAULT_LIMIT = 50
MAX_LIMIT = 100

LIST_RESPONSES: dict[int | str, dict[str, object]] = {
    **UNAUTHORIZED_RESPONSES,
    **GATEWAY_RESPONSES,
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": "`limit` вне 1..100 или `offset` меньше нуля",
    },
}

DETAILS_RESPONSES: dict[int | str, dict[str, object]] = {
    **UNAUTHORIZED_RESPONSES,
    **GATEWAY_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": "Объявление не найден",
    },
}

UPDATE_RESPONSES: dict[int | str, dict[str, object]] = {
    **UNAUTHORIZED_RESPONSES,
    **GATEWAY_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": "Объявление не найден",
    },
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": "Пустой заголовок или текст, или лишнее поле",
    },
}

PageLimit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
PageOffset = Annotated[int, Query(ge=0)]


@router.get(
    "",
    response_model=PlatformAnnouncementPage,
    summary="Список объявлений платформы",
    responses=LIST_RESPONSES,
)
def list_announcements(
    _operator: CurrentOperator,
    client: MainApiClient,
    limit: PageLimit = DEFAULT_LIMIT,
    offset: PageOffset = 0,
) -> PlatformAnnouncementPage:
    """Список объявлений из основного API: свежие сверху."""
    response = call(
        client,
        "GET",
        MAIN_API_ANNOUNCEMENTS_PATH,
        params={"limit": limit, "offset": offset},
    )
    return PlatformAnnouncementPage.model_validate(response.json())


@router.post(
    "",
    response_model=PlatformAnnouncement,
    status_code=status.HTTP_201_CREATED,
    summary="Создать объявление платформы",
    responses=UPDATE_RESPONSES,
)
def create_announcement(
    _operator: CurrentOperator,
    client: MainApiClient,
    payload: PlatformAnnouncementCreate,
) -> PlatformAnnouncement:
    """Создать объявление: тело уходит в основной API как есть."""
    response = call(
        client,
        "POST",
        MAIN_API_ANNOUNCEMENTS_PATH,
        json=payload.model_dump(exclude_unset=True),
    )
    return PlatformAnnouncement.model_validate(response.json())


@router.patch(
    "/{announcement_id}",
    response_model=PlatformAnnouncement,
    summary="Обновить или снять с публикации объявление",
    responses=UPDATE_RESPONSES,
)
def update_announcement(
    announcement_id: int,
    _operator: CurrentOperator,
    client: MainApiClient,
    payload: PlatformAnnouncementUpdate,
) -> PlatformAnnouncement:
    """Передать правку в основной API и вернуть то, что он сохранил."""
    response = call(
        client,
        "PATCH",
        f"{MAIN_API_ANNOUNCEMENTS_PATH}/{announcement_id}",
        json=payload.model_dump(exclude_unset=True),
    )
    return PlatformAnnouncement.model_validate(response.json())
