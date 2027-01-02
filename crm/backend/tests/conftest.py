"""Общие фикстуры тестов сервиса CRM.

Тесты герметичны: поднимается SQLite в памяти, настоящая PostgreSQL не нужна.
Служебный контекст собирается тем же форматом, что шлёт основной `api`; cookie
Домового не используется.
"""

import os

# Настройки читаются из окружения до импорта приложения, поэтому переменные
# выставляем здесь — до первых импортов app.*. Жёстко, а не setdefault: на
# стенде те же имена приходят из compose, а тесты проверяют контракт, а не
# настройки конкретного стенда.
os.environ["CRM_DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
os.environ["CRM_SERVICE_TOKEN"] = "unit-test-crm-service-token"
os.environ["CRM_CONTEXT_SECRET"] = "unit-test-crm-context-secret-0123456789"
os.environ["CRM_CONTEXT_ALGORITHM"] = "HS256"
os.environ["CRM_CONTEXT_TTL_SECONDS"] = "60"
os.environ["CRM_CONTEXT_ISSUER"] = "domovoy"
os.environ["CRM_CONTEXT_AUDIENCE"] = "crm"
os.environ["CRM_CONNECTORS_SECRET_KEY"] = "pkcDtiVo8y00986tMT83X5NdVbakSOxX3WZtYhIsqyI="
os.environ["CRM_AVITO_BASE_URL"] = "https://avito.test"
os.environ["CRM_CONNECTOR_HTTP_TIMEOUT_SECONDS"] = "20"
# Тесты окна синхронизации и ошибок рассчитывают на штатные 300 с и тик 5 с:
# на стенде интервал настраиваемый, и тесты не должны зависеть от его .env.
os.environ["CRM_CONNECTOR_SYNC_INTERVAL_SECONDS"] = "300"
os.environ["CRM_CONNECTOR_WORKER_TICK_SECONDS"] = "5"

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.db import get_db
from app.main import app
from app.models import Base

TEST_SERVICE_TOKEN = "unit-test-crm-service-token"
TEST_CONTEXT_SECRET = "unit-test-crm-context-secret-0123456789"
SERVICE_HEADERS = {"X-CRM-Service-Token": TEST_SERVICE_TOKEN}


def make_context(
    *,
    user_id: int = 1,
    organization_id: int = 1,
    role: str = "owner",
    role_id: int | None = None,
    permissions: dict[str, str] | None = None,
    impersonated: bool = False,
    now: datetime | None = None,
    ttl_seconds: int = 60,
    secret: str | None = None,
    issuer: str = "domovoy",
    audience: str = "crm",
    omit: tuple[str, ...] = (),
    overrides: dict[str, object] | None = None,
) -> str:
    """Собрать `X-CRM-Context` тем же форматом, что выпускает основной `api`."""
    settings = get_settings()
    moment = now or datetime.now(UTC)
    payload: dict[str, object] = {
        "iss": issuer,
        "aud": audience,
        "sub": str(user_id),
        "org_id": organization_id,
        "role": role,
        "role_id": role_id,
        "permissions": (
            permissions
            if permissions is not None
            else {"crm_individual": "edit", "crm_legal_entity": "edit"}
        ),
        "impersonated": impersonated,
        "iat": moment,
        "exp": moment + timedelta(seconds=ttl_seconds),
    }
    if overrides:
        payload.update(overrides)
    for claim in omit:
        payload.pop(claim, None)
    return jwt.encode(
        payload,
        secret or settings.crm_context_secret,
        algorithm=settings.crm_context_algorithm,
    )


def make_headers(
    *,
    service_token: str = TEST_SERVICE_TOKEN,
    **context_kwargs: Any,
) -> dict[str, str]:
    """Заголовки служебного контура: токен и подписанный контекст."""
    return {
        "X-CRM-Service-Token": service_token,
        "X-CRM-Context": make_context(**context_kwargs),
    }


@pytest.fixture
def settings_cache() -> Iterator[None]:
    """Сбросить кэш настроек до и после теста."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def db_engine() -> Iterator[Engine]:
    """Свежая схема на каждый тест: тесты не делят состояние."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture
def db_session(db_engine: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db_session: Session) -> Iterator[TestClient]:
    """Клиент API с подменённой базой."""

    def override_get_db() -> Iterator[Session]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
