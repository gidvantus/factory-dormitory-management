"""Клиент Avito Job API: OAuth2 `client_credentials` и отклики.

Токен получается лениво один раз на экземпляр клиента (один запуск
синхронизации или проверки) и переиспользуется. Тексты ошибок — часть
контракта с пользователем: фронт показывает `detail` дословно.
"""

from datetime import date, datetime
from time import monotonic
from typing import Any

import httpx

from app.config import get_settings

TOKEN_DETAIL = "Avito отклонил Client ID или Client Secret"
NETWORK_DETAIL = "Не удалось связаться с Avito"
RATE_LIMIT_DETAIL = "Avito временно ограничил запросы, попробуйте позже"
AVITO_ERROR_DETAIL = "Avito вернул ошибку"
TIMEOUT_DETAIL = "Avito не ответил вовремя"

TOKEN_PATH = "/token"
GET_IDS_PATH = "/job/v1/applications/get_ids"
GET_BY_IDS_PATH = "/job/v1/applications/get_by_ids"
MAX_IDS_PER_REQUEST = 100
AUTH_STATUSES = frozenset({400, 401, 403})


class AvitoError(Exception):
    """Отказ Avito с готовым текстом для пользователя."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class AvitoTimeoutError(AvitoError):
    """Проверка интеграции не уложилась в отведённый бюджет."""


class AvitoRateLimitError(AvitoError):
    """Avito ответил 429: запуск останавливается, но не падает."""


def _error_for_status(status: int, *, auth_statuses: frozenset[int] = AUTH_STATUSES) -> AvitoError:
    if status == 429:
        return AvitoRateLimitError(RATE_LIMIT_DETAIL)
    if status in auth_statuses:
        return AvitoError(TOKEN_DETAIL)
    return AvitoError(AVITO_ERROR_DETAIL)


def parse_datetime(value: Any) -> datetime | None:
    """Разобрать RFC3339-метку Avito; пустое или битое значение — `None`."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


class AvitoClient:
    """Клиент одного запуска: держит токен и общий дедлайн проверки."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        base_url: str | None = None,
        timeout: float | None = None,
        deadline: float | None = None,
    ) -> None:
        settings = get_settings()
        self._client_id = client_id
        self._client_secret = client_secret
        self._base_url = (base_url or settings.crm_avito_base_url).rstrip("/")
        self._timeout = timeout
        self._deadline = deadline
        self._token: str | None = None

    def _request_timeout(self) -> float:
        base = (
            self._timeout
            if self._timeout is not None
            else float(get_settings().crm_connector_http_timeout_seconds)
        )
        if self._deadline is None:
            return base
        remaining = self._deadline - monotonic()
        if remaining <= 0:
            raise AvitoTimeoutError(TIMEOUT_DETAIL)
        return min(base, remaining)

    def _send(
        self,
        method: str,
        path: str,
        *,
        auth: bool = True,
        auth_statuses: frozenset[int] = AUTH_STATUSES,
        **kwargs: Any,
    ) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}) or {})
        if auth:
            headers["Authorization"] = f"Bearer {self._authorization()}"
        timeout = self._request_timeout()
        try:
            with httpx.Client(base_url=self._base_url, timeout=timeout) as client:
                response = client.request(method, path, headers=headers, **kwargs)
        except AvitoError:
            raise
        except httpx.TimeoutException:
            if self._deadline is not None:
                raise AvitoTimeoutError(TIMEOUT_DETAIL) from None
            raise AvitoError(NETWORK_DETAIL) from None
        except httpx.HTTPError:
            raise AvitoError(NETWORK_DETAIL) from None
        if response.status_code == 429:
            raise AvitoRateLimitError(RATE_LIMIT_DETAIL)
        if response.status_code in auth_statuses:
            raise AvitoError(TOKEN_DETAIL)
        if not 200 <= response.status_code < 300:
            raise AvitoError(AVITO_ERROR_DETAIL)
        return response

    def _authorization(self) -> str:
        if self._token is None:
            self._token = self._fetch_token()
        return self._token

    def _fetch_token(self) -> str:
        response = self._send(
            "POST",
            TOKEN_PATH,
            auth=False,
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            payload = response.json()
        except ValueError:
            raise AvitoError(AVITO_ERROR_DETAIL) from None
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise AvitoError(AVITO_ERROR_DETAIL)
        return token

    def get_ids(
        self, updated_at_from: date | str, cursor: str | None = None
    ) -> list[dict[str, Any]]:
        day = updated_at_from.isoformat() if isinstance(updated_at_from, date) else updated_at_from
        params: dict[str, str] = {"updatedAtFrom": day}
        if cursor:
            params["cursor"] = cursor
        response = self._send("GET", GET_IDS_PATH, params=params)
        return _applies(response)

    def get_by_ids(self, ids: list[str]) -> list[dict[str, Any]]:
        if not ids:
            return []
        if len(ids) > MAX_IDS_PER_REQUEST:
            raise ValueError("Avito принимает не больше 100 id за запрос")
        response = self._send("POST", GET_BY_IDS_PATH, json={"ids": ids})
        return _applies(response)


def _applies(response: httpx.Response) -> list[dict[str, Any]]:
    try:
        payload = response.json()
    except ValueError:
        raise AvitoError(AVITO_ERROR_DETAIL) from None
    if not isinstance(payload, dict):
        raise AvitoError(AVITO_ERROR_DETAIL)
    applies = payload.get("applies")
    if not isinstance(applies, list):
        raise AvitoError(AVITO_ERROR_DETAIL)
    return [item for item in applies if isinstance(item, dict)]
