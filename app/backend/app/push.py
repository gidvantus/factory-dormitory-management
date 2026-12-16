"""Браузерные пуши: отправка в пуш-сервис браузера по протоколу Web Push.

Единственное место, где приложение говорит с пуш-сервисом (Chrome, Firefox,
Safari). Не знает ни про SQLAlchemy, ни про FastAPI — целиком подменяется в
тестах. HTTP-клиент передаётся параметром (`client=`), поэтому тест подставляет
`httpx.MockTransport` и сети не касается.

Сбои связи наружу не поднимаются: `False` у `send_push`. В лог идёт только имя
типа ошибки и код ответа — без закрытого ключа VAPID и без `endpoint`. Сам
endpoint — персональные данные получателя, в лог не попадает.
"""

import json
import logging

import httpx
from pywebpush import WebPushException, webpush

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

# Время жизни пуша в очередях пуш-сервиса: сутки.
PUSH_TTL_SECONDS = 24 * 60 * 60


def _vapid_claims(settings: Settings) -> dict[str, str]:
    """Претензии VAPID для подписи запроса к пуш-сервису."""
    return {"sub": settings.vapid_subject.strip() or "mailto:noreply@localhost"}


def send_push(
    *,
    endpoint: str,
    p256dh_key: str,
    auth_key: str,
    title: str,
    body: str,
    client: httpx.Client | None = None,
    settings: Settings | None = None,
) -> bool:
    """Отправить пуш в браузер пользователя. `False` — пуш не ушёл.

    Полезная нагрузка — JSON `{"title": ..., "body": ...}`. Шифрование,
    VAPID-подпись и HTTP-запрос берёт на себя `pywebpush`.
    """
    resolved = settings or get_settings()
    if not resolved.push_notifications_enabled:
        logger.debug(
            "Браузерные пуши выключены: отправка в %s пропущена", endpoint[:60]
        )
        return False

    subscription_info = {
        "endpoint": endpoint,
        "keys": {"p256dh": p256dh_key, "auth": auth_key},
    }
    payload = json.dumps({"title": title, "body": body}, ensure_ascii=False)

    owned_client = client is None
    http = client if client is not None else httpx.Client(timeout=10.0)
    try:
        try:
            webpush(
                subscription_info=subscription_info,
                data=payload,
                vapid_private_key=resolved.vapid_private_key.strip(),
                vapid_claims=_vapid_claims(resolved),
                vapid_public_key=resolved.vapid_public_key.strip(),
                ttl=PUSH_TTL_SECONDS,
                request_session=http,
            )
        except WebPushException as error:
            # Только тип ошибки и код: текст может содержать endpoint.
            code = error.response.status_code if error.response is not None else None
            logger.error("Пуш-сервис отказал: код %s", code)
            return False
        except httpx.HTTPError as error:
            logger.error("Пуш-сервис недоступен: %s", type(error).__name__)
            return False
    finally:
        if owned_client:
            http.close()

    return True


def render_push_message(
    title: str, body: str
) -> dict[str, str]:
    """Собрать заголовок и тело пуша из полей доставки. Чистая функция.

    В пуше есть два поля — `title` и `body` — в отличие от Telegram, где всё
    склеивается в одно сообщение.
    """
    return {"title": title, "body": body}
