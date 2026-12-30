"""Синхронизация Avito Job: идемпотентность, курсор, лимит, ошибки и карточки."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import avito, connector_sync
from app.crypto import encrypt_secret
from app.models.crm import CrmCard, CrmConnector, CrmConnectorApplication

ORG_ID = 202


def application(
    external_id: str = "app-1",
    *,
    phone: str | int | None = "79990000001",
    updated_at: str | None = "2026-12-30T10:00:00+03:00",
    name: str | None = "Иванов Иван",
    full_name: object = None,
) -> dict[str, Any]:
    applicant_data: dict[str, Any] = {}
    if name is not None:
        applicant_data["name"] = name
    if full_name is not None:
        applicant_data["full_name"] = full_name
    return {
        "id": external_id,
        "state": "new",
        "created_at": "2026-12-30T09:00:00+03:00",
        "updated_at": updated_at,
        "vacancy_id": 10,
        "applicant": {"id": "candidate-1", "data": applicant_data},
        "contacts": {"phones": [{"value": phone, "status": "received"}]},
    }


class FakeClient:
    def __init__(
        self,
        pages: dict[str | None, list[dict[str, Any]]] | None = None,
        applications: dict[str, dict[str, Any]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.pages = pages or {}
        self.applications = applications or {}
        self.error = error
        self.calls: list[tuple[str, object]] = []

    def get_ids(self, updated_at_from: date, cursor: str | None = None) -> list[dict[str, Any]]:
        self.calls.append(("get_ids", (updated_at_from, cursor)))
        if self.error is not None:
            raise self.error
        return self.pages.get(cursor, [])

    def get_by_ids(self, ids: list[str]) -> list[dict[str, Any]]:
        self.calls.append(("get_by_ids", ids))
        if self.error is not None:
            raise self.error
        return [self.applications[i] for i in ids if i in self.applications]


def make_connector(
    db: Session,
    *,
    client_id: str = "client-1",
    fetch_limit: int = 100,
    created_at: datetime | None = None,
    is_active: bool = True,
    sync_requested_at: datetime | None = None,
    last_sync_at: datetime | None = None,
    sync_cursor: str | None = None,
    sync_updated_at_from: date | None = None,
) -> CrmConnector:
    connector = CrmConnector(
        organization_id=ORG_ID,
        provider="avito",
        name="ООО «Ромашка»",
        client_id=client_id,
        client_secret_encrypted=encrypt_secret("secret"),
        fetch_limit=fetch_limit,
        is_active=is_active,
        created_at=created_at or datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
        sync_requested_at=sync_requested_at,
        last_sync_at=last_sync_at,
        sync_cursor=sync_cursor,
        sync_updated_at_from=sync_updated_at_from,
    )
    db.add(connector)
    db.commit()
    db.refresh(connector)
    return connector


def test_first_run_uses_moscow_creation_date_and_saves_it(
    db_session: Session,
) -> None:
    connector = make_connector(db_session, created_at=datetime(2026, 12, 29, 22, 30, tzinfo=UTC))
    client = FakeClient(
        pages={None: [{"id": "app-1"}]},
        applications={"app-1": application("app-1")},
    )

    outcome = connector_sync.sync_connector(db_session, connector, client=client)

    assert outcome.imported == 1
    assert outcome.error is None
    get_ids_calls = [call for call in client.calls if call[0] == "get_ids"]
    assert get_ids_calls[0][1] == (date(2026, 12, 30), None)
    db_session.expire_all()
    row = db_session.get(CrmConnector, connector.id)
    assert row is not None
    assert row.sync_updated_at_from == date(2026, 12, 30)
    assert row.last_sync_at is not None
    assert row.last_error is None
    assert row.sync_cursor is None


def test_second_run_is_idempotent_and_changed_application_reprocessed(
    db_session: Session,
) -> None:
    connector = make_connector(db_session)
    payload = application("app-1")
    client = FakeClient(
        pages={None: [{"id": "app-1"}]},
        applications={"app-1": payload},
    )

    first = connector_sync.sync_connector(db_session, connector, client=client)
    assert first.imported == 1
    cards = db_session.scalars(select(CrmCard)).all()
    links = db_session.scalars(select(CrmConnectorApplication)).all()
    assert len(cards) == 1
    assert len(links) == 1
    assert links[0].external_updated_at.replace(tzinfo=UTC) == datetime(
        2026, 12, 30, 7, 0, tzinfo=UTC
    )

    db_session.expire_all()
    connector = db_session.get(CrmConnector, connector.id)
    assert connector is not None
    second = connector_sync.sync_connector(db_session, connector, client=client)
    assert second.imported == 0
    assert second.processed == 1
    assert len(db_session.scalars(select(CrmCard)).all()) == 1
    assert len(db_session.scalars(select(CrmConnectorApplication)).all()) == 1

    # Изменённый отклик обрабатывается снова: новых карточек нет, связь обновлена.
    changed = application("app-1", updated_at="2026-12-30T12:00:00+03:00")
    client.applications["app-1"] = changed
    db_session.expire_all()
    connector = db_session.get(CrmConnector, connector.id)
    assert connector is not None
    third = connector_sync.sync_connector(db_session, connector, client=client)
    assert third.imported == 1
    links = db_session.scalars(select(CrmConnectorApplication)).all()
    assert len(links) == 1
    assert links[0].external_updated_at.replace(tzinfo=UTC) == datetime(
        2026, 12, 30, 9, 0, tzinfo=UTC
    )
    assert len(db_session.scalars(select(CrmCard)).all()) == 1


def test_fetch_limit_and_cursor_advance_without_losing_older(
    db_session: Session,
) -> None:
    connector = make_connector(db_session, fetch_limit=2)
    client = FakeClient(
        pages={
            None: [{"id": "app-3"}, {"id": "app-2"}, {"id": "app-1"}],
            "app-1": [],
        },
        applications={
            "app-1": application("app-1", phone="79990000001"),
            "app-2": application("app-2", phone="79990000002"),
            "app-3": application("app-3", phone="79990000003"),
        },
    )

    first = connector_sync.sync_connector(db_session, connector, client=client)
    assert first.imported == 2
    db_session.expire_all()
    row = db_session.get(CrmConnector, connector.id)
    assert row is not None
    assert row.sync_cursor == "app-2"
    assert len(db_session.scalars(select(CrmCard)).all()) == 2

    # Следующий запуск идёт с сохранённого курсора и забирает оставшийся отклик.
    client.pages["app-2"] = [{"id": "app-1"}]
    second = connector_sync.sync_connector(db_session, row, client=client)
    assert second.imported == 1
    get_ids_calls = [call for call in client.calls if call[0] == "get_ids"]
    assert get_ids_calls[-1][1] == (date(2026, 12, 29), "app-2")
    db_session.expire_all()
    row = db_session.get(CrmConnector, connector.id)
    assert row is not None
    assert row.sync_cursor is None
    cards = db_session.scalars(select(CrmCard).order_by(CrmCard.id)).all()
    assert [card.name for card in cards] == ["Иванов Иван"] * 3
    assert {card.phone_normalized for card in cards} == {
        "79990000001",
        "79990000002",
        "79990000003",
    }


def test_existing_card_matched_by_normalized_phone_and_only_empty_fields_filled(
    db_session: Session,
) -> None:
    existing = CrmCard(
        organization_id=ORG_ID,
        kind="individual",
        name="Ручное имя",
        phone="8 (999) 000-00-01",
        phone_normalized="79990000001",
        email="manual@example.com",
        inn=None,
        custom_values={"stage": "В работе"},
        revision=4,
        is_archived=True,
    )
    db_session.add(existing)
    db_session.commit()
    connector = make_connector(db_session)
    client = FakeClient(
        pages={None: [{"id": "app-1"}]},
        applications={"app-1": application("app-1", phone="+7 999 000-00-01", name="Новое имя")},
    )

    outcome = connector_sync.sync_connector(db_session, connector, client=client)
    assert outcome.imported == 1
    db_session.expire_all()
    cards = db_session.scalars(select(CrmCard)).all()
    assert len(cards) == 1
    card = cards[0]
    assert card.name == "Ручное имя"
    assert card.email == "manual@example.com"
    assert card.custom_values == {"stage": "В работе"}
    assert card.is_archived is True
    assert card.revision == 4


def test_application_without_valid_phone_is_skipped(db_session: Session) -> None:
    connector = make_connector(db_session)
    client = FakeClient(
        pages={None: [{"id": "app-1"}, {"id": "app-2"}]},
        applications={
            "app-1": application("app-1", phone=None),
            "app-2": application("app-2", phone="123"),
        },
    )

    outcome = connector_sync.sync_connector(db_session, connector, client=client)
    assert outcome.imported == 0
    assert outcome.processed == 2
    assert db_session.scalars(select(CrmCard)).all() == []
    assert db_session.scalars(select(CrmConnectorApplication)).all() == []
    db_session.expire_all()
    row = db_session.get(CrmConnector, connector.id)
    assert row is not None
    assert row.last_error is None
    assert row.last_sync_at is not None


def test_name_fallbacks(db_session: Session) -> None:
    connector = make_connector(db_session)
    client = FakeClient(
        pages={None: [{"id": "app-1"}, {"id": "app-2"}, {"id": "app-3"}]},
        applications={
            "app-1": application(
                "app-1",
                phone="79990000001",
                name=None,
                full_name={"first_name": "Пётр", "last_name": "Петров", "patronymic": None},
            ),
            "app-2": application(
                "app-2", phone="79990000002", name=None, full_name="Сидоров Сидор"
            ),
            "app-3": application("app-3", phone="79990000003", name=None, full_name=None),
        },
    )

    outcome = connector_sync.sync_connector(db_session, connector, client=client)
    assert outcome.imported == 3
    cards = db_session.scalars(select(CrmCard).order_by(CrmCard.phone)).all()
    assert [card.name for card in cards] == [
        "Петров Пётр",
        "Сидоров Сидор",
        "Кандидат Авито app-3",
    ]


def test_rate_limit_writes_last_error_and_does_not_raise(db_session: Session) -> None:
    connector = make_connector(db_session)
    client = FakeClient(error=avito.AvitoRateLimitError(avito.RATE_LIMIT_DETAIL))

    outcome = connector_sync.sync_connector(db_session, connector, client=client)
    assert outcome.imported == 0
    assert outcome.error == avito.RATE_LIMIT_DETAIL
    db_session.expire_all()
    row = db_session.get(CrmConnector, connector.id)
    assert row is not None
    assert row.last_error == avito.RATE_LIMIT_DETAIL
    assert row.last_sync_at is None
    assert row.sync_requested_at is None


def test_network_error_preserves_previous_last_sync(db_session: Session) -> None:
    previous = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)
    connector = make_connector(db_session, last_sync_at=previous)
    client = FakeClient(error=avito.AvitoError(avito.NETWORK_DETAIL))

    outcome = connector_sync.sync_connector(db_session, connector, client=client)
    assert outcome.error == avito.NETWORK_DETAIL
    db_session.expire_all()
    row = db_session.get(CrmConnector, connector.id)
    assert row is not None
    assert row.last_sync_at is not None
    assert row.last_sync_at.replace(tzinfo=UTC) == previous
    assert row.last_error == avito.NETWORK_DETAIL


def test_due_connectors_selection(db_session: Session) -> None:
    now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    due_never = make_connector(db_session, client_id="never")
    due_old = make_connector(db_session, client_id="old", last_sync_at=now - timedelta(minutes=10))
    fresh = make_connector(db_session, client_id="fresh", last_sync_at=now - timedelta(minutes=1))
    inactive = make_connector(db_session, client_id="inactive", is_active=False, last_sync_at=None)
    requested = make_connector(
        db_session,
        client_id="requested",
        last_sync_at=now - timedelta(minutes=1),
        sync_requested_at=now,
    )
    ids = set(connector_sync.due_connector_ids(db_session, now=now))
    assert {due_never.id, due_old.id, requested.id} <= ids
    assert fresh.id not in ids
    assert inactive.id not in ids


def test_connector_with_error_waits_interval_before_retry(db_session: Session) -> None:
    now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    recent_error = make_connector(db_session, client_id="recent-error")
    recent_error.last_error = avito.NETWORK_DETAIL
    recent_error.updated_at = now - timedelta(seconds=10)
    old_error = make_connector(db_session, client_id="old-error")
    old_error.last_error = avito.NETWORK_DETAIL
    old_error.updated_at = now - timedelta(seconds=301)
    db_session.commit()

    ids = set(connector_sync.due_connector_ids(db_session, now=now))
    assert recent_error.id not in ids
    assert old_error.id in ids


def test_failed_sync_moves_updated_at_and_is_not_due_immediately(
    db_session: Session,
) -> None:
    connector = make_connector(db_session)
    before = datetime.now(UTC) - timedelta(seconds=1)
    client = FakeClient(error=avito.AvitoRateLimitError(avito.RATE_LIMIT_DETAIL))

    outcome = connector_sync.sync_connector(db_session, connector, client=client)

    assert outcome.error == avito.RATE_LIMIT_DETAIL
    db_session.expire_all()
    row = db_session.get(CrmConnector, connector.id)
    assert row is not None
    assert row.last_error == avito.RATE_LIMIT_DETAIL
    assert row.updated_at.replace(tzinfo=UTC) >= before
    assert connector.id not in connector_sync.due_connector_ids(db_session, now=datetime.now(UTC))


def test_save_application_recovers_from_concurrent_insert_race(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector = make_connector(db_session)
    client = FakeClient(
        pages={None: [{"id": "app-1"}]},
        applications={"app-1": application("app-1")},
    )
    first = connector_sync.sync_connector(db_session, connector, client=client)
    assert first.imported == 1
    existing_card = db_session.scalars(select(CrmCard)).one()

    real_find = connector_sync._find_connector_card
    calls = {"count": 0}

    def racy_find(db: Session, organization_id: int, phone_normalized: str) -> CrmCard | None:
        calls["count"] += 1
        if calls["count"] == 1:
            # «Другой» запрос уже вставил карточку после нашей проверки.
            return None
        return real_find(db, organization_id, phone_normalized)

    monkeypatch.setattr(connector_sync, "_find_connector_card", racy_find)
    db_session.expire_all()
    reloaded = db_session.get(CrmConnector, connector.id)
    assert reloaded is not None

    second = connector_sync.save_application(db_session, reloaded, application("app-1"))
    db_session.commit()

    assert second.imported is True
    assert second.card_id == existing_card.id
    assert len(db_session.scalars(select(CrmCard)).all()) == 1
    assert len(db_session.scalars(select(CrmConnectorApplication)).all()) == 1


def test_sync_due_connectors_continues_after_connector_failure(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = make_connector(db_session, client_id="broken")
    healthy = make_connector(db_session, client_id="healthy")
    factory = sessionmaker(bind=db_session.get_bind(), autoflush=False, expire_on_commit=False)
    calls: list[int] = []

    def run(connector_id: int, *, session_factory: object = None) -> connector_sync.SyncOutcome:
        calls.append(connector_id)
        if connector_id == broken.id:
            raise RuntimeError("boom")
        return connector_sync.SyncOutcome(imported=1)

    monkeypatch.setattr(connector_sync, "run_connector_sync", run)
    processed = connector_sync.sync_due_connectors(session_factory=factory)

    assert calls == [broken.id, healthy.id]
    assert processed == 1


def test_advisory_lock_is_noop_on_sqlite(db_session: Session) -> None:
    connector = make_connector(db_session)
    assert connector_sync._lock_connector(db_session, connector.id) is True
    connector_sync._unlock_connector(db_session, connector.id)


def test_check_connector_handles_no_applications(db_session: Session) -> None:
    connector = make_connector(db_session)
    client = FakeClient(pages={None: []})

    import app.avito as avito_module

    original = avito_module.AvitoClient
    avito_module.AvitoClient = lambda *a, **k: client  # type: ignore[assignment]
    try:
        outcome = connector_sync.check_connector(db_session, connector)
    finally:
        avito_module.AvitoClient = original
    assert outcome.imported == 0
    assert outcome.card_id is None


def test_check_connector_saves_application(db_session: Session) -> None:
    connector = make_connector(db_session)
    client = FakeClient(
        pages={None: [{"id": "app-1"}]},
        applications={"app-1": application("app-1")},
    )

    import app.avito as avito_module

    original = avito_module.AvitoClient
    avito_module.AvitoClient = lambda *a, **k: client  # type: ignore[assignment]
    try:
        outcome = connector_sync.check_connector(db_session, connector)
    finally:
        avito_module.AvitoClient = original
    assert outcome.imported == 1
    assert outcome.card_id is not None
    assert len(db_session.scalars(select(CrmCard)).all()) == 1


@pytest.mark.parametrize("secret_key", ["", "not-a-fernet-key"])
def test_worker_not_started_without_valid_key(
    monkeypatch: pytest.MonkeyPatch, settings_cache: None, secret_key: str
) -> None:
    from app import crypto

    monkeypatch.setenv("CRM_CONNECTORS_SECRET_KEY", secret_key)
    from app.config import get_settings

    get_settings.cache_clear()
    assert crypto.is_configured() is False
