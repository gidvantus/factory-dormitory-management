"""Push-события кабинета: каталог, настройки и постановка доставок.

Набор событий фиксирован и привязан к ролям организации. Владелец с правом
`push_notifications` включает событие сотруднику и задаёт время `HH:MM` по
Москве; доставка идёт существующей очередью браузерных пушей
(`notification_deliveries` + `push_subscriptions`), отправляет её
`app/notifications_push.py::send_pending_pushes`.

Правила времени:

* мгновенное событие ставит `scheduled_at` на сегодняшний `notify_time`, если
  этот момент ещё впереди, иначе — на `now`;
* ежедневное событие срабатывает в тике воркера после `notify_time` и не больше
  одного раза в день на сотрудника — ключ идемпотентности включает дату.

Без активной подписки браузера или при выключенной настройке доставка не
создаётся. Хуки основных ручек вызывают `safe_*`-обёртки после коммита: ошибка
рассылки гасится, в лог идёт только тип ошибки, ответ ручки не ломается.
"""

import asyncio
import hashlib
import logging
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import db as database
from app import notifications_push
from app.arrival_settings import active_people
from app.config import get_settings
from app.models.arrival_plan import ArrivalPlan
from app.models.dormitory import Dormitory
from app.models.organization import OrganizationMember
from app.models.push import PushEventSetting, PushSubscription
from app.models.report_readiness import ReportReadiness
from app.models.resident import Resident
from app.models.telegram import DELIVERY_PENDING, NotificationDelivery
from app.models.user import User
from app.personnel import group_ids
from app.subscription import subscription_state
from app.trial import trial_state

logger = logging.getLogger(__name__)

MOSCOW = ZoneInfo("Europe/Moscow")

DEFAULT_NOTIFY_TIME = "09:00"
TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_EVENT_KEY_LENGTH = 80
EXPIRING_DAYS = 14

# Тексты отказов — часть контракта с клиентом: фронт показывает `detail`
# дословно и не переписывает.
EMPLOYEE_NOT_FOUND_DETAIL = "Сотрудник не найден"
EVENT_NOT_FOUND_DETAIL = "Событие не найдено"
EVENT_ROLE_MISMATCH_DETAIL = "Это событие недоступно для роли сотрудника"
INVALID_TIME_DETAIL = "Укажите время в формате ЧЧ:ММ"
OWNER_REQUIRED_DETAIL = "Недостаточно прав"

# Коды событий каталога.
OWNER_SUBSCRIPTION_EXPIRING = "owner_subscription_expiring"
OWNER_INVOICE_ISSUED_OR_PAID = "owner_invoice_issued_or_paid"
OWNER_MEMBER_ACCEPTED_OR_ROLE_CHANGED = "owner_member_accepted_or_role_changed"
ADMIN_MEMBER_ACCEPTED = "admin_member_accepted"
ADMIN_MANAGER_REPORTS_READY = "admin_manager_reports_ready"
MANAGER_COMMANDANT_ARRIVAL_PLAN = "manager_commandant_arrival_plan"
COMMANDANT_APPOINTED = "commandant_appointed"
COMMANDANT_INFLOW_FROM_OTHER_DORMITORY = "commandant_inflow_from_other_dormitory"


@dataclass(frozen=True)
class PushEvent:
    """Событие каталога: код, тексты и роли, которым оно доступно."""

    code: str
    title: str
    description: str
    roles: tuple[str, ...]
    daily: bool
    body: str


# Каталог фиксирован: порядок — как в постановке, роли — канонические
# (`member` добавляется к `manager` в `canonical_role`).
EVENTS: tuple[PushEvent, ...] = (
    PushEvent(
        code=OWNER_SUBSCRIPTION_EXPIRING,
        title="Пробный период или тариф заканчивается",
        description="Пробный период или тариф организации заканчивается в ближайшие 14 дней",
        roles=("owner",),
        daily=True,
        body="Пробный период или тариф организации заканчивается",
    ),
    PushEvent(
        code=OWNER_INVOICE_ISSUED_OR_PAID,
        title="Счёт организации выставлен или оплачен",
        description="Организации выставлен новый счёт или счёт оплачен",
        roles=("owner",),
        daily=False,
        body="Счёт выставлен или оплачен",
    ),
    PushEvent(
        code=OWNER_MEMBER_ACCEPTED_OR_ROLE_CHANGED,
        title="Сотрудник принял приглашение или сменилась роль",
        description="Сотрудник активировал кабинет по приглашению или его роль изменена",
        roles=("owner",),
        daily=False,
        body="Сотрудник принял приглашение или сменилась роль",
    ),
    PushEvent(
        code=ADMIN_MEMBER_ACCEPTED,
        title="Новый сотрудник принял приглашение",
        description="Сотрудник активировал кабинет по приглашению",
        roles=("admin",),
        daily=False,
        body="Новый сотрудник принял приглашение",
    ),
    PushEvent(
        code=ADMIN_MANAGER_REPORTS_READY,
        title="Все отчёты готовы",
        description="Все отчёты за сегодня подтверждены",
        roles=("admin", "manager"),
        daily=False,
        body="Все отчёты за сегодня подтверждены",
    ),
    PushEvent(
        code=MANAGER_COMMANDANT_ARRIVAL_PLAN,
        title="План заездов на сегодня и завтра",
        description="В плане заездов есть сотрудник на сегодня или завтра",
        roles=("manager", "commandant"),
        daily=True,
        body="В плане заездов есть сотрудник на сегодня или завтра",
    ),
    PushEvent(
        code=COMMANDANT_APPOINTED,
        title="Назначение комендантом",
        description="Вы назначены комендантом общежития",
        roles=("commandant",),
        daily=False,
        body="Вы назначены комендантом общежития",
    ),
    PushEvent(
        code=COMMANDANT_INFLOW_FROM_OTHER_DORMITORY,
        title="Сотрудник из другого общежития в притоке",
        description="В приток добавлен сотрудник из другого общежития",
        roles=("commandant",),
        daily=False,
        body="В приток добавлен сотрудник из другого общежития",
    ),
)

EVENTS_BY_CODE: dict[str, PushEvent] = {event.code: event for event in EVENTS}
DAILY_EVENT_CODES: tuple[str, ...] = tuple(event.code for event in EVENTS if event.daily)


def event_by_code(code: str) -> PushEvent | None:
    """Событие каталога по коду. `None` — такого события нет."""
    return EVENTS_BY_CODE.get(code)


def canonical_role(role: str | None) -> str | None:
    """Роль для проверки доступа к событию: устаревшее `member` — это менеджер."""
    return "manager" if role == "member" else role


def event_for_role(event: PushEvent, role: str | None) -> bool:
    """Доступно ли событие роли (с учётом `member → manager`)."""
    return canonical_role(role) in event.roles


def events_for_role(role: str | None) -> list[PushEvent]:
    """События каталога, доступные роли, в порядке каталога."""
    return [event for event in EVENTS if event_for_role(event, role)]


def valid_notify_time(value: str) -> bool:
    """Строка `HH:MM` в допустимых границах суток."""
    return bool(TIME_PATTERN.fullmatch(value))


def _as_utc(value: datetime) -> datetime:
    """SQLite отдаёт naive datetime: считаем его UTC, иначе сравнение падает."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _time_minutes(value: str) -> int:
    hour, minute = value.split(":", 1)
    return int(hour) * 60 + int(minute)


def moscow_now(now: datetime | None = None) -> datetime:
    """Момент в поясе Москвы. Наивное значение считается UTC."""
    return _as_utc(now or datetime.now(UTC)).astimezone(MOSCOW)


def _notify_moment(notify_time: str, now: datetime) -> datetime:
    """Сегодняшний `notify_time` по Москве в UTC для момента `now`."""
    msk = moscow_now(now)
    hour, minute = (int(part) for part in notify_time.split(":", 1))
    target = msk.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target.astimezone(UTC)


def scheduled_at_for(notify_time: str, now: datetime | None = None) -> datetime:
    """Когда отправить мгновенное событие.

    Сегодняшний `notify_time` по Москве, если он ещё впереди, иначе — `now`.
    Возвращается момент в UTC: колонка `scheduled_at` — `timestamptz`.
    """
    moment = _as_utc(now or datetime.now(UTC))
    target = _notify_moment(notify_time, moment)
    return target if target > moment else moment


def event_key(code: str, occurrence: str) -> str:
    """Ключ идемпотентности доставки не длиннее 80 символов.

    Обычный вид — `event:<code>:<occurrence>`. Слишком длинный occurrence
    сворачивается в короткий sha1-хеш, код события остаётся читаемым.
    """
    key = f"event:{code}:{occurrence}"
    if len(key) <= MAX_EVENT_KEY_LENGTH:
        return key
    digest = hashlib.sha1(occurrence.encode("utf-8")).hexdigest()[:16]
    short = f"event:{code}:{digest}"
    if len(short) <= MAX_EVENT_KEY_LENGTH:
        return short
    return f"event:{digest}"


def _active_subscription(db: Session, user_id: int) -> PushSubscription | None:
    return db.scalar(
        select(PushSubscription).where(
            PushSubscription.user_id == user_id,
            PushSubscription.is_active.is_(True),
        )
    )


def _active_subscriptions_for(db: Session, user_ids: list[int]) -> dict[int, PushSubscription]:
    """Активные подписки списка сотрудников одним запросом."""
    if not user_ids:
        return {}
    rows = db.scalars(
        select(PushSubscription).where(
            PushSubscription.user_id.in_(user_ids),
            PushSubscription.is_active.is_(True),
        )
    )
    result: dict[int, PushSubscription] = {}
    for row in rows:
        result.setdefault(row.user_id, row)
    return result


def _membership(db: Session, organization_id: int, user_id: int) -> OrganizationMember | None:
    return db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
            OrganizationMember.deactivated_at.is_(None),
        )
    )


def _memberships_for_users(
    db: Session, user_ids: list[int]
) -> dict[tuple[int, int], OrganizationMember]:
    """Членства списка сотрудников одним запросом; ключ — `(organization_id, user_id)`."""
    if not user_ids:
        return {}
    rows = db.scalars(select(OrganizationMember).where(OrganizationMember.user_id.in_(user_ids)))
    return {(row.organization_id, row.user_id): row for row in rows}


def organization_employees(db: Session, organization_id: int) -> list[tuple[User, str]]:
    """Активные участники организации с ролью, по ФИО и номеру пользователя."""
    rows = db.execute(
        select(User, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.deactivated_at.is_(None),
            User.is_active.is_(True),
        )
        .order_by(User.full_name, User.id)
    ).all()
    return [(user, role or "") for user, role in rows]


def active_employee(db: Session, organization_id: int, employee_id: int) -> tuple[User, str] | None:
    """Активный участник именно этой организации. `None` — не найден или чужая."""
    row = db.execute(
        select(User, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == employee_id,
            OrganizationMember.deactivated_at.is_(None),
            User.is_active.is_(True),
        )
    ).first()
    if row is None:
        return None
    user, role = row
    return user, role or ""


def is_subscribed(db: Session, user_id: int) -> bool:
    """Есть ли у пользователя активная подписка на браузерные пуши."""
    return _active_subscription(db, user_id) is not None


def _notify_time_for(db: Session, user_id: int, event_code: str) -> str | None:
    """Время настройки, если событие включено сотруднику; иначе `None`."""
    setting = db.scalar(
        select(PushEventSetting).where(
            PushEventSetting.user_id == user_id,
            PushEventSetting.event_code == event_code,
        )
    )
    if setting is None or not setting.is_enabled:
        return None
    return setting.notify_time if valid_notify_time(setting.notify_time) else DEFAULT_NOTIFY_TIME


def _notify_times_for(db: Session, user_ids: list[int], event_code: str) -> dict[int, str]:
    """Время включённых настроек события для списка сотрудников одним запросом."""
    if not user_ids:
        return {}
    rows = db.scalars(
        select(PushEventSetting).where(
            PushEventSetting.user_id.in_(user_ids),
            PushEventSetting.event_code == event_code,
            PushEventSetting.is_enabled.is_(True),
        )
    )
    return {
        row.user_id: (
            row.notify_time if valid_notify_time(row.notify_time) else DEFAULT_NOTIFY_TIME
        )
        for row in rows
    }


def _add_delivery(
    db: Session,
    *,
    user_id: int,
    event: PushEvent,
    subscription: PushSubscription,
    occurrence: str,
    body: str | None,
    scheduled_at: datetime,
) -> bool:
    """Поставить строку очереди, если такой ключ уже не стоит. Без коммита."""
    key = event_key(event.code, occurrence)
    existing = db.scalar(
        select(NotificationDelivery.id).where(
            NotificationDelivery.user_id == user_id,
            NotificationDelivery.event_key == key,
        )
    )
    if existing is not None:
        return False
    db.add(
        NotificationDelivery(
            user_id=user_id,
            chat_id=None,
            push_subscription_id=subscription.id,
            kind=event.code,
            event_key=key,
            title=event.title,
            body=body if body is not None else event.body,
            status=DELIVERY_PENDING,
            scheduled_at=scheduled_at,
        )
    )
    return True


def _active_members_with_roles(
    db: Session, organization_id: int, roles: tuple[str, ...]
) -> list[tuple[User, str]]:
    """Активные участники организации с ролью из списка (`member` → менеджер)."""
    db_roles = set(roles)
    if "manager" in db_roles:
        db_roles.add("member")
    rows = db.execute(
        select(User, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.deactivated_at.is_(None),
            User.is_active.is_(True),
            OrganizationMember.role.in_(db_roles),
        )
        .order_by(User.id)
    ).all()
    return [(user, role or "") for user, role in rows]


def queue_event_for_organization(
    db: Session,
    organization_id: int,
    code: str,
    occurrence: str,
    *,
    body: str | None = None,
    now: datetime | None = None,
) -> int:
    """Поставить мгновенное событие активным участникам организации.

    Получатели — участники с ролью события, включённой настройкой и активной
    подпиской. Возвращает число созданных доставок; коммитит, если что-то
    создано.
    """
    event = EVENTS_BY_CODE.get(code)
    if event is None:
        return 0
    moment = _as_utc(now or datetime.now(UTC))
    members = _active_members_with_roles(db, organization_id, event.roles)
    user_ids = [user.id for user, _role in members]
    notify_times = _notify_times_for(db, user_ids, code)
    subscriptions = _active_subscriptions_for(db, user_ids)
    created = 0
    for user, _role in members:
        notify_time = notify_times.get(user.id)
        if notify_time is None:
            continue
        subscription = subscriptions.get(user.id)
        if subscription is None:
            continue
        if _add_delivery(
            db,
            user_id=user.id,
            event=event,
            subscription=subscription,
            occurrence=occurrence,
            body=body,
            scheduled_at=scheduled_at_for(notify_time, moment),
        ):
            created += 1
    if created:
        db.commit()
    return created


def queue_event_for_user(
    db: Session,
    user_id: int,
    code: str,
    occurrence: str,
    *,
    organization_id: int | None = None,
    body: str | None = None,
    now: datetime | None = None,
) -> int:
    """Поставить мгновенное событие одному сотруднику.

    Роль берётся из организации (указанной или активной у пользователя).
    Возвращает `1`, если доставка создана, иначе `0`.
    """
    event = EVENTS_BY_CODE.get(code)
    if event is None:
        return 0
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return 0
    org_id = organization_id if organization_id is not None else user.active_organization_id
    if org_id is None:
        return 0
    membership = _membership(db, org_id, user_id)
    if membership is None or not event_for_role(event, membership.role):
        return 0
    notify_time = _notify_time_for(db, user_id, code)
    if notify_time is None:
        return 0
    subscription = _active_subscription(db, user_id)
    if subscription is None:
        return 0
    moment = _as_utc(now or datetime.now(UTC))
    created = _add_delivery(
        db,
        user_id=user_id,
        event=event,
        subscription=subscription,
        occurrence=occurrence,
        body=body,
        scheduled_at=scheduled_at_for(notify_time, moment),
    )
    if created:
        db.commit()
    return 1 if created else 0


def _subscription_expiring(db: Session, user: User, organization_id: int, moment: datetime) -> bool:
    """У организации владельца кончается тариф или идёт пробный период ≤ 14 дней."""
    state = subscription_state(db, organization_id, moment)
    if state.is_expiring:
        return True
    trial = trial_state(db, user, moment)
    return trial.is_active and trial.days_left <= EXPIRING_DAYS


def _arrival_plan_has_people(
    db: Session, organization_id: int, user: User, role: str, today: date
) -> bool:
    """В плане заездов на сегодня/завтра есть активные люди в общежитиях роли."""
    if role == "manager":
        query = select(Dormitory.id).where(
            Dormitory.organization_id == organization_id,
            Dormitory.is_archived.is_(False),
        )
    elif role == "commandant":
        query = select(Dormitory.id).where(
            Dormitory.organization_id == organization_id,
            Dormitory.is_archived.is_(False),
            Dormitory.curator_id == user.id,
        )
    else:
        return False
    dormitory_ids = list(db.scalars(query))
    if not dormitory_ids:
        return False
    plans = db.scalars(
        select(ArrivalPlan).where(
            ArrivalPlan.dormitory_id.in_(dormitory_ids),
            ArrivalPlan.date.in_((today, today + timedelta(days=1))),
        )
    )
    return any(active_people(plan) for plan in plans)


def _daily_condition(
    db: Session,
    event: PushEvent,
    user: User,
    membership: OrganizationMember,
    moment: datetime,
    today: date,
) -> bool:
    if event.code == OWNER_SUBSCRIPTION_EXPIRING:
        if canonical_role(membership.role) != "owner":
            return False
        return _subscription_expiring(db, user, membership.organization_id, moment)
    if event.code == MANAGER_COMMANDANT_ARRIVAL_PLAN:
        role = canonical_role(membership.role)
        if role is None:
            return False
        return _arrival_plan_has_people(db, membership.organization_id, user, role, today)
    return False


def process_due_events(db: Session, now: datetime | None = None) -> int:
    """Тик ежедневных событий: поставить всё, чьё время пришло.

    Перебирает включённые настройки ежедневных событий, у которых московское
    время ≥ `notify_time` и за сегодня доставки ещё нет, проверяет условие
    события и ставит доставку. Возвращает число созданных доставок.
    """
    moment = _as_utc(now or datetime.now(UTC))
    msk_now = moment.astimezone(MOSCOW)
    today = msk_now.date()
    current_minutes = msk_now.hour * 60 + msk_now.minute
    settings = list(
        db.execute(
            select(PushEventSetting, User)
            .join(User, User.id == PushEventSetting.user_id)
            .where(
                PushEventSetting.is_enabled.is_(True),
                PushEventSetting.event_code.in_(DAILY_EVENT_CODES),
                User.is_active.is_(True),
                User.active_organization_id.is_not(None),
            )
            .order_by(PushEventSetting.id)
        ).all()
    )
    user_ids = sorted({user.id for _setting, user in settings})
    memberships = _memberships_for_users(db, user_ids)
    subscriptions = _active_subscriptions_for(db, user_ids)
    created = 0
    for setting, user in settings:
        event = EVENTS_BY_CODE.get(setting.event_code)
        if event is None or not event.daily:
            continue
        if not valid_notify_time(setting.notify_time):
            continue
        if current_minutes < _time_minutes(setting.notify_time):
            continue
        organization_id = user.active_organization_id
        if organization_id is None:
            continue
        membership = memberships.get((organization_id, user.id))
        if (
            membership is None
            or membership.deactivated_at is not None
            or not event_for_role(event, membership.role)
        ):
            continue
        occurrence = today.isoformat()
        key = event_key(event.code, occurrence)
        already = db.scalar(
            select(NotificationDelivery.id).where(
                NotificationDelivery.user_id == user.id,
                NotificationDelivery.event_key == key,
            )
        )
        if already is not None:
            continue
        if not _daily_condition(db, event, user, membership, moment, today):
            continue
        subscription = subscriptions.get(user.id)
        if subscription is None:
            continue
        if _add_delivery(
            db,
            user_id=user.id,
            event=event,
            subscription=subscription,
            occurrence=occurrence,
            body=None,
            scheduled_at=moment,
        ):
            created += 1
    if created:
        db.commit()
    return created


def queue_reports_ready_if_complete(db: Session, organization_id: int, day: date) -> int:
    """Событие «все отчёты готовы», если у всех действующих общежитий отметка есть."""
    dormitory_ids = list(
        db.scalars(
            select(Dormitory.id).where(
                Dormitory.organization_id == organization_id,
                Dormitory.is_archived.is_(False),
            )
        )
    )
    if not dormitory_ids:
        return 0
    ready_ids = set(
        db.scalars(
            select(ReportReadiness.dormitory_id).where(
                ReportReadiness.report_date == day,
                ReportReadiness.dormitory_id.in_(dormitory_ids),
                ReportReadiness.is_ready.is_(True),
            )
        )
    )
    if not set(dormitory_ids) <= ready_ids:
        return 0
    return queue_event_for_organization(
        db,
        organization_id,
        ADMIN_MANAGER_REPORTS_READY,
        f"ready:{day.isoformat()}",
    )


def queue_inflow_other_dormitory(
    db: Session,
    *,
    organization_id: int,
    new_dormitory_id: int,
    row_id: int,
    employee_id: str | None,
) -> int:
    """Событие коменданту другого общежития, если сотрудник оттуда.

    «Оттуда» — в другом общежитии той же организации есть `Resident` с
    `employee_id` из группы карточек (`app/personnel.py::group_ids`). Получатель
    — куратор этого другого общежития, если он комендант организации.
    """
    if not employee_id:
        return 0
    group = group_ids(db, employee_id)
    if not group:
        return 0
    other_dormitory_id = db.scalar(
        select(Resident.dormitory_id)
        .join(Dormitory, Dormitory.id == Resident.dormitory_id)
        .where(
            Resident.employee_id.in_(group),
            Resident.dormitory_id != new_dormitory_id,
            Dormitory.organization_id == organization_id,
        )
        .order_by(Resident.id)
        .limit(1)
    )
    if other_dormitory_id is None:
        return 0
    other = db.get(Dormitory, other_dormitory_id)
    if other is None or other.curator_id is None:
        return 0
    return queue_event_for_user(
        db,
        other.curator_id,
        COMMANDANT_INFLOW_FROM_OTHER_DORMITORY,
        f"inflow:{row_id}",
        organization_id=organization_id,
    )


def _log_failure(code: str, error: Exception) -> None:
    # В лог идёт только тип ошибки: ни персональных данных, ни текстов.
    logger.warning("Push-событие %s не обработано (%s)", code, type(error).__name__)


def safe_queue_event_for_organization(
    db: Session,
    organization_id: int,
    code: str,
    occurrence: str,
    *,
    body: str | None = None,
    now: datetime | None = None,
) -> int:
    """Безопасный вызов хука: ошибка гасится, ответ ручки не ломается."""
    try:
        return queue_event_for_organization(
            db, organization_id, code, occurrence, body=body, now=now
        )
    except Exception as error:  # падение рассылки не должно ломать ответ ручки
        db.rollback()
        _log_failure(code, error)
        return 0


def safe_queue_event_for_user(
    db: Session,
    user_id: int,
    code: str,
    occurrence: str,
    *,
    organization_id: int | None = None,
    body: str | None = None,
    now: datetime | None = None,
) -> int:
    """Безопасный вызов адресного хука: ошибка гасится, ответ ручки не ломается."""
    try:
        return queue_event_for_user(
            db,
            user_id,
            code,
            occurrence,
            organization_id=organization_id,
            body=body,
            now=now,
        )
    except Exception as error:  # падение рассылки не должно ломать ответ ручки
        db.rollback()
        _log_failure(code, error)
        return 0


def safe_notify_reports_ready(db: Session, organization_id: int, day: date) -> int:
    """Безопасный вызов хука «все отчёты готовы»."""
    try:
        return queue_reports_ready_if_complete(db, organization_id, day)
    except Exception as error:  # падение рассылки не должно ломать ответ ручки
        db.rollback()
        _log_failure(ADMIN_MANAGER_REPORTS_READY, error)
        return 0


def safe_notify_inflow_created(
    db: Session,
    *,
    organization_id: int,
    new_dormitory_id: int,
    row_id: int,
    employee_id: str | None,
) -> int:
    """Безопасный вызов хука «сотрудник из другого общежития в притоке»."""
    try:
        return queue_inflow_other_dormitory(
            db,
            organization_id=organization_id,
            new_dormitory_id=new_dormitory_id,
            row_id=row_id,
            employee_id=employee_id,
        )
    except Exception as error:  # падение рассылки не должно ломать ответ ручки
        db.rollback()
        _log_failure(COMMANDANT_INFLOW_FROM_OTHER_DORMITORY, error)
        return 0


def run_push_tick() -> None:
    """Один тик фонового воркера: ежедневные события и отправка очереди."""
    with database.SessionLocal() as session:
        try:
            process_due_events(session)
            notifications_push.send_pending_pushes(session)
        except Exception:
            session.rollback()
            raise


async def process_push_worker(stop: asyncio.Event) -> None:
    """Фоновый воркер пушей: тик с шагом `push_worker_interval_seconds`.

    Ошибка тика логируется типом и не останавливает цикл; на остановке задача
    завершается. Запускается только в PostgreSQL-ветке `lifespan`.
    """
    while not stop.is_set():
        try:
            await asyncio.to_thread(run_push_tick)
        except Exception as error:
            logger.error("Push-воркер: тик не выполнен (%s)", type(error).__name__)
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=get_settings().push_worker_interval_seconds)
