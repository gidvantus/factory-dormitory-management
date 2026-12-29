"""Точка входа FastAPI отдельного сервиса CRM.

Всё API лежит под префиксом `/api` — те же пути, что обслуживает шлюз
основного API. Наружу сервис не публикуется: в сеть compose к нему ходит
только основной `api` с подписанным служебным контекстом.
"""

from fastapi import FastAPI

from app.api import cards, health
from app.config import get_settings

API_PREFIX = "/api"


def create_app() -> FastAPI:
    """Собрать приложение: роуты под общим префиксом `/api`."""
    # Настройки проверяются здесь, а не при первом запросе: пустой
    # `CRM_SERVICE_TOKEN` или короткий `CRM_CONTEXT_SECRET` должны ронять старт
    # сервиса с внятным отказом.
    get_settings()
    application = FastAPI(
        title="CRM API",
        version="0.1.0",
        description="Карточки физических и юридических лиц организации.",
    )
    application.include_router(health.router, prefix=API_PREFIX)
    application.include_router(cards.router, prefix=API_PREFIX)
    return application


app = create_app()
