"""Дубли персонала операторки: кабинет — тонкий прокси к основному API (#423).

Данных кабинет не хранит: список групп и слияние карточек идут в основной API
по внутренней сети с сервисным токеном `X-Operator-Token`. Здесь только
сессия кабинета, запрос наверх и перевод отказов: `404/409/422` приходят из
основного API тем же кодом и тем же `detail`.
"""

from fastapi import APIRouter, status

from app.main_api import (
    GATEWAY_RESPONSES,
    UNAUTHORIZED_RESPONSES,
    MainApiClient,
    call,
)
from app.schemas import (
    ErrorResponse,
    PersonnelDuplicatesMergeRequest,
    PersonnelDuplicatesMergeResponse,
    PersonnelDuplicatesResponse,
)
from app.security import CurrentOperator

router = APIRouter(prefix="/personnel-duplicates", tags=["personnel-duplicates"])

MAIN_API_DUPLICATES_PATH = "/api/platform/personnel/duplicates"

LIST_RESPONSES: dict[int | str, dict[str, object]] = {
    **UNAUTHORIZED_RESPONSES,
    **GATEWAY_RESPONSES,
}

MERGE_RESPONSES: dict[int | str, dict[str, object]] = {
    **UNAUTHORIZED_RESPONSES,
    **GATEWAY_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": "Карточка сотрудника не найдена",
    },
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": "Состав дублей изменился. Обновите страницу",
    },
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": "Выберите карточку для сохранения и карточки для объединения",
    },
}


@router.get(
    "",
    response_model=PersonnelDuplicatesResponse,
    summary="Дубли персонала",
    responses=LIST_RESPONSES,
)
def list_personnel_duplicates(
    _operator: CurrentOperator,
    client: MainApiClient,
) -> PersonnelDuplicatesResponse:
    """Обе выборки дублей из основного API: без фильтров и параметров."""
    response = call(client, "GET", MAIN_API_DUPLICATES_PATH)
    return PersonnelDuplicatesResponse.model_validate(response.json())


@router.post(
    "/merge",
    response_model=PersonnelDuplicatesMergeResponse,
    summary="Объединить дубли карточек персонала",
    responses=MERGE_RESPONSES,
)
def merge_personnel_duplicates(
    payload: PersonnelDuplicatesMergeRequest,
    _operator: CurrentOperator,
    client: MainApiClient,
) -> PersonnelDuplicatesMergeResponse:
    """Передать слияние в основной API и вернуть его ответ дословно.

    Тело уходит только присланным (лишние поля тоже — их разбирает основной
    API своим `422`). Текст отказа не переписывается: фронтенд показывает
    `detail` как есть.
    """
    response = call(
        client,
        "POST",
        f"{MAIN_API_DUPLICATES_PATH}/merge",
        json=payload.forwarded(),
    )
    return PersonnelDuplicatesMergeResponse.model_validate(response.json())
