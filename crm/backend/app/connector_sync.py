"""Синхронизация откликов Avito Job в CRM-карточки.

Запуск идемпотентен: связь `(connector_id, external_id)` хранит
`external_updated_at`, поэтому неизменённый отклик не обрабатывается повторно,
а изменённый — обрабатывается. Одновременный запуск воркера и ручной
синхронизации в PostgreSQL разводится advisory lock по коннектору; тесты на
SQLite идут без него.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from time import monotonic
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import avito
from app import db as database
from app.config import get_settings
from app.crypto import (
    ConnectorCryptoNotConfigured,
    ConnectorSecretDecryptError,
    decrypt_secret,
)
from app.models.crm import CrmCard, CrmConnector, CrmConnectorApplication
from app.schemas.crm import (
    NAME_MAX_LENGTH,
    PHONE_MAX_LENGTH,
    PHONE_PATTERN,
    normalize_phone_digits,
)

MOSCOW = ZoneInfo("Europe/Moscow")
AVITO_PROVIDER = "avito"
TEST_UPDATED_AT_FROM = date(2000, 1, 1)
TEST_DEADLINE_SECONDS = 4.0
ADVISORY_LOCK_NAMESPACE = 471
ADVISORY_LOCK_SHIFT = 40
POSTGRES_DIALECT = "postgresql"
DETAIL_IMPORTED = "Отклик сохранён в CRM"
DETAIL_NO_APPLICATIONS = "Доступ к Avito подтверждён, откликов нет"
DETAIL_APPLICATION_SKIPPED = "Отклик найден, но пропущен: нет корректного телефона"

logger = logging.getLogger(__name__)


@dataclass
class SyncOutcome:
    """Итог запуска синхронизации или проверки интеграции."""

    imported: int = 0
    processed: int = 0
    card_id: int | None = None
    error: str | None = None
    skipped: bool = False


@dataclass
class SaveOutcome:
    imported: bool
    card_id: int | None


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _same_instant(left: datetime | None, right: datetime | None) -> bool:
    left_utc = _as_utc(left)
    right_utc = _as_utc(right)
    return left_utc is not None and right_utc is not None and left_utc == right_utc


def moscow_date(value: datetime) -> date:
    moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return moment.astimezone(MOSCOW).date()


def _valid_phone(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return (
        len(value) <= PHONE_MAX_LENGTH
        and PHONE_PATTERN.fullmatch(value) is not None
        and 10 <= len(digits) <= 15
    )


def application_phone(application: dict[str, Any]) -> str | None:
    """Первый непустой валидный телефон из `contacts.phones[].value`."""
    contacts = application.get("contacts")
    if not isinstance(contacts, dict):
        return None
    phones = contacts.get("phones")
    if not isinstance(phones, list):
        return None
    for item in phones:
        if not isinstance(item, dict):
            continue
        raw = item.get("value")
        if raw is None or isinstance(raw, bool):
            continue
        phone = str(raw).strip()
        if phone and _valid_phone(phone):
            return phone
    return None


def _clean_text(value: Any) -> str:
    return " ".join(str(value).replace("\x00", " ").split())[:NAME_MAX_LENGTH]


def application_name(application: dict[str, Any], external_id: str) -> str:
    """Имя кандидата: `name`, иначе сборка из `full_name`, иначе заглушка."""
    applicant = application.get("applicant")
    data = applicant.get("data") if isinstance(applicant, dict) else None
    if isinstance(data, dict):
        name = data.get("name")
        if isinstance(name, str) and name.strip():
            return _clean_text(name)
        full_name = data.get("full_name")
        if isinstance(full_name, str) and full_name.strip():
            return _clean_text(full_name)
        if isinstance(full_name, dict):
            parts = [
                str(full_name.get(key)).strip()
                for key in ("last_name", "first_name", "patronymic")
                if isinstance(full_name.get(key), str) and str(full_name.get(key)).strip()
            ]
            if parts:
                return _clean_text(" ".join(parts))
    return _clean_text(f"Кандидат Авито {external_id}")


def _find_connector_card(
    db: Session, organization_id: int, phone_normalized: str
) -> CrmCard | None:
    return db.scalar(
        select(CrmCard)
        .where(
            CrmCard.organization_id == organization_id,
            CrmCard.kind == "individual",
            CrmCard.phone_normalized == phone_normalized,
        )
        .limit(1)
    )


def _fill_empty_fields(card: CrmCard, name: str, phone: str) -> bool:
    changed = False
    if not card.name.strip() and name:
        card.name = name
        changed = True
    if not (card.phone or "").strip():
        card.phone = phone
        changed = True
    if changed:
        card.revision = (card.revision or 1) + 1
    return changed


def _find_link(db: Session, connector_id: int, external_id: str) -> CrmConnectorApplication | None:
    return db.scalar(
        select(CrmConnectorApplication).where(
            CrmConnectorApplication.connector_id == connector_id,
            CrmConnectorApplication.external_id == external_id,
        )
    )


def _store_application(
    db: Session,
    connector_id: int,
    organization_id: int,
    *,
    external_id: str,
    phone: str,
    phone_normalized: str,
    name: str,
    updated_at: datetime | None,
) -> SaveOutcome:
    card = _find_connector_card(db, organization_id, phone_normalized)
    if card is None:
        card = CrmCard(
            organization_id=organization_id,
            created_by_id=None,
            kind="individual",
            name=name,
            phone=phone,
            phone_normalized=phone_normalized,
            email=None,
            inn=None,
            custom_values={},
            revision=1,
            is_archived=False,
        )
        db.add(card)
        db.flush()
    else:
        _fill_empty_fields(card, name, phone)

    link = _find_link(db, connector_id, external_id)
    if link is None:
        link = CrmConnectorApplication(
            connector_id=connector_id,
            external_id=external_id,
            card_id=card.id,
            external_updated_at=updated_at,
        )
        db.add(link)
    else:
        link.card_id = card.id
        link.external_updated_at = updated_at
    db.flush()
    return SaveOutcome(True, card.id)


def save_application(
    db: Session, connector: CrmConnector, application: dict[str, Any]
) -> SaveOutcome:
    """Сохранить один отклик в карточку и связь коннектора.

    Карточка ищется по нормализованному телефону организации, включая
    архивные. Ручные правки не затираются: у существующей карточки
    заполняются только пустые поля, архив не снимается.

    Запись одного отклика идёт в savepoint: при одновременном сохранении
    того же отклика воркером и проверкой проигравший получает
    `IntegrityError`, откатывает только свой savepoint и перечитывает
    уже записанные карточку и связь.
    """
    raw_id = application.get("id")
    if raw_id is None or str(raw_id).strip() == "":
        return SaveOutcome(False, None)
    external_id = str(raw_id)
    phone = application_phone(application)
    if phone is None:
        return SaveOutcome(False, None)
    phone_normalized = normalize_phone_digits(phone)
    if phone_normalized is None:
        return SaveOutcome(False, None)
    name = application_name(application, external_id)
    updated_at = _as_utc(avito.parse_datetime(application.get("updated_at")))
    connector_id = connector.id
    organization_id = connector.organization_id

    try:
        with db.begin_nested():
            return _store_application(
                db,
                connector_id,
                organization_id,
                external_id=external_id,
                phone=phone,
                phone_normalized=phone_normalized,
                name=name,
                updated_at=updated_at,
            )
    except IntegrityError:
        db.expire_all()
        card = _find_connector_card(db, organization_id, phone_normalized)
        link = _find_link(db, connector_id, external_id)
        if card is None or link is None:
            return SaveOutcome(False, None)
        return SaveOutcome(True, card.id)


def _chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def _application_map(applications: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for application in applications:
        raw_id = application.get("id")
        if raw_id is not None:
            result[str(raw_id)] = application
    return result


def _collect_ids(
    client: avito.AvitoClient,
    updated_at_from: date,
    cursor: str | None,
    limit: int,
) -> tuple[list[str], str | None, bool]:
    """Собрать до `limit` id, продвигая курсор от свежих к старым."""
    collected: list[str] = []
    current = cursor
    restarted = False
    while len(collected) < limit:
        applies = client.get_ids(updated_at_from, current)
        if not applies:
            if current is not None and not restarted:
                # Курсор указывал в конец старой страницы: перечитываем с самых свежих.
                current = None
                restarted = True
                continue
            return collected, None, True
        page_ids = [
            str(item.get("id"))
            for item in applies
            if item.get("id") is not None and str(item.get("id")).strip()
        ]
        if not page_ids:
            return collected, None, True
        take = page_ids[: limit - len(collected)]
        collected.extend(take)
        if len(take) < len(page_ids):
            return collected, take[-1], False
        current = take[-1]
        if len(applies) < avito.MAX_IDS_PER_REQUEST:
            return collected, None, True
    return collected, current, False


def _mark_success(connector: CrmConnector, *, cursor: str | None, updated_from: date) -> None:
    connector.sync_cursor = cursor
    connector.sync_updated_at_from = updated_from
    connector.last_sync_at = datetime.now(UTC)
    connector.last_error = None
    connector.sync_requested_at = None


def _mark_error(connector: CrmConnector, detail: str) -> None:
    connector.last_error = detail
    connector.sync_requested_at = None
    # Явно сдвигаем метку: при повторной той же ошибке ORM не шлёт UPDATE,
    # и `due_connector_ids` не отличил бы новую ошибку от прежней.
    connector.updated_at = datetime.now(UTC)


def sync_connector(
    db: Session,
    connector: CrmConnector,
    *,
    client: avito.AvitoClient | None = None,
) -> SyncOutcome:
    """Один запуск синхронизации коннектора; ошибки Avito пишутся в `last_error`."""
    outcome = SyncOutcome()
    try:
        secret = decrypt_secret(connector.client_secret_encrypted)
        avito_client = client or avito.AvitoClient(
            connector.client_id, secret, base_url=get_settings().crm_avito_base_url
        )
        updated_from = connector.sync_updated_at_from or moscow_date(connector.created_at)
        limit = max(1, min(500, connector.fetch_limit or 100))
        ids, cursor, finished = _collect_ids(
            avito_client, updated_from, connector.sync_cursor, limit
        )
        if ids:
            for chunk in _chunks(ids, avito.MAX_IDS_PER_REQUEST):
                fetched = _application_map(avito_client.get_by_ids(chunk))
                for external_id in chunk:
                    application = fetched.get(external_id)
                    if application is None:
                        continue
                    outcome.processed += 1
                    updated_at = avito.parse_datetime(application.get("updated_at"))
                    link = _find_link(db, connector.id, external_id)
                    if (
                        link is not None
                        and link.external_updated_at is not None
                        and updated_at is not None
                        and _same_instant(link.external_updated_at, updated_at)
                    ):
                        continue
                    saved = save_application(db, connector, application)
                    if saved.imported:
                        outcome.imported += 1
        _mark_success(
            connector,
            cursor=None if finished else cursor,
            updated_from=updated_from,
        )
        db.commit()
    except (avito.AvitoError, ConnectorCryptoNotConfigured, ConnectorSecretDecryptError) as error:
        db.rollback()
        # Перезагружаем коннектор после отката, чтобы записать ошибку поверх
        # состояния из базы, не потеряв прежний `last_sync_at`.
        db.refresh(connector)
        detail = getattr(error, "detail", None) or str(error)
        outcome.error = detail
        _mark_error(connector, detail)
        db.commit()
    return outcome


def _advisory_lock_key(connector_id: int) -> int:
    return (ADVISORY_LOCK_NAMESPACE << ADVISORY_LOCK_SHIFT) | connector_id


def _lock_connector(db: Session, connector_id: int) -> bool:
    if db.get_bind().dialect.name != POSTGRES_DIALECT:
        return True
    locked = db.scalar(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": _advisory_lock_key(connector_id)}
    )
    return bool(locked)


def _unlock_connector(db: Session, connector_id: int) -> None:
    if db.get_bind().dialect.name != POSTGRES_DIALECT:
        return
    db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _advisory_lock_key(connector_id)})


def run_connector_sync(
    connector_id: int,
    *,
    session_factory: Callable[[], Session] | None = None,
) -> SyncOutcome:
    """Запуск синхронизации коннектора в своей сессии под advisory lock."""
    factory = session_factory or database.SessionLocal
    db = factory()
    try:
        if not _lock_connector(db, connector_id):
            return SyncOutcome(skipped=True)
        connector = db.get(CrmConnector, connector_id)
        if connector is None:
            return SyncOutcome(skipped=True)
        return sync_connector(db, connector)
    finally:
        try:
            _unlock_connector(db, connector_id)
        finally:
            db.close()


def due_connector_ids(db: Session, *, now: datetime | None = None) -> list[int]:
    settings = get_settings()
    moment = now or datetime.now(UTC)
    threshold = moment - timedelta(seconds=settings.crm_connector_sync_interval_seconds)
    active_due = and_(
        CrmConnector.is_active.is_(True),
        # Коннектор с ошибкой ждёт интервал с момента ошибки, а не долбит Avito
        # на каждом 5-секундном тике.
        or_(CrmConnector.last_error.is_(None), CrmConnector.updated_at <= threshold),
        or_(
            CrmConnector.last_sync_at.is_(None),
            CrmConnector.last_sync_at <= threshold,
        ),
    )
    rows = db.scalars(
        select(CrmConnector.id)
        .where(
            CrmConnector.provider == AVITO_PROVIDER,
            or_(
                CrmConnector.sync_requested_at.is_not(None),
                active_due,
            ),
        )
        .order_by(CrmConnector.id)
    )
    return list(rows)


def sync_due_connectors(
    *,
    session_factory: Callable[[], Session] | None = None,
    now: datetime | None = None,
) -> int:
    """Один тик воркера: синхронизировать коннекторы, которым пора."""
    factory = session_factory or database.SessionLocal
    with factory() as db:
        ids = due_connector_ids(db, now=now)
    processed = 0
    for connector_id in ids:
        try:
            outcome = run_connector_sync(connector_id, session_factory=factory)
        except Exception:
            # Сбой одного коннектора не должен обрывать остальные в тике.
            logger.exception("Не удалось синхронизировать коннектор %s", connector_id)
            continue
        if not outcome.skipped:
            processed += 1
    return processed


def check_connector(db: Session, connector: CrmConnector) -> SyncOutcome:
    """Проверка интеграции: свежий отклик сохраняется тем же путём.

    Бюджет ожидания Avito — 4 секунды, чтобы уложиться в 5-секундный таймаут
    шлюза. Ошибки Avito пробрасываются наружу с готовым текстом.
    """
    secret = decrypt_secret(connector.client_secret_encrypted)
    deadline = monotonic() + TEST_DEADLINE_SECONDS
    client = avito.AvitoClient(
        connector.client_id,
        secret,
        base_url=get_settings().crm_avito_base_url,
        deadline=deadline,
    )
    ids = client.get_ids(TEST_UPDATED_AT_FROM)
    if monotonic() > deadline:
        raise avito.AvitoTimeoutError(avito.TIMEOUT_DETAIL)
    first_id = next(
        (
            str(item.get("id"))
            for item in ids
            if item.get("id") is not None and str(item.get("id")).strip()
        ),
        None,
    )
    if first_id is None:
        return SyncOutcome()
    applications = _application_map(client.get_by_ids([first_id]))
    if monotonic() > deadline:
        raise avito.AvitoTimeoutError(avito.TIMEOUT_DETAIL)
    application = applications.get(first_id)
    if application is None:
        return SyncOutcome()
    saved = save_application(db, connector, application)
    db.commit()
    if not saved.imported:
        return SyncOutcome(processed=1)
    return SyncOutcome(imported=1, processed=1, card_id=saved.card_id)
