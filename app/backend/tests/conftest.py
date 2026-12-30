"""Общие фикстуры тестов.

Юнит-тесты герметичны: поднимается SQLite в памяти, настоящая PostgreSQL не нужна.
Почта наружу тоже не ходит — SMTP отключён до импорта приложения, поэтому
фоновые задачи регистрации выходят раньше первого сетевого вызова.
"""

import os

# Настройки читаются из окружения до импорта приложения, поэтому переменные
# выставляем здесь — до первых импортов app.*.
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "unit-test-secret-value-0123456789")
# Шлюз CRM в юнит-прогоне не ходит в отдельный сервис: секреты контура заданы,
# а HTTP-транспорт подменён заглушкой в фикстуре `client`. Жёстко, а не
# setdefault: тесты проверяют контракт шлюза, а не настройки стенда.
os.environ["CRM_SERVICE_TOKEN"] = "unit-test-crm-service-token"
os.environ["CRM_CONTEXT_SECRET"] = "unit-test-crm-context-secret-0123456789"
# Жёстко, а не setdefault: на стенде SMTP_HOST приходит из compose, и тесты
# не должны из-за этого стучаться в настоящий smtp.timeweb.ru.
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_PASSWORD"] = ""
# По той же причине пуст ключ DaData: на стенде он приходит из compose, а тесты
# не должны ходить в настоящий suggestions.dadata.ru. Подменённый HTTP-клиент
# для разбора ответа живёт в tests/test_dadata.py.
os.environ["DADATA_API_KEY"] = ""
# Push-уведомления в тестах по умолчанию включены: почти все кейсы проверяют
# прежнее поведение. Выключенное состояние тест выставляет сам
# (`TELEGRAM_NOTIFICATIONS_ENABLED=false`), а умолчание настройки проверяется
# отдельно по её объявлению в `app/config.py`.
os.environ["TELEGRAM_NOTIFICATIONS_ENABLED"] = "true"
# Жёстко, а не setdefault: по умолчанию предела сотрудников на пробном периоде
# нет, и тесты проверяют именно это состояние. Стенд приносит свою настройку
# через compose, и без этой строки кейс молча проверял бы чужой предел.
os.environ.pop("TRIAL_MEMBER_LIMIT", None)

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import db as db_module
from app import invoice_files as invoice_files_module
from app import main as main_module
from app import solutions
from app.api import hostels as hostels_api
from app.api.crm_gateway import crm_http_client
from app.config import get_settings
from app.db import get_db
from app.main import app
from app.models import Base
from app.models.dormitory import Dormitory
from app.models.organization import Organization, OrganizationMember
from app.models.solution import OrganizationSolution, Solution
from app.models.tariff import Tariff
from app.models.user import User
from app.security import hash_password
from app.storage import LocalStorage

# Пароль, которым тесты входят в кабинет. Сервер его не показывает, поэтому
# пользователь с известным паролем создаётся прямо в базе (см. create_user).
TEST_PASSWORD = "unit-test-password"


def _test_organization(db_session: Session) -> int:
    """Организация для общежития, созданного тестом напрямую.

    Схема юнит-тестов собирается из моделей, поэтому backfill миграции
    `0043_dormitories_organization` в ней не выполняется, а принадлежность в
    модели обязательна. Чтобы 150+ прямых `Dormitory(...)` в тестах не
    переписывать руками, conftest привязывает их **тем же правилом**, что и
    миграция: по автору общежития, иначе к организации последнего заведённого
    пользователя, иначе к единственной организации базы. Тест, которому нужна
    конкретная организация, передаёт `organization_id` явно и сюда не попадает.
    """
    organization = Organization(name=None, inn=None)
    db_session.add(organization)
    db_session.flush()
    return organization.id


@event.listens_for(Session, "before_flush")
def _attach_dormitory_organization(
    session: Session, _flush_context: object, _instances: object
) -> None:
    """Проставить `organization_id` общежитию, созданному тестом без организации."""
    for item in session.new:
        if not isinstance(item, Dormitory) or item.organization_id is not None:
            continue
        author = session.get(User, item.created_by_id) if item.created_by_id is not None else None
        if author is not None and author.active_organization_id is not None:
            item.organization_id = author.active_organization_id
            continue
        latest = session.scalar(select(User).order_by(User.id.desc()).limit(1))
        if latest is not None and latest.active_organization_id is not None:
            item.organization_id = latest.active_organization_id
            continue
        item.organization_id = _test_organization(session)


@pytest.fixture(autouse=True)
def upload_storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> LocalStorage:
    """Файлы тестов уходят во временный каталог, а не в настоящий `uploads`.

    Юнит-прогон герметичен: без этой подмены импорт «Места» писал бы `.xlsx` в
    `app/backend/uploads` рабочей копии, а счета и акты — PDF туда же, и тесты
    делили бы файлы между собой. Подменяются три места, где хранилище взято при
    импорте: раздача файлов (`app.main`), импорт (`app.api.hostels`) и печатные
    формы (`app.invoice_files`). Все три обязаны смотреть в ОДИН каталог, иначе
    скачанное не совпало бы с загруженным, а сохранённый счёт — с отданным.

    Возвращается сам `LocalStorage`: тесту раздачи нужно положить файл по ключу
    до запроса.
    """
    local = LocalStorage(tmp_path / "uploads")
    monkeypatch.setattr(main_module, "storage", local)
    monkeypatch.setattr(hostels_api, "storage", local)
    monkeypatch.setattr(invoice_files_module, "storage", local)
    return local


@pytest.fixture
def db_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    """Свежая схема на каждый тест: тесты не делят состояние.

    Служебные сессии журнала действий (`app.audit` берёт фабрику из модуля
    `app.db`) переводятся на эту же базу. Иначе строки журнала уходили бы в
    настоящее подключение из окружения стенда, и юнит-прогон перестал бы быть
    герметичным.
    """
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    monkeypatch.setattr(
        db_module,
        "SessionLocal",
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False),
    )
    # `lifespan` решает о запуске фоновых воркеров по движкам приложения:
    # подменяем и их, чтобы тестовый прогон не поднимал воркеры к PostgreSQL
    # из `DATABASE_URL` и не делил SQLite-сессию теста с чужим потоком.
    monkeypatch.setattr(db_module, "engine", engine)
    monkeypatch.setattr(main_module, "engine", engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture
def db_session(db_engine: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def db(db_session: Session) -> Session:
    """Короткий псевдоним сессии для тестов ролей."""
    return db_session


TEST_CRM_SERVICE_TOKEN = "unit-test-crm-service-token"
TEST_CRM_CONTEXT_SECRET = "unit-test-crm-context-secret-0123456789"


def _default_crm_client() -> Iterator[httpx.Client]:
    """Заглушка crm-api для тестов, которым важен не ответ CRM, а статус шлюза."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    with httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="http://crm-api.test",
    ) as client:
        yield client


@pytest.fixture
def client(db_session: Session) -> Iterator[TestClient]:
    """Клиент API с подменённой базой. Cookie он хранит сам."""

    def override_get_db() -> Iterator[Session]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[crm_http_client] = _default_crm_client
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def register_user(
    client: TestClient,
    email: str = "worker@example.com",
    full_name: str = "Иванов Иван Иванович",
) -> dict[str, object]:
    """Регистрирует пользователя через API.

    Открытый пароль сервер не возвращает: вход в тестах идёт через `create_user`.
    Согласие на обработку данных и принятие правил обязательны, поэтому здесь
    обе отметки проставлены: сценарии без них проверяет `tests/test_register.py`.
    """
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": full_name,
            "consent": True,
            "terms_accepted": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def active_trial_ends_at() -> datetime:
    """Конец пробного периода, который ещё идёт: так выглядит рабочий кабинет."""
    return datetime.now(UTC) + timedelta(days=get_settings().trial_days)


def create_user(
    db_session: Session,
    email: str = "worker@example.com",
    full_name: str = "Иванов Иван Иванович",
    password: str = TEST_PASSWORD,
    is_active: bool = True,
    trial_ends_at: datetime | None = None,
    trial_active: bool = True,
) -> User:
    """Пользователь с известным паролем: тест может войти, не зная служебный.

    `trial_active=True` (по умолчанию) ставит пользователю идущий пробный
    период: иначе каждая существующая ручка отвечала бы 403 закрытого кабинета
    и все прежние тесты упирались бы в новую проверку. Закрытый кабинет
    собирается явно: `trial_active=False` оставляет дату как передали — `None`
    («пробного периода нет») или прошлое («период истёк»).
    """
    user = User(
        email=email.strip().lower(),
        full_name=full_name,
        password_hash=hash_password(password),
        is_active=is_active,
        trial_ends_at=active_trial_ends_at() if trial_active else trial_ends_at,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def login(client: TestClient, email: str, password: str = TEST_PASSWORD) -> Response:
    """Вход по паролю известного тестового пользователя."""
    return client.post("/api/auth/login", json={"email": email, "password": password})


def sign_in(
    client: TestClient,
    db_session: Session,
    email: str = "worker@example.com",
    is_active: bool = True,
    trial_ends_at: datetime | None = None,
    trial_active: bool = True,
    organization: bool = True,
) -> User:
    """Создать пользователя и войти им. Возвращает строку пользователя в базе.

    По умолчанию пользователю заводится организация (`organizations_for`): данные
    кабинета принадлежат организации, поэтому вошедший без неё не видит ничего и
    не может создать общежитие. Без этого почти каждый тест кабинета упирался бы
    в `404` «Организация не найдена». Тестам, которым нужен пользователь
    **без** организации, дан флаг `organization=False`.
    """
    user = create_user(
        db_session,
        email=email,
        is_active=is_active,
        trial_ends_at=trial_ends_at,
        trial_active=trial_active,
    )
    if organization:
        organizations_for(db_session, user)
    response = login(client, email)
    assert response.status_code == 200, response.text
    return user


def organizations_for(
    db_session: Session,
    user: User,
    role: str = "owner",
    name: str | None = None,
    inn: str | None = None,
) -> tuple[Organization, OrganizationMember]:
    """Завести пользователю организацию напрямую в базе.

    `create_user` создаёт пользователя минуя активацию, поэтому организации ему
    никто не заводит. Роль нужна отличной от `owner`, чтобы проверить 403 на
    правке, а имя и ИНН — чтобы подготовить конфликт по уникальному ИНН.
    """
    from app.role_permissions import ensure_system_role, seed_organization_roles

    organization = Organization(name=name, inn=inn)
    db_session.add(organization)
    db_session.flush()
    seeded = seed_organization_roles(db_session, organization.id)
    code = "manager" if role == "member" else role
    role_obj = seeded.get(code) or ensure_system_role(db_session, organization.id, code)
    membership = OrganizationMember(
        organization_id=organization.id,
        user_id=user.id,
        role=role_obj.code,
        role_id=role_obj.id,
    )
    db_session.add(membership)
    user.active_organization_id = organization.id
    db_session.commit()
    db_session.refresh(organization)
    db_session.refresh(membership)
    return organization, membership


def add_colleague(
    db_session: Session,
    organization_id: int,
    email: str = "colleague@example.com",
    role: str = "admin",
) -> User:
    """Второй пользователь **той же** организации.

    Данные кабинета принадлежат организации, поэтому «общие» данные (отчёт,
    готовность, раскладка дашборда, уведомления коллегам) видны именно
    участникам одной организации. Отдельный `sign_in` завёл бы **другую**
    организацию, и это была бы уже проверка изоляции, а не общности.
    """
    from app.role_permissions import ensure_system_role

    code = "manager" if role == "member" else role
    role_obj = ensure_system_role(db_session, organization_id, code)
    user = create_user(db_session, email=email)
    db_session.add(
        OrganizationMember(
            organization_id=organization_id,
            user_id=user.id,
            role=role_obj.code,
            role_id=role_obj.id,
        )
    )
    user.active_organization_id = organization_id
    db_session.commit()
    db_session.refresh(user)
    return user


def set_member_role(db_session: Session, member: OrganizationMember, role: str) -> None:
    """Сменить роль членства в тесте вместе с новым `role_id`."""
    from app.role_permissions import ensure_system_role

    role_obj = ensure_system_role(db_session, member.organization_id, role)
    member.role_id = role_obj.id
    member.role = role_obj.code
    db_session.commit()


def set_role_permissions(db_session: Session, organization_id: int, role: str, **values: bool):
    """Записать или обновить права должности в организации для юнит-теста."""
    from app.role_permissions import set_role_permissions as apply_role_permissions

    role_obj = apply_role_permissions(db_session, organization_id, role, values)
    db_session.commit()
    db_session.refresh(role_obj)
    return role_obj


# Код решения «Push-уведомления»: он же стоит в seed-строке каталога.
PUSH_NOTIFICATIONS_CODE = "push_notifications"

# Срок «живого» тарифа для `give_tariff`: считается один раз при импорте тестов и
# заведомо лежит в будущем в пределах прогона.
LIVE_TARIFF_ENDS_AT = datetime.now(UTC) + timedelta(days=30)

# Код решения «журнал действий»: он же стоит в seed-строке каталога (`0049`).
JOURNAL_CODE = "journal"

# Имя строки каталога по её коду. На `solutions.name` стоит `UNIQUE`, поэтому тест,
# в каталоге которого два решения, обязан назвать вторую строку явно: имя по
# умолчанию подставилось бы одно и то же.
SOLUTION_NAMES = {
    PUSH_NOTIFICATIONS_CODE: "Push-уведомления",
    JOURNAL_CODE: "Журнал действий",
}


def add_solution(
    db_session: Session,
    *,
    code: str = PUSH_NOTIFICATIONS_CODE,
    name: str | None = None,
    description: str | None = "Сообщения о событиях, которые вас касаются",
    amount: str = "500.00",
    period: str = "month",
    position: int = 1,
    is_visible: bool = True,
) -> Solution:
    """Завести строку каталога решений прямо в базе.

    Юнит-тесты идут на SQLite и схему собирают из моделей, а seed каталога живёт
    в миграции `0035_solutions`: без этой строки магазин был бы пуст, поэтому
    её заводит сам тест.
    """
    solution = Solution(
        code=code,
        name=name if name is not None else SOLUTION_NAMES.get(code, f"Решение {code}"),
        description=description,
        amount=Decimal(amount),
        currency="RUB",
        period=period,
        position=position,
        is_visible=is_visible,
    )
    db_session.add(solution)
    db_session.commit()
    db_session.refresh(solution)
    return solution


def add_tariff(
    db_session: Session,
    *,
    name: str | None = None,
    period: str = "month",
    max_members: int | None = None,
) -> Tariff:
    """Строка прайса прямо в базе: подписке организации нужна только она.

    Имя по умолчанию нумеруется по числу заведённых строк: на `tariffs.name` стоит
    `UNIQUE`, а тест, которому нужны два тарифа (истёкший и новый), иначе падал бы
    на вставке. Число мест по умолчанию безлимитное (`max_members = None`):
    тестам, которым нужен предел мест, они передают его явно, а остальным чужое
    ограничение помешало бы приглашать сотрудников.
    """
    existing = db_session.scalar(select(func.count()).select_from(Tariff)) or 0
    tariff = Tariff(
        name=name if name is not None else f"Домовой · месяц {existing + 1}",
        description=None,
        amount=Decimal("10000.00"),
        currency="RUB",
        period=period,
        max_members=max_members,
        position=1,
        is_visible=True,
    )
    db_session.add(tariff)
    db_session.commit()
    db_session.refresh(tariff)
    return tariff


def give_tariff(
    db_session: Session,
    organization: Organization,
    *,
    tariff: Tariff | None = None,
    ends_at: datetime | None = LIVE_TARIFF_ENDS_AT,
) -> Tariff:
    """Записать организации действующий тариф так, как это сделала бы оплата.

    Срок по умолчанию — `LIVE_TARIFF_ENDS_AT` (месяц вперёд от импорта тестов):
    право на решение действует, пока действует тариф (`app.solutions`), поэтому
    «рабочий кабинет с услугами» собирается двумя вызовами — `give_tariff` и
    `give_solution`. Явный `ends_at=None` — бессрочный тариф администратора,
    дата в прошлом — истёкший.
    """
    row = tariff if tariff is not None else add_tariff(db_session)
    organization.tariff_id = row.id
    organization.tariff_ends_at = ends_at
    db_session.commit()
    db_session.refresh(organization)
    return row


def give_solution(
    db_session: Session,
    organization: Organization,
    *,
    code: str = PUSH_NOTIFICATIONS_CODE,
    period: str = "month",
    expires_at: datetime | None = None,
    invoice_id: int | None = None,
    name: str | None = None,
    with_tariff: bool = True,
) -> Solution:
    """Выдать организации право на решение — как это делает оплата счёта.

    Обычный путь — `solutions.grant`: своего срока у права больше нет, оно
    действует по тарифу организации, поэтому `with_tariff=True` (по умолчанию)
    заодно записывает действующий тариф. Без него право было бы невидимым для
    платных ручек, и старый смысл помощника — «у организации есть рабочее право» —
    потерялся бы. Явный `expires_at` нужен там, где проверяется записанная история
    срока права: строку тогда тест заводит сам.
    """
    solution = add_solution(db_session, code=code, name=name, period=period)
    if with_tariff:
        give_tariff(db_session, organization)

    if expires_at is None:
        solutions.grant(db_session, organization.id, solution, invoice_id=invoice_id)
    else:
        db_session.add(
            OrganizationSolution(
                organization_id=organization.id,
                solution_id=solution.id,
                granted_at=expires_at - timedelta(days=30),
                expires_at=expires_at,
                invoice_id=invoice_id,
            )
        )
    db_session.commit()
    return solution
