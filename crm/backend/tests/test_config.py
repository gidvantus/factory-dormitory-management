"""Настройки: без секретов сервис не стартует.

`_env_file=None` — тесты не зависят от `.env` в рабочем каталоге: значения
приходят только из окружения, выставленного `conftest.py` и `monkeypatch`.
"""

import pytest
from pydantic import ValidationError

from app.config import Settings, get_settings
from app.main import create_app


@pytest.mark.parametrize(
    "variable",
    ["CRM_DATABASE_URL", "CRM_SERVICE_TOKEN", "CRM_CONTEXT_SECRET"],
)
def test_empty_variable_stops_startup(monkeypatch: pytest.MonkeyPatch, variable: str) -> None:
    """Пустое значение в `.env` — ошибка конфигурации, а не старт без секрета."""
    monkeypatch.setenv(variable, "")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_short_context_secret_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Секрет короче 16 символов подбирается, поэтому тоже роняет старт."""
    monkeypatch.setenv("CRM_CONTEXT_SECRET", "too-short")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_app_does_not_start_with_empty_service_token(
    monkeypatch: pytest.MonkeyPatch, settings_cache: None
) -> None:
    """Сборка приложения падает, а не поднимает сервис с пустым токеном."""
    monkeypatch.setenv("CRM_SERVICE_TOKEN", "")
    get_settings.cache_clear()

    with pytest.raises(ValidationError):
        create_app()


def test_defaults_describe_context_format() -> None:
    """Умолчания, на которые опирается контракт контекста."""
    settings = Settings(_env_file=None)

    assert settings.crm_context_algorithm == "HS256"
    assert settings.crm_context_ttl_seconds == 60
    assert settings.crm_context_issuer == "domovoy"
    assert settings.crm_context_audience == "crm"
