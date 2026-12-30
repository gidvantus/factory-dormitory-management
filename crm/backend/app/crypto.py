"""Шифрование секретов коннекторов интеграций (Fernet).

Ключ приходит только из окружения `CRM_CONNECTORS_SECRET_KEY`. В базу пишется
только шифротекст; в ответах API секрет не отдаётся никогда. Если ключ пуст
или невалиден, сервис стартует, но ручки коннекторов отвечают 503, а воркер
не запускается.
"""

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

NOT_CONFIGURED_DETAIL = (
    "Шифрование ключей интеграций не настроено: не задан CRM_CONNECTORS_SECRET_KEY"
)


class ConnectorCryptoNotConfigured(RuntimeError):
    """Ключ шифрования отсутствует или не является ключом Fernet."""


class ConnectorSecretDecryptError(RuntimeError):
    """Шифротекст не расшифровывается текущим ключом."""


def _fernet() -> Fernet:
    key = get_settings().crm_connectors_secret_key.strip()
    if not key:
        raise ConnectorCryptoNotConfigured(NOT_CONFIGURED_DETAIL)
    try:
        return Fernet(key.encode("utf-8"))
    except (ValueError, TypeError):
        raise ConnectorCryptoNotConfigured(NOT_CONFIGURED_DETAIL) from None


def is_configured() -> bool:
    try:
        _fernet()
    except ConnectorCryptoNotConfigured:
        return False
    return True


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise ConnectorSecretDecryptError("Не удалось расшифровать секрет коннектора") from None
