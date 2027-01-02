"""Точка входа FastAPI отдельного сервиса CRM.

Всё API лежит под префиксом `/api` — те же пути, что обслуживает шлюз
основного API. Наружу сервис не публикуется: в сеть compose к нему ходит
только основной `api` с подписанным служебным контекстом.

В `lifespan` поднимается фоновый воркер синхронизации коннекторов Avito Job:
только на PostgreSQL и только при заданном ключе шифрования секретов.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from app import connector_sync, crypto
from app.api import cards, connectors, funnels, health, responsible, statuses
from app.config import get_settings

API_PREFIX = "/api"
POSTGRES_PREFIX = "postgresql"

logger = logging.getLogger(__name__)


async def _connector_worker(stop_event: asyncio.Event) -> None:
    """Периодический тик: синхронизировать коннекторы, которым пора."""
    tick = max(1, get_settings().crm_connector_worker_tick_seconds)
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(connector_sync.sync_due_connectors)
        except Exception:
            logger.exception("Не удалось выполнить тик синхронизации коннекторов")
        with suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=tick)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    stop_event = asyncio.Event()
    task: asyncio.Task[None] | None = None
    if settings.crm_database_url.startswith(POSTGRES_PREFIX) and crypto.is_configured():
        task = asyncio.create_task(_connector_worker(stop_event))
    try:
        yield
    finally:
        if task is not None:
            stop_event.set()
            with suppress(asyncio.CancelledError):
                await task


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
        lifespan=lifespan,
    )
    application.include_router(health.router, prefix=API_PREFIX)
    application.include_router(cards.router, prefix=API_PREFIX)
    application.include_router(responsible.router, prefix=API_PREFIX)
    application.include_router(statuses.router, prefix=API_PREFIX)
    application.include_router(funnels.router, prefix=API_PREFIX)
    application.include_router(connectors.router, prefix=API_PREFIX)
    return application


app = create_app()
