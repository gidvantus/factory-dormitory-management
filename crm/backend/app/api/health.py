"""Проверка живости сервиса.

Ручка открыта без контекста: по ней healthcheck стенда решает, что сервис
поднялся, — поэтому она отвечает даже раньше, чем кто-либо пришёл с токеном.
"""

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health", summary="Сервис отвечает")
def health() -> dict[str, str]:
    """Сервис жив. Тело фиксировано: `{"status": "ok"}`."""
    return {"status": "ok"}
