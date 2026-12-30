"""Push-события: каталог, настройки, расписание и хуки основных ручек."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy.orm import Session

from app import db as db_module
from app import main as main_module
from app import notifications_push, push_events
from app import report_readiness as report_readiness_module
from app.api import inflow as inflow_api
from app.config import get_settings
from app.main import app
from app.models.activation import ActivationToken
from app.models.arrival_plan import ArrivalPlan, ArrivalVisit
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.organization import Organization, OrganizationMember
from app.models.personnel import Employee
from app.models.push import PushEventSetting, PushSubscription
from app.models.resident import Resident
from app.models.telegram import NotificationDelivery
from app.models.user import User
from app.security import hash_activation_token
from tests.conftest import (
    add_colleague,
    add_tariff,
    create_user,
    give_tariff,
    login,
    organizations_for,
)

ENDPOINT = "https://push.example.test/send/abc"
P256DH = "p256dh-key"
AUTH = "auth-key"
MORNING = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)  # 09:00 по Москве
BEFORE_MORNING = datetime(2026, 12, 21, 5, 59, tzinfo=UTC)
NEXT_DAY = datetime(2026, 12, 22, 6, 0, tzinfo=UTC)
DAY_AFTER = datetime(2026, 12, 23, 6, 0, tzinfo=UTC)


def aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@pytest.fixture
def push_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def subscribe(db: Session, user: User, suffix: str = "abc") -> PushSubscription:
    sub = notifications_push.subscribe_push(
        db,
        user,
        endpoint=f"https://push.example.test/send/{suffix}",
        p256dh=P256DH,
        auth=AUTH,
    )
    db.commit()
    return sub


def enable(
    db: Session,
    user: User,
    code: str,
    *,
    notify_time: str = "09:00",
    is_enabled: bool = True,
) -> PushEventSetting:
    row = db.scalar(
        select(PushEventSetting).where(
            PushEventSetting.user_id == user.id, PushEventSetting.event_code == code
        )
    )
    if row is None:
        row = PushEventSetting(
            user_id=user.id,
            event_code=code,
            is_enabled=is_enabled,
            notify_time=notify_time,
        )
        db.add(row)
    else:
        row.is_enabled = is_enabled
        row.notify_time = notify_time
    db.commit()
    return row


def deliveries(db: Session, user: User | None = None) -> list[NotificationDelivery]:
    query = select(NotificationDelivery).order_by(NotificationDelivery.id)
    if user is not None:
        query = query.where(NotificationDelivery.user_id == user.id)
    return list(db.scalars(query))


def owner_with_org(db: Session, email: str = "owner@example.com") -> tuple[User, int]:
    user = create_user(db, email=email)
    organization, _ = organizations_for(db, user, role="owner")
    return user, organization.id


# --- Каталог и роли --------------------------------------------------------


def test_catalog_is_fixed_and_roles_include_legacy_member_as_manager() -> None:
    assert [event.code for event in push_events.EVENTS] == [
        "owner_subscription_expiring",
        "owner_invoice_issued_or_paid",
        "owner_member_accepted_or_role_changed",
        "admin_member_accepted",
        "admin_manager_reports_ready",
        "manager_commandant_arrival_plan",
        "commandant_appointed",
        "commandant_inflow_from_other_dormitory",
    ]
    for event in push_events.EVENTS:
        assert event.title and event.description and event.body
        assert event.roles
        assert len(push_events.event_key(event.code, "x")) <= 80

    reports = push_events.event_by_code("admin_manager_reports_ready")
    assert reports is not None
    assert reports.roles == ("admin", "manager")
    assert push_events.event_for_role(reports, "manager") is True
    assert push_events.event_for_role(reports, "member") is True
    assert push_events.event_for_role(reports, "commandant") is False
    assert [event.code for event in push_events.events_for_role("member")] == [
        "admin_manager_reports_ready",
        "manager_commandant_arrival_plan",
    ]


def test_time_format_is_strict_and_invalid_time_is_not_a_schedule() -> None:
    for value in ("00:00", "09:00", "23:59"):
        assert push_events.valid_notify_time(value) is True
    for value in ("", "9:00", "24:00", "25:99", "09:60", "09:00:00", " 09:00"):
        assert push_events.valid_notify_time(value) is False


def test_event_key_is_truncated_but_stays_unique_for_long_occurrence() -> None:
    key = push_events.event_key("owner_member_accepted_or_role_changed", "x" * 200)
    assert len(key) <= 80
    assert key.startswith("event:owner_member_accepted_or_role_changed:")
    assert key != push_events.event_key("owner_member_accepted_or_role_changed", "y" * 200)


# --- Время и идемпотентность ----------------------------------------------


def test_scheduled_at_is_today_notify_time_when_future_else_now() -> None:
    now = MORNING  # 09:00 MSK
    assert push_events.scheduled_at_for("09:30", now) == datetime(2026, 12, 21, 6, 30, tzinfo=UTC)
    assert push_events.scheduled_at_for("09:00", now) == now
    assert push_events.scheduled_at_for("08:00", now) == now


def test_instant_event_requires_enabled_setting_and_active_subscription(
    db_session: Session,
) -> None:
    owner, org_id = owner_with_org(db_session)
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.OWNER_INVOICE_ISSUED_OR_PAID, is_enabled=False)
    assert (
        push_events.queue_event_for_organization(
            db_session,
            org_id,
            push_events.OWNER_INVOICE_ISSUED_OR_PAID,
            "issued:1",
            now=MORNING,
        )
        == 0
    )

    enable(db_session, owner, push_events.OWNER_INVOICE_ISSUED_OR_PAID, is_enabled=True)
    other_owner = create_user(db_session, email="other@example.com")
    other_org, _ = organizations_for(db_session, other_owner, role="owner")
    assert (
        push_events.queue_event_for_organization(
            db_session, other_org.id, push_events.OWNER_INVOICE_ISSUED_OR_PAID, "issued:1"
        )
        == 0
    )
    assert not deliveries(db_session)

    # Без активной подписки доставка не создаётся.
    unsubscribed, unsubscribed_org = owner_with_org(db_session, "nosub@example.com")
    enable(db_session, unsubscribed, push_events.OWNER_INVOICE_ISSUED_OR_PAID)
    assert (
        push_events.queue_event_for_organization(
            db_session,
            unsubscribed_org,
            push_events.OWNER_INVOICE_ISSUED_OR_PAID,
            "issued:1",
            now=MORNING,
        )
        == 0
    )


def test_instant_event_is_idempotent_and_member_is_manager(db_session: Session) -> None:
    owner, org_id = owner_with_org(db_session)
    legacy_member = add_colleague(db_session, org_id, email="legacy@example.com", role="member")
    commandant = add_colleague(db_session, org_id, email="com@example.com", role="commandant")
    for user in (owner, legacy_member, commandant):
        subscribe(db_session, user, suffix=str(user.id))
        enable(db_session, user, push_events.ADMIN_MANAGER_REPORTS_READY)
    # Владелец не входит в роли события, а member считается менеджером.
    created = push_events.queue_event_for_organization(
        db_session,
        org_id,
        push_events.ADMIN_MANAGER_REPORTS_READY,
        "ready:2026-12-21",
        now=MORNING,
    )
    assert created == 1
    rows = deliveries(db_session)
    assert [row.user_id for row in rows] == [legacy_member.id]
    row = rows[0]
    assert row.kind == push_events.ADMIN_MANAGER_REPORTS_READY
    assert row.chat_id is None
    assert row.push_subscription_id is not None
    assert row.title == "Все отчёты готовы"
    assert row.body == "Все отчёты за сегодня подтверждены"
    assert row.status == "pending"
    assert aware(row.scheduled_at or MORNING) == MORNING

    # Повторный вызов хука не создаёт вторую доставку.
    assert (
        push_events.queue_event_for_organization(
            db_session,
            org_id,
            push_events.ADMIN_MANAGER_REPORTS_READY,
            "ready:2026-12-21",
            now=MORNING,
        )
        == 0
    )
    assert len(deliveries(db_session)) == 1


def test_organization_event_prefetches_settings_and_subscriptions_once(
    db_session: Session,
) -> None:
    """Настройки и подписки сотрудников организации читаются пачкой, без N+1."""
    _owner, org_id = owner_with_org(db_session)
    colleagues = [
        add_colleague(db_session, org_id, email=f"manager-{i}@example.com", role="manager")
        for i in range(4)
    ]
    for user in colleagues:
        subscribe(db_session, user, suffix=str(user.id))
        enable(db_session, user, push_events.ADMIN_MANAGER_REPORTS_READY)

    statements: list[str] = []

    def capture(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    engine = db_session.get_bind()
    sqlalchemy_event.listen(engine, "before_cursor_execute", capture)
    try:
        created = push_events.queue_event_for_organization(
            db_session,
            org_id,
            push_events.ADMIN_MANAGER_REPORTS_READY,
            "batch",
            now=MORNING,
        )
    finally:
        sqlalchemy_event.remove(engine, "before_cursor_execute", capture)

    assert created == 4
    assert sum("FROM push_event_settings" in sql for sql in statements) == 1
    assert sum("FROM push_subscriptions" in sql for sql in statements) == 1


def test_due_events_prefetches_memberships_and_subscriptions_once(
    db_session: Session,
) -> None:
    """Тик ежедневных событий читает членства и подписки пачками, без N+1."""
    owner, org_id = owner_with_org(db_session)
    organization = db_session.get(Organization, org_id)
    assert organization is not None
    give_tariff(db_session, organization, ends_at=MORNING + timedelta(days=5))
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.OWNER_SUBSCRIPTION_EXPIRING)
    colleagues = [
        add_colleague(db_session, org_id, email=f"manager-{i}@example.com", role="manager")
        for i in range(4)
    ]
    for user in colleagues:
        subscribe(db_session, user, suffix=str(user.id))
        enable(db_session, user, push_events.MANAGER_COMMANDANT_ARRIVAL_PLAN)

    statements: list[str] = []

    def capture(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    engine = db_session.get_bind()
    sqlalchemy_event.listen(engine, "before_cursor_execute", capture)
    try:
        created = push_events.process_due_events(db_session, now=MORNING)
    finally:
        sqlalchemy_event.remove(engine, "before_cursor_execute", capture)

    assert created == 1
    assert sum("FROM organization_members" in sql for sql in statements) == 1
    assert sum("FROM push_subscriptions" in sql for sql in statements) == 1


def test_instant_event_uses_future_notify_time_and_past_time_uses_now(
    db_session: Session,
) -> None:
    owner, org_id = owner_with_org(db_session)
    subscribe(db_session, owner)
    enable(
        db_session,
        owner,
        push_events.OWNER_INVOICE_ISSUED_OR_PAID,
        notify_time="09:30",
    )
    assert (
        push_events.queue_event_for_organization(
            db_session,
            org_id,
            push_events.OWNER_INVOICE_ISSUED_OR_PAID,
            "issued:10",
            now=MORNING,
        )
        == 1
    )
    row = deliveries(db_session)[0]
    assert aware(row.scheduled_at or MORNING) == datetime(2026, 12, 21, 6, 30, tzinfo=UTC)

    enable(
        db_session,
        owner,
        push_events.OWNER_INVOICE_ISSUED_OR_PAID,
        notify_time="08:00",
    )
    assert (
        push_events.queue_event_for_organization(
            db_session,
            org_id,
            push_events.OWNER_INVOICE_ISSUED_OR_PAID,
            "issued:11",
            now=MORNING,
        )
        == 1
    )
    second = deliveries(db_session)[1]
    assert aware(second.scheduled_at or MORNING) == MORNING


def test_user_event_goes_only_to_addressed_commandant(db_session: Session) -> None:
    owner, org_id = owner_with_org(db_session)
    first = add_colleague(db_session, org_id, email="first@example.com", role="commandant")
    second = add_colleague(db_session, org_id, email="second@example.com", role="commandant")
    for user in (first, second):
        subscribe(db_session, user, suffix=str(user.id))
        enable(db_session, user, push_events.COMMANDANT_APPOINTED)
    created = push_events.queue_event_for_user(
        db_session,
        first.id,
        push_events.COMMANDANT_APPOINTED,
        "curator:1:1:uuid",
        organization_id=org_id,
        now=MORNING,
    )
    assert created == 1
    rows = deliveries(db_session)
    assert [row.user_id for row in rows] == [first.id]
    assert rows[0].title == "Назначение комендантом"
    assert rows[0].body == "Вы назначены комендантом общежития"

    # Пользователь не с ролью события (владелец) доставку не получает.
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.COMMANDANT_APPOINTED)
    assert (
        push_events.queue_event_for_user(
            db_session,
            owner.id,
            push_events.COMMANDANT_APPOINTED,
            "curator:1:owner:uuid",
            organization_id=org_id,
        )
        == 0
    )


# --- Отправка очереди по времени ------------------------------------------


def test_send_pending_pushes_skips_future_scheduled_at(
    db_session: Session, push_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, _ = owner_with_org(db_session)
    subscription = subscribe(db_session, owner)
    rows = [
        NotificationDelivery(
            user_id=owner.id,
            chat_id=None,
            push_subscription_id=subscription.id,
            kind="event",
            event_key="event:immediate",
            title="Сразу",
            body="Текст 1",
            status="pending",
            scheduled_at=None,
        ),
        NotificationDelivery(
            user_id=owner.id,
            chat_id=None,
            push_subscription_id=subscription.id,
            kind="event",
            event_key="event:past",
            title="Наступило",
            body="Текст 2",
            status="pending",
            scheduled_at=MORNING - timedelta(minutes=1),
        ),
        NotificationDelivery(
            user_id=owner.id,
            chat_id=None,
            push_subscription_id=subscription.id,
            kind="event",
            event_key="event:future",
            title="Позже",
            body="Текст 3",
            status="pending",
            scheduled_at=MORNING + timedelta(hours=1),
        ),
    ]
    db_session.add_all(rows)
    db_session.commit()
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        notifications_push.push_client, "send_push", lambda **kwargs: calls.append(kwargs) or True
    )

    sent, failed = notifications_push.send_pending_pushes(db_session, now=MORNING)

    assert (sent, failed) == (2, 0)
    assert [call["title"] for call in calls] == ["Сразу", "Наступило"]
    db_session.expire_all()
    future = db_session.get(NotificationDelivery, rows[2].id)
    assert future is not None and future.status == "pending"
    assert db_session.get(NotificationDelivery, rows[0].id).status == "sent"  # type: ignore[union-attr]


# --- Ежедневные события ----------------------------------------------------


def test_daily_subscription_expiring_fires_once_per_day_at_notify_time(
    db_session: Session,
) -> None:
    owner, org_id = owner_with_org(db_session)
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.OWNER_SUBSCRIPTION_EXPIRING, notify_time="09:00")

    # У организации действующий тариф, который кончается через 5 дней.
    organization = db_session.get(Organization, org_id)
    assert organization is not None
    give_tariff(db_session, organization, ends_at=MORNING + timedelta(days=5))

    assert push_events.process_due_events(db_session, now=BEFORE_MORNING) == 0
    assert push_events.process_due_events(db_session, now=MORNING) == 1
    rows = deliveries(db_session)
    assert len(rows) == 1
    assert rows[0].kind == push_events.OWNER_SUBSCRIPTION_EXPIRING
    assert rows[0].event_key == "event:owner_subscription_expiring:2026-12-21"
    assert aware(rows[0].scheduled_at or MORNING) == MORNING

    # Повторный тик в тот же день не дублирует доставку.
    assert push_events.process_due_events(db_session, now=MORNING) == 0
    assert len(deliveries(db_session)) == 1

    # На следующий день событие срабатывает снова, если срок ещё не кончился.
    assert push_events.process_due_events(db_session, now=NEXT_DAY) == 1
    assert len(deliveries(db_session)) == 2


def test_daily_subscription_expiring_fires_on_active_trial_only(
    db_session: Session,
) -> None:
    owner = create_user(
        db_session,
        email="owner@example.com",
        trial_active=False,
        trial_ends_at=MORNING + timedelta(days=5),
    )
    organizations_for(db_session, owner, role="owner")
    # Без тарифа идёт пробный период, до конца которого не больше 14 дней.
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.OWNER_SUBSCRIPTION_EXPIRING)
    assert push_events.process_due_events(db_session, now=MORNING) == 1
    assert deliveries(db_session)[0].kind == push_events.OWNER_SUBSCRIPTION_EXPIRING

    # Без подписки событие не срабатывает.
    owner2 = create_user(
        db_session,
        email="owner2@example.com",
        trial_active=False,
        trial_ends_at=NEXT_DAY + timedelta(days=5),
    )
    organizations_for(db_session, owner2, role="owner")
    enable(db_session, owner2, push_events.OWNER_SUBSCRIPTION_EXPIRING)
    assert push_events.process_due_events(db_session, now=NEXT_DAY) == 1
    assert {row.user_id for row in deliveries(db_session)} == {owner.id}
    assert len(deliveries(db_session)) == 2


def test_daily_arrival_plan_event_by_role_and_dormitory(
    db_session: Session,
) -> None:
    _owner, org_id = owner_with_org(db_session)
    manager = add_colleague(db_session, org_id, email="manager@example.com", role="manager")
    curator = add_colleague(db_session, org_id, email="curator@example.com", role="commandant")
    other_commandant = add_colleague(
        db_session, org_id, email="other-com@example.com", role="commandant"
    )
    for user in (manager, curator, other_commandant):
        subscribe(db_session, user, suffix=str(user.id))
        enable(
            db_session,
            user,
            push_events.MANAGER_COMMANDANT_ARRIVAL_PLAN,
            notify_time="09:00",
        )
    dormitory = Dormitory(
        organization_id=org_id,
        name="Северное",
        client_name="Клиент",
        curator_id=curator.id,
    )
    db_session.add(dormitory)
    db_session.commit()
    person_id = "person-1"
    plan = ArrivalPlan(
        dormitory_id=dormitory.id,
        date=date(2026, 12, 21),
        count=1,
        names=["Иван"],
        people=[{"id": person_id, "full_name": "Иван", "custom_values": {}}],
    )
    db_session.add(plan)
    db_session.commit()

    created = push_events.process_due_events(db_session, now=MORNING)
    assert created == 2
    recipients = {row.user_id for row in deliveries(db_session)}
    assert recipients == {manager.id, curator.id}
    assert other_commandant.id not in recipients

    # Завтрашний план тоже срабатывает, но не больше раза в день на сотрудника.
    tomorrow = ArrivalPlan(
        dormitory_id=dormitory.id,
        date=date(2026, 12, 22),
        count=1,
        names=["Пётр"],
        people=[{"id": "person-2", "full_name": "Пётр", "custom_values": {}}],
    )
    db_session.add(tomorrow)
    db_session.commit()
    assert push_events.process_due_events(db_session, now=MORNING) == 0
    assert push_events.process_due_events(db_session, now=NEXT_DAY) == 2

    # Переехавший человек не считается активным в плане.
    moved = ArrivalPlan(
        dormitory_id=dormitory.id,
        date=date(2026, 12, 23),
        count=1,
        names=["Олег"],
        people=[{"id": "person-3", "full_name": "Олег", "custom_values": {}}],
    )
    db_session.add(moved)
    db_session.flush()
    db_session.add(
        ArrivalVisit(
            plan_id=moved.id,
            person_id="person-3",
            lineage_id="person-3",
            status="moved",
        )
    )
    db_session.commit()
    assert push_events.process_due_events(db_session, now=DAY_AFTER) == 0


def test_worker_tick_processes_due_events_and_sends_them(
    db_session: Session, push_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, org_id = owner_with_org(db_session)
    organization = db_session.get(Organization, org_id)
    assert organization is not None
    give_tariff(db_session, organization, ends_at=MORNING + timedelta(days=5))
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.OWNER_SUBSCRIPTION_EXPIRING)
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        notifications_push.push_client,
        "send_push",
        lambda **kwargs: calls.append(kwargs) or True,
    )
    # Часы зафиксированы: без этого до 09:00 МСК тик не считает событие
    # наступившим и тест падает в зависимости от времени суток (#429, Б1).
    frozen = SimpleNamespace(now=lambda _tz: MORNING)
    monkeypatch.setattr(push_events, "datetime", frozen)
    monkeypatch.setattr(notifications_push, "datetime", frozen)

    push_events.run_push_tick()

    db_session.expire_all()
    rows = deliveries(db_session, owner)
    assert len(rows) == 1
    assert rows[0].kind == push_events.OWNER_SUBSCRIPTION_EXPIRING
    assert rows[0].status == "sent"
    assert calls and calls[0]["title"] == "Пробный период или тариф заканчивается"


def test_lifespan_does_not_start_workers_with_non_postgres_session_factory(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Фоновые воркеры не стартуют, если фабрика сессий не PostgreSQL (#429, Б1).

    В контейнере `main.engine` смотрит в PostgreSQL из `DATABASE_URL`, а тесты
    подменяют `db.SessionLocal` на SQLite. Воркер, поднятый по одному только
    `main.engine`, читал бы SQLite-сессию теста из чужого потока.
    """
    started: list[str] = []

    async def fake_worker(_stop: object) -> None:
        started.append("worker")

    monkeypatch.setattr(main_module, "process_import_queue", fake_worker)
    monkeypatch.setattr(main_module, "process_personnel_import_queue", fake_worker)
    monkeypatch.setattr(push_events, "process_push_worker", fake_worker)
    monkeypatch.setattr(main_module, "cancel_unfinished_imports", lambda: started.append("cancel"))

    class PostgresDialect:
        name = "postgresql"

    class PostgresEngine:
        dialect = PostgresDialect()

    assert db_engine.dialect.name == "sqlite"
    assert db_module.session_dialect_name() == "sqlite"
    monkeypatch.setattr(main_module, "engine", PostgresEngine())

    with TestClient(app):
        pass

    assert started == []


# --- Хуки основных ручек ---------------------------------------------------


def test_invoice_issued_and_paid_hooks(client: TestClient, db_session: Session) -> None:
    owner = create_user(db_session, email="owner@example.com")
    organization, _ = organizations_for(
        db_session, owner, role="owner", name="ООО Ромашка", inn="7707083893"
    )
    assert login(client, owner.email).status_code == 200
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.OWNER_INVOICE_ISSUED_OR_PAID)

    tariff_row = add_tariff(db_session)
    created = client.post(
        "/api/billing/invoices",
        json={"tariff_id": tariff_row.id, "offer_accepted": True},
    )
    assert created.status_code == 201, created.text
    invoice_id = created.json()["id"]
    rows = deliveries(db_session, owner)
    assert len(rows) == 1
    assert rows[0].kind == push_events.OWNER_INVOICE_ISSUED_OR_PAID
    assert rows[0].event_key == f"event:owner_invoice_issued_or_paid:issued:{invoice_id}"
    assert rows[0].body == "Счёт выставлен"

    paid = client.patch(f"/api/billing/invoices/{invoice_id}", json={"status": "paid"})
    assert paid.status_code == 200, paid.text
    db_session.expire_all()
    rows = deliveries(db_session, owner)
    assert len(rows) == 2
    assert rows[1].event_key == f"event:owner_invoice_issued_or_paid:paid:{invoice_id}"
    assert rows[1].body == "Счёт оплачен"
    assert organization.id == owner.active_organization_id


def test_activation_of_invited_employee_notifies_owner_and_admins(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, email="owner@example.com")
    organization, _ = organizations_for(db_session, owner, role="owner")
    admin = add_colleague(db_session, organization.id, email="admin@example.com", role="admin")
    invited = create_user(db_session, email="invited@example.com", is_active=False)
    db_session.add(
        OrganizationMember(organization_id=organization.id, user_id=invited.id, role="commandant")
    )
    invited.active_organization_id = organization.id
    token = "invited-token-value"
    db_session.add(
        ActivationToken(
            user_id=invited.id,
            kind="invitation",
            token_hash=hash_activation_token(token),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )
    db_session.commit()
    for user in (owner, admin):
        subscribe(db_session, user, suffix=str(user.id))
    enable(db_session, owner, push_events.OWNER_MEMBER_ACCEPTED_OR_ROLE_CHANGED)
    enable(db_session, admin, push_events.ADMIN_MEMBER_ACCEPTED)

    response = client.post(
        "/api/auth/activate",
        json={
            "token": token,
            "password": "invited-password-1",
            "consent": True,
            "terms_accepted": True,
        },
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    owner_rows = deliveries(db_session, owner)
    admin_rows = deliveries(db_session, admin)
    assert len(owner_rows) == 1
    assert owner_rows[0].kind == push_events.OWNER_MEMBER_ACCEPTED_OR_ROLE_CHANGED
    assert (
        owner_rows[0].event_key
        == f"event:owner_member_accepted_or_role_changed:accepted:{invited.id}"
    )
    assert owner_rows[0].body == "Сотрудник принял приглашение"
    assert len(admin_rows) == 1
    assert admin_rows[0].kind == push_events.ADMIN_MEMBER_ACCEPTED
    assert admin_rows[0].body == "Новый сотрудник принял приглашение"


def test_role_change_hook_notifies_owner(client: TestClient, db_session: Session) -> None:
    owner = create_user(db_session, email="owner@example.com")
    organization, _ = organizations_for(db_session, owner, role="owner")
    colleague = add_colleague(
        db_session, organization.id, email="colleague@example.com", role="commandant"
    )
    membership = db_session.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization.id,
            OrganizationMember.user_id == colleague.id,
        )
    )
    assert membership is not None
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.OWNER_MEMBER_ACCEPTED_OR_ROLE_CHANGED)
    assert login(client, owner.email).status_code == 200
    roles = client.get("/api/organization/roles").json()["roles"]
    manager_role_id = next(item["id"] for item in roles if item["name"] == "Менеджер")
    commandant_role_id = next(item["id"] for item in roles if item["name"] == "Комендант")

    response = client.patch(
        f"/api/organization/members/{membership.id}", json={"role_id": manager_role_id}
    )
    assert response.status_code == 200, response.text
    rows = deliveries(db_session, owner)
    assert len(rows) == 1
    assert rows[0].kind == push_events.OWNER_MEMBER_ACCEPTED_OR_ROLE_CHANGED
    assert rows[0].event_key == f"event:owner_member_accepted_or_role_changed:role:{membership.id}"
    assert len(rows[0].event_key) <= 80
    assert rows[0].body == "Роль сотрудника изменена"

    # Повторная смена роли тому же сотруднику не плодит одинаковые доставки.
    assert (
        client.patch(
            f"/api/organization/members/{membership.id}", json={"role_id": commandant_role_id}
        ).status_code
        == 200
    )
    db_session.expire_all()
    assert len(deliveries(db_session, owner)) == 1


def test_reports_ready_hook_fires_only_when_all_active_dormitories_ready(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = date(2026, 12, 21)
    monkeypatch.setattr(report_readiness_module, "today_moscow", lambda: day)
    owner = create_user(db_session, email="owner@example.com")
    organization, _ = organizations_for(db_session, owner, role="owner")
    admin = add_colleague(db_session, organization.id, email="admin@example.com", role="admin")
    manager = add_colleague(
        db_session, organization.id, email="manager@example.com", role="manager"
    )
    for user in (admin, manager):
        subscribe(db_session, user, suffix=str(user.id))
        enable(db_session, user, push_events.ADMIN_MANAGER_REPORTS_READY)
    assert login(client, owner.email).status_code == 200
    for name in ("Северное", "Южное"):
        assert (
            client.post(
                "/api/dormitories",
                json={"name": name, "client_name": "Клиент", "tabs": []},
            ).status_code
            == 201
        )
    dormitories = list(
        db_session.scalars(select(Dormitory).where(Dormitory.organization_id == organization.id))
    )
    first, second = dormitories[0], dormitories[1]
    archived = Dormitory(
        organization_id=organization.id,
        name="Архивное",
        client_name="Клиент",
        is_archived=True,
    )
    db_session.add(archived)
    db_session.commit()

    payload = {"report_date": day.isoformat(), "is_ready": True}
    assert (
        client.put(f"/api/dormitories/{first.id}/report-readiness", json=payload).status_code == 200
    )
    assert not deliveries(db_session, admin)
    assert not deliveries(db_session, manager)

    assert (
        client.put(f"/api/dormitories/{second.id}/report-readiness", json=payload).status_code
        == 200
    )
    db_session.expire_all()
    for user in (admin, manager):
        rows = deliveries(db_session, user)
        assert len(rows) == 1
        assert rows[0].kind == push_events.ADMIN_MANAGER_REPORTS_READY
        assert rows[0].event_key == "event:admin_manager_reports_ready:ready:2026-12-21"
        assert rows[0].body == "Все отчёты за сегодня подтверждены"
    assert not deliveries(db_session, owner)


def test_commandant_appointed_hook_notifies_only_new_curator(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, email="owner@example.com")
    organization, _ = organizations_for(db_session, owner, role="owner")
    commandant = add_colleague(
        db_session, organization.id, email="com@example.com", role="commandant"
    )
    subscribe(db_session, commandant)
    enable(db_session, commandant, push_events.COMMANDANT_APPOINTED)
    dormitory = Dormitory(organization_id=organization.id, name="Северное", client_name="Клиент")
    db_session.add(dormitory)
    db_session.commit()
    assert login(client, owner.email).status_code == 200

    url = f"/api/dormitories/{dormitory.id}/curator"
    response = client.put(url, json={"curator_id": commandant.id})
    assert response.status_code == 200, response.text
    rows = deliveries(db_session, commandant)
    assert len(rows) == 1
    assert rows[0].kind == push_events.COMMANDANT_APPOINTED
    assert rows[0].body == "Вы назначены комендантом общежития"
    assert rows[0].event_key == f"event:commandant_appointed:curator:{dormitory.id}:{commandant.id}"

    # Повторное назначение того же куратора события не создаёт.
    assert client.put(url, json={"curator_id": commandant.id}).status_code == 200
    assert len(deliveries(db_session, commandant)) == 1

    # Снятие и повторное назначение того же куратора тоже не дублирует доставку.
    assert client.put(url, json={"curator_id": None}).status_code == 200
    assert client.put(url, json={"curator_id": commandant.id}).status_code == 200
    db_session.expire_all()
    assert len(deliveries(db_session, commandant)) == 1


def test_inflow_from_other_dormitory_hook_notifies_other_commandant(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Хук проверяется отдельно от правила занятости: в рабочем сценарии карточка
    # с проживанием в другом общежитии обычно отсекается раньше, а сам хук
    # обязан сработать, если строка всё-таки создана.
    monkeypatch.setattr(inflow_api, "require_not_occupied", lambda *args, **kwargs: None)
    owner = create_user(db_session, email="owner@example.com")
    organization, _ = organizations_for(db_session, owner, role="owner")
    commandant = add_colleague(
        db_session, organization.id, email="com@example.com", role="commandant"
    )
    subscribe(db_session, commandant)
    enable(db_session, commandant, push_events.COMMANDANT_INFLOW_FROM_OTHER_DORMITORY)
    assert login(client, owner.email).status_code == 200

    first = client.post(
        "/api/dormitories",
        json={"name": "Северное", "client_name": "Клиент"},
    )
    second = client.post(
        "/api/dormitories",
        json={"name": "Южное", "client_name": "Клиент"},
    )
    assert first.status_code == 201 and second.status_code == 201
    first_id, second_id = first.json()["id"], second.json()["id"]
    dormitory = db_session.get(Dormitory, first_id)
    assert dormitory is not None
    dormitory.curator_id = commandant.id
    db_session.add(
        Hostel(dormitory_id=second_id, name="Корпус 1", active_from_month=date(2026, 10, 1))
    )
    db_session.commit()

    created_employee = client.post(
        "/api/personnel/employees",
        json={"full_name": "Петров Пётр Петрович", "personnel_number": "Т-429"},
    )
    assert created_employee.status_code == 201, created_employee.text
    employee_id = created_employee.json()["employee_id"]
    db_session.add(
        Resident(
            employee_id=employee_id,
            dormitory_id=first_id,
            full_name="Петров Пётр Петрович",
        )
    )
    db_session.commit()
    assert db_session.get(Employee, employee_id) is not None

    form_response = client.get(f"/api/dormitories/{second_id}/inflow/entry-form?month=2026-10-01")
    assert form_response.status_code == 200, form_response.text
    definition = form_response.json()
    cells = {
        str(col["id"]): "Петров Пётр Петрович" if col.get("builtin_key") == "full_name" else None
        for col in definition["columns"]
    }
    response = client.post(
        f"/api/dormitories/{second_id}/inflow/entries",
        json={
            "month": definition["month"],
            "schema_token": definition["schema_token"],
            "values": cells,
            "employee_id": employee_id,
        },
    )
    assert response.status_code == 201, response.text
    row_id = response.json()["id"]
    rows = deliveries(db_session, commandant)
    assert len(rows) == 1
    assert rows[0].kind == push_events.COMMANDANT_INFLOW_FROM_OTHER_DORMITORY
    assert rows[0].event_key == f"event:commandant_inflow_from_other_dormitory:inflow:{row_id}"
    assert rows[0].body == "В приток добавлен сотрудник из другого общежития"

    # Сотрудник только из этого же общежития события не порождает.
    other_employee = client.post(
        "/api/personnel/employees",
        json={"full_name": "Иванов Иван Иванович", "personnel_number": "Т-430"},
    ).json()["employee_id"]
    db_session.add(
        Resident(
            employee_id=other_employee,
            dormitory_id=second_id,
            full_name="Иванов Иван Иванович",
        )
    )
    db_session.commit()
    assert (
        push_events.queue_inflow_other_dormitory(
            db_session,
            organization_id=organization.id,
            new_dormitory_id=second_id,
            row_id=999999,
            employee_id=other_employee,
        )
        == 0
    )
    assert len(deliveries(db_session, commandant)) == 1


def test_inflow_hook_ignores_curator_without_commandant_role(
    db_session: Session,
) -> None:
    owner, org_id = owner_with_org(db_session)
    other_dorm = Dormitory(
        organization_id=org_id,
        name="Южное",
        client_name="Клиент",
        curator_id=owner.id,
    )
    target_dorm = Dormitory(organization_id=org_id, name="Северное", client_name="Клиент")
    db_session.add_all([other_dorm, target_dorm])
    db_session.commit()
    employee = Employee(full_name="Петров", organization_id=org_id)
    db_session.add(employee)
    db_session.flush()
    db_session.add(
        Resident(employee_id=employee.id, dormitory_id=other_dorm.id, full_name="Петров")
    )
    db_session.commit()
    subscribe(db_session, owner)
    enable(db_session, owner, push_events.COMMANDANT_INFLOW_FROM_OTHER_DORMITORY)
    assert (
        push_events.queue_inflow_other_dormitory(
            db_session,
            organization_id=org_id,
            new_dormitory_id=target_dorm.id,
            row_id=1,
            employee_id=employee.id,
        )
        == 0
    )
    assert not deliveries(db_session, owner)
