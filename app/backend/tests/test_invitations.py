"""Приглашение сотрудников в организацию по email с выбором роли (issue #23).

Критерии готовности разложены по тестам по порядку: владелец приглашает
сотрудника, появляется неактивная учётная запись, членство в **его**
организации и живая ссылка вида `invitation`; письмо уходит из шаблона
`invitation` с абсолютной ссылкой; переход по ссылке вводит приглашённого в
организацию владельца, не создавая второй; повторный переход — 410; занятый
email — 409 без новых строк; роли `owner` и `member` — 422; доступ к списку
участников закрыт 401 и 403.

SMTP не ходит в сеть: `smtplib.SMTP_SSL` подменён фейком, а фоновая задача
получает сессию тестовой базы — иначе она открыла бы своё соединение с пустой
базой в памяти и не нашла там шаблон письма.
"""

import logging
import re
import smtplib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Engine, event, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app import audit, mail
from app.config import get_settings
from app.mail import INVITATION_TEMPLATE_CODE
from app.models.activation import ActivationToken
from app.models.mail_template import MailTemplate
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.security import create_access_token, hash_activation_token
from tests.conftest import add_colleague, create_user, login, organizations_for

NEW_PASSWORD = "invited-password-1"
OWNER_EMAIL = "owner@example.com"
INVITEE_EMAIL = "novyi@example.com"
INVITEE_NAME = "Петров Пётр"
INVITATION_URL = "https://domovoy.example"
SUBJECT = "Приглашение в систему «Домовой»"
BODY = (
    "Здравствуйте, {full_name}!\n"
    "Вас пригласили в организацию. Задайте пароль: {activation_url}\n"
    "Ссылка живёт {expires_hours} ч.\n"
)
# HTML-часть приглашения: проверяется оборот с названием организации, поэтому
# разметка здесь минимальная.
INVITATION_HTML = (
    '<html lang="ru"><head><meta charset="utf-8"><title>{subject}</title></head>'
    "<body><p>Администратор{organization_phrase} приглашает вас в кабинет организации.</p>"
    '<p><a href="{activation_url}">Принять приглашение</a></p></body></html>'
)
LINK_PATTERN = re.compile(r"https://domovoy\.example/activate/([A-Za-z0-9_\-]+)")


class FakeSMTP:
    """Минимальная замена `smtplib.SMTP_SSL`: запоминает отправленные письма."""

    sent: ClassVar[list[EmailMessage]] = []

    def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def login(self, user: str, password: str) -> None:
        return None

    def send_message(self, message: EmailMessage) -> None:
        FakeSMTP.sent.append(message)

    @classmethod
    def reset(cls) -> None:
        cls.sent = []


@pytest.fixture(autouse=True)
def invitation_mail(monkeypatch: pytest.MonkeyPatch, db_engine: Engine) -> Iterator[type[FakeSMTP]]:
    """Настроенный SMTP, фейковая отправка и сессия тестовой базы для фоновой задачи.

    Кеш настроек сбрасывается и на выходе: иначе конфигурация этого теста
    пережила бы его и соседние тесты пошли бы в настоящий SMTP.
    """
    FakeSMTP.reset()
    monkeypatch.setattr(
        mail,
        "SessionLocal",
        sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False),
    )
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USER", "robot@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setenv("SMTP_FROM", "robot@example.com")
    monkeypatch.setenv("SMTP_USE_TLS", "true")
    monkeypatch.setenv("FRONTEND_BASE_URL", INVITATION_URL)
    get_settings.cache_clear()
    yield FakeSMTP
    FakeSMTP.reset()
    get_settings.cache_clear()


def seed_invitation_template(db_session: Session) -> MailTemplate:
    """Шаблон письма-приглашения: в тестовой базе миграции не выполняются."""
    template = MailTemplate(code=INVITATION_TEMPLATE_CODE, subject=SUBJECT, body=BODY)
    db_session.add(template)
    db_session.commit()
    db_session.refresh(template)
    return template


def seed_invitation_html_template(db_session: Session) -> MailTemplate:
    """Шаблон приглашения с вёрстанной HTML-частью."""
    template = seed_invitation_template(db_session)
    template.body_html = INVITATION_HTML
    db_session.commit()
    return template


def html_part(message: EmailMessage) -> str:
    """HTML-часть отправленного письма."""
    part = message.get_body(preferencelist=("html",))
    assert part is not None
    return part.get_content()


def owner_ready(
    client: TestClient, db_session: Session, email: str = OWNER_EMAIL
) -> tuple[User, Organization]:
    """Владелец с организацией, вошедший в кабинет."""
    owner = create_user(db_session, email=email)
    organization, _ = organizations_for(db_session, owner, name="ООО Ромашка")
    assert login(client, owner.email).status_code == 200
    return owner, organization


ROLE_NAMES = {
    "owner": "Владелец",
    "admin": "Администратор",
    "manager": "Менеджер",
    "commandant": "Комендант",
}


def role_id_for(client: TestClient, role: str) -> int:
    """Найти роль организации по коду; недостающую системную роль создать."""

    def create(name: str) -> dict[str, Any]:
        permissions = dict.fromkeys(
            (
                "overview",
                "dormitories",
                "table_settings",
                "export",
                "report_structure",
                "hostels",
                "personnel",
                "personnel_card",
                "import",
                "documents",
                "statistics",
                "crm_individual",
                "crm_legal_entity",
                "shop",
                "organization",
                "members",
                "profile",
            ),
            "edit",
        )
        response = client.post(
            "/api/organization/roles",
            json={"name": ROLE_NAMES[role], "permissions": permissions},
        )
        assert response.status_code == 201, response.text
        return response.json()

    roles_response = client.get("/api/organization/roles")
    if roles_response.status_code != 200:
        return 1
    roles = roles_response.json()["roles"]
    match = next((item for item in roles if item["name"] == ROLE_NAMES[role]), None)
    if match is None:
        match = create(ROLE_NAMES[role])
    return int(match["id"])


def invite(
    client: TestClient,
    *,
    email: str = INVITEE_EMAIL,
    full_name: str = INVITEE_NAME,
    role: str = "manager",
) -> Response:
    if role == "owner":
        roles = client.get("/api/organization/roles")
        if roles.status_code == 200:
            role_body = next(item for item in roles.json()["roles"] if item["is_owner"])
            role_id = int(role_body["id"])
        else:
            role_id = 1
    elif role == "member":
        role_id = 999_999
    else:
        role_id = role_id_for(client, role)
    return client.post(
        "/api/organization/invitations",
        json={"email": email, "full_name": full_name, "role_id": role_id},
    )


def resend_invitation(client: TestClient, member_id: int) -> Response:
    return client.post(f"/api/organization/members/{member_id}/invitation/resend")


def invited_user(db_session: Session, email: str = INVITEE_EMAIL) -> User:
    user = db_session.scalar(select(User).where(User.email == email))
    assert user is not None, f"пользователя {email} нет в базе"
    return user


def invitation_token(db_session: Session, email: str = INVITEE_EMAIL) -> str:
    """Открытый токен из письма: в базе лежит только его хеш."""
    (message,) = FakeSMTP.sent
    plain = message.get_body(preferencelist=("plain",))
    assert plain is not None
    match = LINK_PATTERN.search(plain.get_content())
    assert match is not None, plain.get_content()

    token = match.group(1)
    record = db_session.scalar(
        select(ActivationToken).where(ActivationToken.user_id == invited_user(db_session, email).id)
    )
    assert record is not None
    assert record.token_hash == hash_activation_token(token)
    return token


def count(db_session: Session, model: Any) -> int:
    return db_session.scalar(select(func.count()).select_from(model)) or 0


def tokens_from_sent() -> list[str]:
    """Открытые токены из всех отправленных писем по порядку."""
    tokens: list[str] = []
    for message in FakeSMTP.sent:
        plain = message.get_body(preferencelist=("plain",))
        assert plain is not None
        match = LINK_PATTERN.search(plain.get_content())
        assert match is not None, plain.get_content()
        tokens.append(match.group(1))
    return tokens


def backdate_invitation_tokens(
    db_session: Session, email: str = INVITEE_EMAIL, *, minutes: int = 6
) -> None:
    """Сдвинуть время выпуска приглашений в прошлое, за паузу 5 минут."""
    user = invited_user(db_session, email)
    db_session.execute(
        update(ActivationToken)
        .where(
            ActivationToken.user_id == user.id,
            ActivationToken.kind == "invitation",
        )
        .values(created_at=datetime.now(UTC) - timedelta(minutes=minutes))
    )
    db_session.commit()


def activate(client: TestClient, token: str, password: str = NEW_PASSWORD) -> Response:
    """Тело с обеими отметками: приглашённый регистрацию не проходил и ни одного
    документа не принимал, поэтому без согласия и правил сервер ответил бы 422."""
    return client.post(
        "/api/auth/activate",
        json={
            "token": token,
            "password": password,
            "consent": True,
            "terms_accepted": True,
        },
    )


# --- 1. Приглашение создаёт неактивного сотрудника в организации владельца ---


def test_invitation_creates_an_inactive_user_membership_and_token(
    client: TestClient, db_session: Session
) -> None:
    _, organization = owner_ready(client, db_session)

    response = invite(client, email="Novyi@Example.com", full_name="  Петров   Пётр ")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == INVITEE_EMAIL  # email нормализован
    assert body["full_name"] == INVITEE_NAME  # пробелы схлопнуты
    assert body["role_name"] == "Менеджер"
    assert body["role"] == "manager"
    assert body["is_active"] is False
    assert body["created_at"]
    assert isinstance(body["id"], int)

    invited = invited_user(db_session)
    assert invited.is_active is False
    assert invited.active_organization_id == organization.id

    membership = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == invited.id)
    )
    assert membership is not None
    assert membership.organization_id == organization.id
    assert membership.role_id is not None
    assert membership.role_ref is not None
    assert membership.role_ref.name == "Менеджер"

    token = db_session.scalar(select(ActivationToken).where(ActivationToken.user_id == invited.id))
    assert token is not None
    assert token.kind == "invitation"
    assert token.used_at is None


def test_invitation_keeps_the_owners_own_membership(
    client: TestClient, db_session: Session
) -> None:
    owner, organization = owner_ready(client, db_session)

    assert invite(client).status_code == 201

    owner_membership = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == owner.id)
    )
    assert owner_membership is not None
    assert owner_membership.role == "owner"
    assert owner_membership.organization_id == organization.id
    assert count(db_session, Organization) == 1


# --- 2. Письмо берётся из шаблона `invitation` и несёт абсолютную ссылку -----


def test_invitation_email_uses_the_invitation_template(
    client: TestClient, db_session: Session
) -> None:
    seed_invitation_template(db_session)
    owner_ready(client, db_session)

    assert invite(client).status_code == 201

    (message,) = FakeSMTP.sent
    assert message["To"] == INVITEE_EMAIL
    assert message["Subject"] == SUBJECT

    plain = message.get_body(preferencelist=("plain",))
    assert plain is not None
    text = plain.get_content()
    assert INVITEE_NAME in text
    assert str(get_settings().activation_token_ttl_hours) in text
    assert LINK_PATTERN.search(text) is not None
    assert "{activation_url}" not in text


def test_invitation_email_skips_an_unknown_placeholder(
    client: TestClient, db_session: Session
) -> None:
    """Текст письма правят в базе: незнакомый плейсхолдер не должен ломать отправку."""
    template = seed_invitation_template(db_session)
    template.body = template.body + "Роль: {role_name}\n"
    db_session.commit()
    owner_ready(client, db_session)

    assert invite(client).status_code == 201

    (message,) = FakeSMTP.sent
    plain = message.get_body(preferencelist=("plain",))
    assert plain is not None
    text = plain.get_content()
    assert "Роль:" in text
    assert LINK_PATTERN.search(text) is not None


def test_invitation_html_names_the_organization(client: TestClient, db_session: Session) -> None:
    """Название организации приходит из `Organization.name` в оборот письма."""
    seed_invitation_html_template(db_session)
    owner_ready(client, db_session)  # организация «ООО Ромашка»

    assert invite(client).status_code == 201

    (message,) = FakeSMTP.sent
    rendered = html_part(message)
    assert "Администратор организации «ООО Ромашка» приглашает вас" in rendered
    assert "{organization_phrase}" not in rendered
    assert LINK_PATTERN.search(rendered) is not None


def test_invitation_html_without_an_organization_name(
    client: TestClient, db_session: Session
) -> None:
    """Пустое `Organization.name`: один пробел и никаких пустых кавычек."""
    seed_invitation_html_template(db_session)
    owner = create_user(db_session, email=OWNER_EMAIL)
    organizations_for(db_session, owner, name=None)
    assert login(client, owner.email).status_code == 200

    assert invite(client).status_code == 201

    (message,) = FakeSMTP.sent
    rendered = html_part(message)
    assert "Администратор приглашает вас" in rendered
    assert "Администратор организации" not in rendered
    assert "«»" not in rendered
    assert "{" not in rendered


def test_invitation_without_template_still_creates_the_employee(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """Шаблона нет: письмо не уходит, но сотрудник и ссылка созданы."""
    owner_ready(client, db_session)

    with caplog.at_level(logging.ERROR):
        assert invite(client).status_code == 201

    assert FakeSMTP.sent == []
    assert INVITATION_TEMPLATE_CODE in caplog.text
    assert db_session.scalar(select(ActivationToken)) is not None


# --- 3. Активация по ссылке вводит приглашённого в организацию владельца -----


def test_activation_by_invitation_link_joins_the_owners_organization(
    client: TestClient, db_session: Session
) -> None:
    owner, organization = owner_ready(client, db_session)
    seed_invitation_template(db_session)
    assert invite(client).status_code == 201
    token = invitation_token(db_session)

    response = activate(client, token)

    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is True

    db_session.expire_all()
    invited = invited_user(db_session)
    assert invited.is_active is True
    assert invited.active_organization_id == organization.id
    # Второй организации у приглашённого не появилось.
    assert count(db_session, Organization) == 1

    assert login(client, INVITEE_EMAIL, NEW_PASSWORD).status_code == 200
    view = client.get("/api/organization")
    assert view.status_code == 200, view.text
    assert view.json()["id"] == organization.id

    # Владелец видит приглашённого активированным.
    assert login(client, owner.email).status_code == 200
    members = client.get("/api/organization/members")
    assert members.status_code == 200, members.text
    invited_row = next(row for row in members.json() if row["email"] == INVITEE_EMAIL)
    assert invited_row["is_active"] is True
    assert invited_row["role_name"] == "Менеджер"


def test_second_visit_to_the_same_invitation_link_returns_410(
    client: TestClient, db_session: Session
) -> None:
    owner_ready(client, db_session)
    seed_invitation_template(db_session)
    assert invite(client).status_code == 201
    token = invitation_token(db_session)
    assert activate(client, token).status_code == 200

    again = activate(client, token, password="another-password-1")

    assert again.status_code == 410
    assert again.json()["detail"] == "Ссылка активации уже использована"


# --- 4. Занятый email, запрещённые роли, валидация ---------------------------


def test_invitation_to_an_existing_email_conflicts(client: TestClient, db_session: Session) -> None:
    owner_ready(client, db_session)
    create_user(db_session, email=INVITEE_EMAIL)
    before = (
        count(db_session, Organization),
        count(db_session, OrganizationMember),
        count(db_session, ActivationToken),
    )

    response = invite(client)

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Пользователь с таким email уже зарегистрирован"
    assert FakeSMTP.sent == []
    assert (
        count(db_session, Organization),
        count(db_session, OrganizationMember),
        count(db_session, ActivationToken),
    ) == before


def test_owner_and_member_roles_are_rejected(client: TestClient, db_session: Session) -> None:
    owner_ready(client, db_session)

    for role in ("owner", "member"):
        response = invite(client, role=role)
        assert response.status_code == 422, f"{role}: {response.text}"

    assert FakeSMTP.sent == []
    assert db_session.scalar(select(User).where(User.email == INVITEE_EMAIL)) is None


def test_invitation_requires_an_email_and_a_full_name(
    client: TestClient, db_session: Session
) -> None:
    owner_ready(client, db_session)

    assert invite(client, email="не-почта").status_code == 422
    assert invite(client, full_name="   ").status_code == 422

    assert db_session.scalar(select(User).where(User.email == INVITEE_EMAIL)) is None


def test_invitation_rejects_an_unknown_field(client: TestClient, db_session: Session) -> None:
    owner_ready(client, db_session)
    manager_role_id = role_id_for(client, "manager")

    response = client.post(
        "/api/organization/invitations",
        json={
            "email": INVITEE_EMAIL,
            "full_name": INVITEE_NAME,
            "role_id": manager_role_id,
            "is_active": True,
        },
    )

    assert response.status_code == 422


def test_invitation_without_a_session_returns_401(client: TestClient) -> None:
    assert invite(client).status_code == 401
    assert client.get("/api/organization/members").status_code == 401


def test_commandant_cannot_invite(client: TestClient, db_session: Session) -> None:
    """Приглашение закрыто правом `members` уровня edit."""
    _owner, organization = owner_ready(client, db_session)
    commandant = add_colleague(
        db_session, organization.id, "commandant@example.com", role="commandant"
    )
    assert login(client, commandant.email).status_code == 200

    response = invite(client)

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Доступ к разделу «Сотрудники» отключён для вашей должности"


# --- 5. Список участников ----------------------------------------------------


def test_members_list_shows_the_owner_and_the_invited_employee(
    client: TestClient, db_session: Session
) -> None:
    owner, _ = owner_ready(client, db_session)
    assert invite(client, role="manager").status_code == 201

    response = client.get("/api/organization/members")

    assert response.status_code == 200, response.text
    members = response.json()
    assert len(members) == 2

    owner_row = next(row for row in members if row["email"] == owner.email)
    assert owner_row["role"] == "owner"
    assert owner_row["is_active"] is True
    assert owner_row["full_name"] == owner.full_name

    invited_row = next(row for row in members if row["email"] == INVITEE_EMAIL)
    assert invited_row["role"] == "manager"
    assert invited_row["is_active"] is False
    assert invited_row["full_name"] == INVITEE_NAME


def test_members_of_another_organization_are_not_shown(
    client: TestClient, db_session: Session
) -> None:
    owner, _ = owner_ready(client, db_session)
    stranger = create_user(db_session, email="stranger@example.com")
    organizations_for(db_session, stranger, name="ООО Чужая")

    response = client.get("/api/organization/members")

    assert response.status_code == 200, response.text
    emails = {row["email"] for row in response.json()}
    assert emails == {owner.email}


def test_members_endpoint_requires_a_link_to_an_organization(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session, email="lonely@example.com")
    assert login(client, user.email).status_code == 200

    assert client.get("/api/organization/members").status_code == 404
    assert invite(client).status_code == 404


def test_inactive_invitee_gets_403_on_the_members_endpoints(
    client: TestClient, db_session: Session
) -> None:
    """Приглашённый до активации — неактивный пользователь: рабочие ручки закрыты."""
    owner_ready(client, db_session)
    assert invite(client).status_code == 201
    invited = invited_user(db_session)

    # Пароль приглашённого служебный и тесту неизвестен, поэтому сессию ставим
    # токеном напрямую — ровно так же, как это сделал бы вход.
    settings = get_settings()
    client.cookies.set(settings.session_cookie_name, create_access_token(str(invited.id)))

    members = client.get("/api/organization/members")
    send = invite(client, email="vtoroy@example.com")

    assert members.status_code == 403, members.text
    assert send.status_code == 403, send.text
    assert members.json()["detail"] == "Активируйте личный кабинет"


# --- 6. Повторная отправка приглашения ---------------------------------------

RESEND_TOO_SOON_DETAIL = "Повторно отправить приглашение можно не чаще раза в 5 минут"
MEMBER_ALREADY_ACTIVE_DETAIL = "Сотрудник уже активирован"
MEMBER_NOT_FOUND_DETAIL = "Участник не найден"


def test_resend_invitation_creates_new_token_and_keeps_the_old_one_alive(
    client: TestClient, db_session: Session
) -> None:
    seed_invitation_html_template(db_session)
    owner_ready(client, db_session)
    created = invite(client)
    assert created.status_code == 201, created.text
    member_id = created.json()["id"]
    old_token = invitation_token(db_session)
    backdate_invitation_tokens(db_session)

    response = resend_invitation(client, member_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == member_id
    assert body["email"] == INVITEE_EMAIL
    assert body["is_active"] is False
    assert body["role_name"] == "Менеджер"

    assert len(FakeSMTP.sent) == 2
    new_sent = FakeSMTP.sent[-1]
    assert new_sent["To"] == INVITEE_EMAIL
    tokens = tokens_from_sent()
    assert tokens[0] == old_token
    new_token = tokens[1]
    assert new_token != old_token
    assert "Администратор организации «ООО Ромашка» приглашает вас" in html_part(new_sent)

    invited = invited_user(db_session)
    records = list(
        db_session.scalars(
            select(ActivationToken)
            .where(
                ActivationToken.user_id == invited.id,
                ActivationToken.kind == "invitation",
            )
            .order_by(ActivationToken.id)
        )
    )
    assert len(records) == 2
    assert all(record.used_at is None for record in records)
    assert {record.token_hash for record in records} == {
        hash_activation_token(old_token),
        hash_activation_token(new_token),
    }
    # Обе ссылки до активации рабочие: старое письмо не сломано повторной отправкой.
    assert client.get(f"/api/auth/activate/{old_token}").status_code == 200
    assert client.get(f"/api/auth/activate/{new_token}").status_code == 200


def test_resend_invitation_locks_the_employee_row_while_checking_the_pause(
    client: TestClient, db_session: Session
) -> None:
    """Проверка паузы и выпуск токена идут под блокировкой строки сотрудника.

    На SQLite `FOR UPDATE` — no-op, поэтому наличие блокировки проверяется по
    `_for_update_arg` выборки: без неё два одновременных запроса прочитали бы
    один и тот же последний токен и оба выпустили новый в обход `429`.
    """
    seed_invitation_template(db_session)
    owner_ready(client, db_session)
    created = invite(client)
    assert created.status_code == 201, created.text
    backdate_invitation_tokens(db_session)

    engine = db_session.get_bind()
    assert isinstance(engine, Engine)
    locked: list[str] = []

    def before_execute(
        _connection: Any,
        clauseelement: Any,
        _multiparams: Any,
        _params: Any,
        _execution_options: Any,
    ) -> None:
        if getattr(clauseelement, "_for_update_arg", None) is None:
            return
        for source in clauseelement.get_final_froms():
            name = getattr(source, "name", None)
            if name is not None:
                locked.append(name)

    event.listen(engine, "before_execute", before_execute)
    try:
        response = resend_invitation(client, created.json()["id"])
    finally:
        event.remove(engine, "before_execute", before_execute)

    assert response.status_code == 200, response.text
    assert "users" in locked


def test_resend_invitation_within_five_minutes_returns_429(
    client: TestClient, db_session: Session
) -> None:
    seed_invitation_template(db_session)
    owner_ready(client, db_session)
    created = invite(client)
    assert created.status_code == 201, created.text
    member_id = created.json()["id"]
    invited = invited_user(db_session)
    before = db_session.scalar(
        select(func.count())
        .select_from(ActivationToken)
        .where(ActivationToken.user_id == invited.id)
    )

    response = resend_invitation(client, member_id)

    assert response.status_code == 429, response.text
    assert response.json()["detail"] == RESEND_TOO_SOON_DETAIL
    assert len(FakeSMTP.sent) == 1
    after = db_session.scalar(
        select(func.count())
        .select_from(ActivationToken)
        .where(ActivationToken.user_id == invited.id)
    )
    assert after == before


def test_resend_invitation_for_an_active_employee_returns_409(
    client: TestClient, db_session: Session
) -> None:
    seed_invitation_template(db_session)
    owner_ready(client, db_session)
    created = invite(client)
    assert created.status_code == 201, created.text
    token = invitation_token(db_session)
    assert activate(client, token).status_code == 200
    # Активация входит приглашённым: возвращаем сессию владельца.
    assert login(client, OWNER_EMAIL).status_code == 200

    response = resend_invitation(client, created.json()["id"])

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == MEMBER_ALREADY_ACTIVE_DETAIL
    assert len(FakeSMTP.sent) == 1


def test_resend_invitation_for_a_foreign_or_missing_member_returns_404(
    client: TestClient, db_session: Session
) -> None:
    owner_ready(client, db_session)
    stranger = create_user(db_session, email="stranger@example.com")
    _foreign_organization, foreign_member = organizations_for(
        db_session, stranger, name="ООО Чужая"
    )

    for member_id in (foreign_member.id, 999_999):
        response = resend_invitation(client, member_id)

        assert response.status_code == 404, response.text
        assert response.json()["detail"] == MEMBER_NOT_FOUND_DETAIL


@pytest.mark.parametrize("role", ["manager", "commandant"])
def test_manager_and_commandant_cannot_resend_invitation(
    client: TestClient, db_session: Session, role: str
) -> None:
    seed_invitation_template(db_session)
    _owner, organization = owner_ready(client, db_session)
    created = invite(client)
    assert created.status_code == 201, created.text
    colleague = add_colleague(db_session, organization.id, f"{role}@example.com", role=role)
    assert login(client, colleague.email).status_code == 200

    response = resend_invitation(client, created.json()["id"])

    assert response.status_code == 403, response.text
    if role == "manager":
        assert response.json()["detail"] == "Нет права на изменение раздела «Сотрудники»"
    else:
        assert response.json()["detail"] == (
            "Доступ к разделу «Сотрудники» отключён для вашей должности"
        )
    assert len(FakeSMTP.sent) == 1


def test_resend_invitation_without_a_session_returns_401(client: TestClient) -> None:
    response = resend_invitation(client, 1)

    assert response.status_code == 401


@pytest.mark.parametrize("first_index", [0, 1])
def test_activation_by_either_invitation_link_invalidates_the_other(
    client: TestClient, db_session: Session, first_index: int
) -> None:
    seed_invitation_template(db_session)
    owner_ready(client, db_session)
    created = invite(client)
    assert created.status_code == 201, created.text
    backdate_invitation_tokens(db_session)
    assert resend_invitation(client, created.json()["id"]).status_code == 200
    tokens = tokens_from_sent()
    assert len(tokens) == 2

    assert activate(client, tokens[first_index]).status_code == 200
    second = activate(client, tokens[1 - first_index])

    assert second.status_code == 410, second.text
    assert second.json()["detail"] == "Ссылка активации уже использована"


def test_resend_invitation_action_has_a_readable_title() -> None:
    action = audit.action_code("POST", "/api/organization/members/{member_id}/invitation/resend")

    assert action == "post_organization_members_invitation_resend"
    assert audit.action_title(action) == "Отправить приглашение сотруднику ещё раз"
