"""Настройки сервиса CRM.

Секреты приходят только из окружения: сервисный токен и секрет подписи
служебного контекста в коде не хранятся. Пустой токен и короткий секрет роняют
старт сервиса, как у кабинета оператора.
"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Минимальная длина секрета подписи контекста: короткий секрет подбирается.
MIN_CONTEXT_SECRET_LENGTH = 16


class Settings(BaseSettings):
    """Конфигурация приложения, собранная из переменных окружения."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Своя база CRM: у сервиса отдельный том и отдельные миграции.
    crm_database_url: str = Field(min_length=1)
    # Сервисный токен шлюза основного API: заголовок `X-CRM-Service-Token`.
    crm_service_token: str = Field(min_length=1)
    # Секрет подписи служебного контекста `X-CRM-Context`.
    crm_context_secret: str = Field(min_length=MIN_CONTEXT_SECRET_LENGTH)
    crm_context_algorithm: str = "HS256"
    crm_context_ttl_seconds: int = 60
    crm_context_issuer: str = "domovoy"
    crm_context_audience: str = "crm"
    # Ключ Fernet для шифрования Client Secret коннекторов интеграций.
    # Пустой или невалидный ключ не роняет старт: ручки коннекторов отвечают
    # 503, а фоновый воркер не запускается.
    crm_connectors_secret_key: str = ""
    # Базовый адрес Avito Job API; на стенде можно подменить на mock-сервер.
    crm_avito_base_url: str = "https://api.avito.ru"
    # Как часто воркер синхронизирует активные коннекторы, секунды.
    crm_connector_sync_interval_seconds: int = 300
    # Период тика фонового воркера, секунды.
    crm_connector_worker_tick_seconds: int = 5
    # Таймаут HTTP-запроса к Avito, секунды.
    crm_connector_http_timeout_seconds: float = 20.0


@lru_cache
def get_settings() -> Settings:
    """Настройки читаются один раз на процесс."""
    return Settings()
