"""Браузерные пуши: отправка в пуш-сервис браузера по протоколу Web Push.

Единственное место, где приложение говорит с пуш-сервисом (Chrome, Firefox,
Safari). Не знает ни про SQLAlchemy, ни про FastAPI — целиком подменяется в
тестах. Шифрование полезной нагрузки, VAPID-подпись и HTTP-запрос берёт на себя
`pywebpush`.

Сбои связи наружу не поднимаются: `False` у `send_push`. В лог идёт только имя
типа ошибки и код ответа — без закрытого ключа VAPID и без `endpoint`. Сам
endpoint — персональные данные получателя, в лог не попадает.
"""

import json
import logging

import requests
from pywebpush import WebPushException, webpush

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

# Время жизни пуша в очередях пуш-сервиса: сутки.
PUSH_TTL_SECONDS = 24 * 60 * 60

# Сколько ждём пуш-сервис, чтобы ручка кабинета не висела при его недоступности.
PUSH_TIMEOUT_SECONDS = 10.0

# Заголовок пуша по умолчанию: настройка `push_notification_prefix` может быть
# пустой или состоять из одних пробелов.
DEFAULT_PUSH_NOTIFICATION_PREFIX = "Уведомление от Домового"

# Знаки конца предложения: после них вторая точка в теле пуша не нужна.
_SENTENCE_END = (".", "!", "?", "…")


def _vapid_claims(settings: Settings) -> dict[str, str]:
    """Претензии VAPID для подписи запроса к пуш-сервису."""
    return {"sub": settings.vapid_subject.strip() or "mailto:noreply@localhost"}


def _event_title_with_period(title: str) -> str:
    """Полное название события с точкой в конце, если её ещё нет."""
    text = title.strip()
    if text.endswith(_SENTENCE_END):
        return text
    return f"{text}."


def render_push_message(title: str, settings: Settings | None = None) -> dict[str, str]:
    """Собрать заголовок и тело браузерного пуша.

    Заголовок — настроенный префикс («Уведомление от Домового»), тело — полное
    название события из доставки с точкой в конце. Короткое `body` доставки в
    пуш не попадает: название события само говорит, о чём речь.

    Формат применяется в момент отправки, а не при постановке в очередь:
    записи `NotificationDelivery.title`/`body` в базе не переписываются, поэтому
    старые `pending`-доставки тоже уходят в новом виде.

    `settings` — уже разрешённые настройки вызывающего: `send_push` передаёт
    сюда `resolved`, чтобы подмена настроек работала и в тестах, и на стенде.
    """
    resolved = settings or get_settings()
    prefix = resolved.push_notification_prefix.strip() or DEFAULT_PUSH_NOTIFICATION_PREFIX
    return {"title": prefix, "body": _event_title_with_period(title)}


def send_push(
    *,
    endpoint: str,
    p256dh_key: str,
    auth_key: str,
    title: str,
    body: str,
    settings: Settings | None = None,
) -> bool:
    """Отправить пуш в браузер пользователя. `False` — пуш не ушёл.

    Полезная нагрузка — JSON `{"title": <префикс>, "body": <название события>.}`:
    формат собирает `render_push_message` из `title` доставки, а `body` доставки
    в пуш не попадает. Шифрование, VAPID-подпись и HTTP-запрос берёт на себя
    `pywebpush`.
    """
    resolved = settings or get_settings()
    if not resolved.push_notifications_enabled:
        logger.debug("Браузерные пуши выключены: отправка пропущена")
        return False

    subscription_info = {
        "endpoint": endpoint,
        "keys": {"p256dh": p256dh_key, "auth": auth_key},
    }
    payload = json.dumps(render_push_message(title, resolved), ensure_ascii=False)

    try:
        webpush(
            subscription_info=subscription_info,
            data=payload,
            vapid_private_key=resolved.vapid_private_key.strip(),
            vapid_claims=_vapid_claims(resolved),
            ttl=PUSH_TTL_SECONDS,
            timeout=PUSH_TIMEOUT_SECONDS,
        )
    except WebPushException as error:
        # Только код: текст ошибки может содержать endpoint.
        response = getattr(error, "response", None)
        code = getattr(response, "status_code", None)
        logger.error("Пуш-сервис отказал: код %s", code)
        return False
    except (requests.RequestException, ValueError) as error:
        # Только тип ошибки: текст httpx/requests содержит адрес запроса.
        logger.error("Пуш-сервис недоступен: %s", type(error).__name__)
        return False

    return True
