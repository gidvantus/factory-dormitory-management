"""Точка входа FastAPI."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network
from typing import Annotated, Any
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import ClientDisconnect

from app import audit, dormitory_history, metrics, push_events, sql_diagnostics
from app import db as db_module
from app.api import (
    access_rights,
    activation,
    arrival_plans,
    auth,
    billing,
    cell_fill,
    crm_gateway,
    custom_tabs,
    dashboard,
    dashboard_blocks,
    documents,
    dormitories,
    dormitory_settings,
    dormitory_templates,
    health,
    hostels,
    inflow,
    notification_rules,
    organization,
    outflow,
    payments,
    personnel,
    personnel_builder,
    personnel_card_columns,
    platform_announcements,
    platform_company,
    platform_invoices,
    platform_journal,
    platform_organizations,
    platform_personnel,
    platform_solutions,
    platform_subscription,
    platform_tariffs,
    platform_users,
    push,
    recovery,
    report_readiness,
    report_templates,
    reports,
    residents,
    sections,
    solutions,
    statistics_reports,
    tab_catalog,
    table_columns,
    table_exchange,
    table_views,
    tariffs,
    telegram,
    trial,
    users,
)
from app.api import (
    dormitory_history as dormitory_history_api,
)

# Роутер журнала импортируется отдельной строкой: имя `audit` в этом файле уже
# занято модулем записи журнала (`app.audit`), и плоский импорт из `app.api`
# подменил бы его.
from app.api.audit import router as journal_router
from app.config import get_settings
from app.db import engine, get_db
from app.file_access import can_read, content_type_for, normalize_key
from app.personnel_import_queue import process_personnel_import_queue
from app.schemas.user import ErrorResponse
from app.section_permissions import require_section_access
from app.security import OptionalUser
from app.storage import StorageNotFoundError, log_storage_mode, storage
from app.table_import_queue import cancel_unfinished_imports, process_import_queue

API_PREFIX = "/api"

# Логи приложения видны в контейнере `api`. Uvicorn поднимает только свои
# логгеры (`uvicorn`, `uvicorn.error`, `uvicorn.access`), а корневой оставляет на
# WARNING — поэтому INFO самого проекта (режим файлового хранилища при импорте
# `app.storage`, сохранённые объекты S3, письма) в лог не попадал вовсе. Так же
# поступает бот (`app.bot.main`). `basicConfig` ничего не делает, если корневой
# логгер уже настроен, поэтому чужая конфигурация не ломается.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# Ключ хранилища в URL приходит без префикса `uploads/`:
# `/uploads/2026-10-29/<uuid>.xlsx`. Тексты отказов — часть контракта с
# клиентом: фронт их не показывает и не переписывает (отказ скачивания рисует
# браузер), но тестировщик сверяет их дословно.
UPLOAD_NOT_FOUND_DETAIL = "Файл не найден"
UPLOAD_FORBIDDEN_DETAIL = "Нет доступа к файлу"

# Описание отказов раздачи файлов для `responses=`: они и есть контракт.
UPLOAD_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_200_OK: {"description": "Байты файла, `Content-Type` по расширению"},
    status.HTTP_403_FORBIDDEN: {"model": ErrorResponse, "description": UPLOAD_FORBIDDEN_DETAIL},
    status.HTTP_404_NOT_FOUND: {"model": ErrorResponse, "description": UPLOAD_NOT_FOUND_DETAIL},
}

# Методы, у которых бывает тело. `DELETE` в этом списке нет: тела у удалений
# в этом API не бывает, а лишнее чтение потока запроса ни к чему.
BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})
# Тело сохраняется только у JSON. У `multipart/form-data` (импорт «Мест» до
# 20 МБ) тело не читается вовсе: иначе файл материализуется в памяти целиком
# ради одной строки журнала.
JSON_CONTENT_TYPE = "application/json"

# Длина колонки `ip`: больше не бывает ни у IPv4, ни у IPv6.
IP_LIMIT = 45

# Падение ручки клиент видит как 500 от сервера: этот код и попадает в журнал.
UNHANDLED_ERROR_STATUS = 500

# Клиент закрыл соединение, не дождавшись ответа (код nginx `499`). Отправлять
# ответ некому, но для метрик и лога это не падение сервера, а оборванный запрос.
CLIENT_CLOSED_REQUEST_STATUS = 499


async def read_request_body(request: Request) -> Any | None:
    """Тело запроса для журнала: только JSON и только в пределах лимита чтения.

    Тело читается до вызова ручки: поток запроса одноразовый. Middleware
    кэширует прочитанное, поэтому ручка получает своё тело как обычно.

    Запрос без `content-length` не читается вовсе: длину тела знает только
    клиент, а читать вслепую — это тот же импорт на 20 МБ в памяти.
    """
    if request.method not in BODY_METHODS:
        return None
    if request.url.path.rstrip("/").startswith(f"{API_PREFIX}/personnel/builder"):
        # В ячейках произвольные названия полей; журнал хранит действие без их содержимого.
        return None
    if not request.headers.get("content-type", "").startswith(JSON_CONTENT_TYPE):
        return None
    declared = request.headers.get("content-length")
    if declared is None or not declared.isdigit():
        return None
    if int(declared) > get_settings().audit_body_read_limit_bytes:
        return None
    try:
        body = await request.body()
    except ClientDisconnect:
        # Клиент оборвал соединение, не дослав тело: журналировать нечего, а
        # ответ всё равно отправлять некому.
        return None
    if not body:
        return None
    try:
        return json.loads(body)
    except ValueError:
        # Битое тело — это 400 от FastAPI: разбирать в журнале нечего.
        return None


IPAddress = IPv4Address | IPv6Address
IPNetwork = IPv4Network | IPv6Network

# Доверенные сети прокси разбираются из настроек с кэшем по самому значению:
# правка `.env` даёт новую строку и новый разбор, а опечатка предупреждает в лог
# один раз, а не на каждый запрос.


@lru_cache(maxsize=8)
def _parse_trusted_networks(value: str) -> tuple[IPNetwork, ...]:
    """Разобрать список сетей прокси; некорректный элемент пропускается.

    Опечатка в настройке не должна ронять каждый запрос: сеть, которую не удалось
    разобрать, просто не считается доверенной, и в журнал пишется предупреждение.
    """
    networks: list[IPNetwork] = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ip_network(item, strict=False))
        except ValueError:
            logging.getLogger(__name__).warning(
                "TRUSTED_PROXY_NETWORKS: %r — не адрес и не сеть, пропущено", item
            )
    return tuple(networks)


def _trusted_proxies() -> tuple[IPNetwork, ...]:
    """Доверенные сети прокси из текущих настроек."""
    return _parse_trusted_networks(get_settings().trusted_proxy_networks)


def _as_ip(value: str) -> IPAddress | None:
    """Адрес как объект `ipaddress`; всё, что не адрес, — `None`."""
    try:
        return ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted_proxy(value: str, trusted: tuple[IPNetwork, ...]) -> bool:
    """Пришёл ли адрес от доверенного прокси (неопознанное доверенным не считается)."""
    address = _as_ip(value)
    if address is None:
        return False
    return any(address in network for network in trusted)


def _forwarded_hops(request: Request) -> list[str]:
    """Цепочка `X-Forwarded-For` по порядку: от клиента (левый) к прокси (правый)."""
    chain = request.headers.get("x-forwarded-for", "")
    return [hop.strip() for hop in chain.split(",") if hop.strip()]


def _clip(value: str | None) -> str | None:
    """Обрезка до длины колонки: длинное значение задаёт клиент, а не мы."""
    if not value:
        return None
    return value[:IP_LIMIT]


def client_ip(request: Request) -> str | None:
    """IP клиента: ближайший справа адрес `X-Forwarded-For` вне доверенных сетей.

    Заголовки задаёт клиент, поэтому вера им выдаётся только за прокси: если
    непосредственный сосед (`request.client`) не входит в `TRUSTED_PROXY_NETWORKS`,
    адрес берётся из соединения, а заголовки игнорируются. За прокси цепочка
    читается с конца — каждый прокси дописывает в неё адрес того, кто к нему
    пришёл, поэтому первый справа адрес вне доверенной сети и есть клиент, а всё,
    что левее, прислал сам клиент и верить этому нельзя.

    `X-Real-IP` не читается вовсе. Пока прокси его перезаписывал, он равнялся
    `X-Forwarded-For`; после TLS-слоя (#105) caddy его не выставляет, nginx не
    трогает, и единственным автором заголовка остаётся сам запрос — приоритет
    этого заголовка давал любому клиенту подменить свой адрес в журнале аудита.
    """
    peer = request.client.host if request.client is not None else None
    trusted = _trusted_proxies()
    if peer is not None and not _is_trusted_proxy(peer, trusted):
        # Прямое подключение: заголовкам здесь верить некому.
        return _clip(peer)
    hops = [hop for hop in _forwarded_hops(request) if _as_ip(hop) is not None]
    for hop in reversed(hops):
        if not _is_trusted_proxy(hop, trusted):
            return _clip(hop)
    # Вся цепочка — доверенные прокси: ближе к клиенту самый дальний адрес.
    return _clip(hops[0]) if hops else _clip(peer)


def client_user_agent(request: Request) -> str | None:
    """`User-Agent` обрезается до настроенного потолка: его длину задаёт клиент."""
    value = request.headers.get("user-agent", "")
    return value[: get_settings().audit_user_agent_limit] or None


@asynccontextmanager
async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
    """На старте — месячные партиции журнала.

    Месяц без партиции означает потерянную запись журнала, а с fail-closed —
    ещё и отказ write-ручек. Поэтому партиции готовятся до первого запроса.

    Подготовка идемпотентна и делается один раз на процесс: повторный подъём
    приложения тем же процессом (а в тестах — каждый `TestClient`) не гоняет
    `CREATE TABLE IF NOT EXISTS` по тринадцати партициям заново.

    Здесь же пишется режим файлового хранилища: при импорте модуля `app.storage`
    это было бы раньше настройки логирования, и строка терялась бы.
    """
    log_storage_mode()
    if audit.month_guard():
        audit.refresh_audit_storage()
    # Воркеры поднимаются только на PostgreSQL. Проверяем и движок приложения,
    # и фабрику сессий, которой воркеры пользуются: тесты подменяют
    # `db.SessionLocal` на SQLite, а `main.engine` остаётся движком из
    # `DATABASE_URL`, и воркер в чужом потоке читал бы базу теста (#429, Б1).
    if engine.dialect.name != "postgresql" or db_module.session_dialect_name() != "postgresql":
        yield
        return
    stop = asyncio.Event()
    # Импорт таблиц общежитий отключён (#350): незавершённые задания прошлых
    # выкладок отменяются, таблица заданий остаётся историей.
    cancel_unfinished_imports()
    import_worker = asyncio.create_task(process_import_queue(stop))
    personnel_worker = asyncio.create_task(process_personnel_import_queue(stop))
    # Браузерные пуши: ежедневные события и отправка очереди доставок.
    push_worker = asyncio.create_task(push_events.process_push_worker(stop))
    try:
        yield
    finally:
        stop.set()
        await import_worker
        await personnel_worker
        await push_worker


def create_app() -> FastAPI:
    """Приложение без CORS: фронт ходит на свой же origin, `/api` проксирует nginx."""
    application = FastAPI(
        title="CRM Dormitory API",
        version="0.1.0",
        description="Регистрация, вход и личный кабинет.",
        lifespan=lifespan,
    )

    @application.exception_handler(audit.AuditWriteError)
    async def audit_write_failed(_request: Request, error: audit.AuditWriteError) -> JSONResponse:
        """Журнал недоступен — действие не выполнено.

        503, а не 500: дело не в данных клиента, и запрос имеет смысл повторить.
        Текст уходит в `detail` — фронт показывает `detail` пользователю.
        """
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(error)},
        )

    @application.middleware("http")
    async def audit_middleware(request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Собрать контекст запроса; строку журнала пишут коммит и конец запроса.

        Общий перехват здесь, а не в 86 ручках: ручки о журнале не знают и
        меняться не должны.

        Контекст создаётся до `call_next` и убирается после: всё, что успело
        закоммититься внутри обработки, кладёт свою строку журнала в тот же
        коммит (слушатель в `app.audit`), а если коммита не было — строка
        дописывается здесь, уже после ответа, с настоящим `status`.
        """
        settings = get_settings()
        if not settings.audit_enabled or organization.is_presence_heartbeat(
            request.url.path, request.method
        ):
            try:
                return await call_next(request)
            except ClientDisconnect:
                # Ответ всё равно некому отдать; не даём обрыву клиента стать
                # `500` и шумным traceback в логе (см. ветку ниже).
                return Response(status_code=CLIENT_CLOSED_REQUEST_STATUS)
        # Смену месяца замечает первый запрос после неё: планировщика в задаче нет.
        if audit.month_guard():
            audit.refresh_audit_storage()

        body = await read_request_body(request)
        context = audit.AuditContext(
            request_id=str(uuid4()),
            method=request.method,
            scope=request.scope,
            ip=client_ip(request),
            user_agent=client_user_agent(request),
            request_body=(
                None
                if body is None
                else audit.truncate(
                    audit.mask(
                        audit.redact(body),
                        crm_name=request.url.path.startswith(audit.CRM_PATH_PREFIX),
                    ),
                    settings.audit_body_limit_bytes,
                )
            ),
            started=time.perf_counter(),
            # Маршрут хранит путь без префикса включения: он нужен журналу, чтобы
            # собрать шаблон целиком (`/api/dormitories/{dormitory_id}`).
            prefix=API_PREFIX,
        )
        token = audit.start_context(context)
        try:
            response = await call_next(request)
        except ClientDisconnect:
            # Клиент ушёл, не дождавшись ответа: действие не выполнялось, и
            # строки журнала нет. Ответ уйдёт в закрытое соединение.
            audit.finish_context(token)
            return Response(status_code=CLIENT_CLOSED_REQUEST_STATUS)
        except Exception:
            # Ответа нет: наружу это станет 500 от сервера. Пишем строку, чтобы
            # падение ручки тоже было видно в журнале, и отдаём исключение дальше.
            audit.finish_context(token)
            audit.write_best_effort(context, status=UNHANDLED_ERROR_STATUS)
            raise
        audit.finish_context(token)
        audit.write_best_effort(context, status=response.status_code)
        return response

    @application.middleware("http")
    async def history_middleware(request: Request, call_next: RequestResponseEndpoint) -> Response:
        token = dormitory_history.request_context.set(
            dormitory_history.HistoryRequest(method=request.method)
        )
        try:
            return await call_next(request)
        finally:
            dormitory_history.request_context.reset(token)

    # Диагностика SQL (#231): сколько времени запроса ушло в базу. Контекст
    # ставится до `call_next`, поэтому его наследует threadpool синхронных ручек,
    # а слушатели SQLAlchemy (`app.sql_diagnostics`) дописывают счётчик и время в
    # общий изменяемый объект. Ставится до метрик, то есть оказывается внутри
    # них: скрейп `/metrics` исключён в самом middleware диагностики.
    application.middleware("http")(sql_diagnostics.middleware)

    # Метрики Prometheus — самый внешний middleware: в Starlette последний
    # добавленный оказывается внешним, поэтому он видит ответ таким, каким его
    # отдала ручка, и считает каждый запрос, включая падения и отказы 4xx/5xx.
    # От журнала метрики не зависят: `AUDIT_ENABLED=false` их не выключает.
    application.middleware("http")(metrics.middleware)

    application.include_router(health.router, prefix=API_PREFIX)
    application.include_router(auth.router, prefix=API_PREFIX)
    application.include_router(activation.router, prefix=API_PREFIX)
    application.include_router(recovery.router, prefix=API_PREFIX)
    application.include_router(users.router, prefix=API_PREFIX)
    application.include_router(
        organization.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        access_rights.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    # Платформенный контур кабинета оператора: отдельный префикс и отдельный
    # сервисный токен, cookie основного кабинета его не открывает.
    application.include_router(platform_organizations.router, prefix=API_PREFIX)
    # Пользователи платформы — второй раздел того же контура: тот же заголовок
    # `X-Operator-Token` и та же зависимость на роутере.
    application.include_router(platform_users.router, prefix=API_PREFIX)
    # Баннеры-объявления платформы: чтение по сессии пользователя (`crm_session`),
    # публикация и снятие — тому же пользователю с проверкой роли администратора
    # или владельца (`require_platform_operator`). Разные ручки — разные зависимости,
    # поэтому роутер подключается отдельно, без зависимости на всём роутере.
    application.include_router(platform_announcements.router, prefix=API_PREFIX)
    # Счета платформы — третий раздел того же контура: тот же заголовок
    # `X-Operator-Token` и та же зависимость на роутере. Именно здесь оператор
    # вносит оплату: в кабинете клиента кнопки «Оплатить» нет намеренно (#120).
    application.include_router(platform_invoices.router, prefix=API_PREFIX)
    # Журнал действий всех организаций - сервисный токен, как у соседних platform_*:
    # читает ту же ленту, что и клиентский журнал, без условия по организации.
    application.include_router(platform_journal.router, prefix=API_PREFIX)
    # Тарифы платформы — четвёртый раздел того же контура: весь прайс, правка
    # полей и снятие с продажи. Тот же заголовок `X-Operator-Token` и та же
    # зависимость на роутере.
    application.include_router(platform_tariffs.router, prefix=API_PREFIX)
    # Каталог решений — шестой раздел того же контура: все строки магазина
    # улучшений, правка полей и снятие с продажи (#188). Тот же заголовок
    # `X-Operator-Token` и та же зависимость на роутере. Публичный каталог
    # (`/api/solutions`) остаётся клиентским и не меняется.
    application.include_router(platform_solutions.router, prefix=API_PREFIX)
    # Тариф и расширения организации — седьмой раздел того же контура: записанные
    # слоты подписки, правка срока и снятие активности тарифа и права (#189). Тот
    # же заголовок `X-Operator-Token` и та же зависимость на роутере.
    application.include_router(platform_subscription.router, prefix=API_PREFIX)
    # Реквизиты поставщика — пятый раздел того же контура: печатные формы счёта и
    # акта берут из них блок «Поставщик» и строку про НДС. Тот же заголовок
    # `X-Operator-Token` и та же зависимость на роутере.
    application.include_router(platform_company.router, prefix=API_PREFIX)
    # Дубли карточек персонала (#423): список групп и объединение карточек в
    # одну. Тот же сервисный токен и та же зависимость на роутере.
    application.include_router(platform_personnel.router, prefix=API_PREFIX)
    application.include_router(journal_router, prefix=API_PREFIX)
    application.include_router(
        dashboard.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        dashboard_blocks.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        report_readiness.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        hostels.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        inflow.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        outflow.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        payments.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        personnel.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        personnel_builder.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        personnel_card_columns.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_section_access)],
    )
    application.include_router(
        arrival_plans.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        residents.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        dormitories.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        reports.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        report_templates.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        table_columns.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        table_views.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        table_exchange.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        cell_fill.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    # Раздел CRM живёт в отдельном сервисе `crm-api`: основной `api` — его шлюз
    # и единственная проверка сессии, организации, подписки и прав раздела.
    application.include_router(
        crm_gateway.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        custom_tabs.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        dormitory_history_api.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_section_access)],
    )
    application.include_router(
        sections.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        statistics_reports.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        tab_catalog.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        dormitory_settings.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        dormitory_templates.router,
        prefix=API_PREFIX,
        dependencies=[Depends(require_section_access)],
    )
    application.include_router(tariffs.router, prefix=API_PREFIX)
    application.include_router(
        solutions.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(
        billing.router, prefix=API_PREFIX, dependencies=[Depends(require_section_access)]
    )
    application.include_router(trial.router, prefix=API_PREFIX)
    application.include_router(documents.router, prefix=API_PREFIX)
    application.include_router(telegram.router, prefix=API_PREFIX)
    application.include_router(notification_rules.router, prefix=API_PREFIX)
    application.include_router(push.router, prefix=API_PREFIX)

    # -----------------------------------------------------------------------
    # Метрики Prometheus: `/metrics` живёт ВНЕ `/api` и вне публичной схемы.
    # Это служебный вход для Prometheus, который ходит по адресу `api:8000`
    # внутри сети compose. nginx фронта проксирует только `/api/`, поэтому
    # наружу путь не публикуется. `include_in_schema=False` держит его и в
    # `/openapi.json`: клиентский контракт метриками не расширяется.
    #
    # Ни `tags`, ни `summary`, ни `response_class` у маршрута нет намеренно:
    # схему он не печатает, а ответ — готовый `Response` из `app.metrics`,
    # поэтому эти поля не читает никто.
    # -----------------------------------------------------------------------
    @application.get("/metrics", include_in_schema=False)
    def get_metrics() -> Response:
        """Отдать метрики в текстовом формате Prometheus (`text/plain; version=0.0.4`)."""
        return metrics.exposition()

    # -----------------------------------------------------------------------
    # Раздача загруженных файлов: `/uploads/<ключ>` читается через единый
    # механизм хранения (`app.storage`) — из S3 с префиксом среды либо с
    # локального диска. Ключ — без префикса `uploads/` (например
    # `2026-10-29/<uuid>.xlsx`). nginx проксирует `/uploads/` на этот адрес,
    # поэтому ссылка из SPA открывается тем же origin, что и сама страница.
    #
    # Маршрут живёт ВНЕ `/api` намеренно: это ссылка на файл, её открывает
    # браузер, и cookie сессии (`crm_session`, `path=/`) уходит сама.
    #
    # Доступ проверяется по умолчанию ЗАКРЫТО (`app/file_access.can_read`).
    # Аноним на закрытый файл получает 404 — само существование файла не
    # подтверждается; вошедший без прав — 403. Пустой ключ, ключ с `..` и
    # отсутствующий в хранилище объект дают тот же 404.
    # -----------------------------------------------------------------------
    @application.get(
        "/uploads/{key:path}",
        tags=["files"],
        response_class=Response,
        summary="Скачать загруженный файл",
        responses=UPLOAD_RESPONSES,
    )
    def get_upload(
        key: str,
        user: OptionalUser,
        db: Annotated[Session, Depends(get_db)],
    ) -> Response:
        """Отдать файл из хранилища. Право чтения считает `app.file_access`."""
        storage_key = normalize_key(key)
        if storage_key is None or user is None:
            # Аноним не узнаёт, существует ли файл: для него всё — 404.
            raise HTTPException(status.HTTP_404_NOT_FOUND, UPLOAD_NOT_FOUND_DETAIL)
        if not can_read(db, storage_key, user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, UPLOAD_FORBIDDEN_DETAIL)
        try:
            data = storage.read_bytes(storage_key)
        except StorageNotFoundError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, UPLOAD_NOT_FOUND_DETAIL) from None
        content_type = content_type_for(storage_key)
        return Response(
            content=data,
            media_type=content_type,
            headers={
                # Загруженный файл — документ: при открытии по прямой ссылке он
                # не должен исполнить скрипт на нашем origin. `nosniff` и
                # песочница это запрещают.
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                # Файл закрытый: копия не должна пережить отзыв доступа ни в
                # браузере, ни в общем прокси.
                "Cache-Control": "private, no-store",
            },
        )

    return application


app = create_app()
