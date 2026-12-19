"""Платформенные баннеры-объявления (#414): ручки API.

Создание, чтение активных непрочитанных, отметка прочитанного, снятие с
публикации, реестр оператора, защита гейтами и аудит публикации.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.api.platform_announcements import ANNOUNCEMENT_NOT_FOUND_DETAIL, FORBIDDEN_DETAIL
from app.config import get_settings
from app.models.platform_announcement import PlatformAnnouncement, PlatformAnnouncementRead
from app.models.user import User
from app.schemas.platform_announcement import (
    PERIOD_INVALID_MESSAGE,
    TEXT_REQUIRED_MESSAGE,
    TITLE_REQUIRED_MESSAGE,
)
from app.security import INVALID_OPERATOR_TOKEN_DETAIL
from tests.conftest import create_user, login, organizations_for

ANNOUNCEMENTS = "/api/platform/announcements"
ALL_ANNOUNCEMENTS = f"{ANNOUNCEMENTS}/all"

TITLE = "Плановое собрание"
TEXT = "В субботу в 10:00 в холле первого этажа."

SERVICE_TOKEN = "unit-test-operator-service-token"
OPERATOR_HEADERS = {"X-Operator-Token": SERVICE_TOKEN}
WRONG_HEADERS = {"X-Operator-Token": "not-the-token"}


@pytest.fixture
def operator_token(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Настроенный секрет сервисного контура с чисткой кэша настроек."""
    monkeypatch.setenv("OPERATOR_SERVICE_TOKEN", SERVICE_TOKEN)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def _sign_in(client: TestClient, db_session: Session, email: str, role: str = "owner") -> User:
    """Создать пользователя с организацией заданной роли и войти им."""
    user = create_user(db_session, email=email)
    organizations_for(db_session, user, role=role)
    response = login(client, email)
    assert response.status_code == 200, response.text
    return user


def _login(client: TestClient, email: str) -> None:
    """Войти существующим пользователем (созданным ранее)."""
    response = login(client, email)
    assert response.status_code == 200, response.text


def _audit_count(db_session: Session) -> int:
    return db_session.scalar(select(func.count()).select_from(audit.AuditEvent.__table__)) or 0


# --- Создание из кабинета пользователя (роль в сессии) ----------------------


def test_create_announcement(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="ta-admin@example.com", role="admin")
    response = client.post(
        ANNOUNCEMENTS,
        json={"title": TITLE, "text": TEXT},
    )
    # `200`, а не `201`: общий `call()` оператора принимает только 200/204.
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["title"] == TITLE
    assert data["text"] == TEXT
    assert data["is_active"] is True
    assert data["author_id"] is not None
    assert data["organization_id"] is None  # по умолчанию — всем пользователям


def test_create_announcement_requires_session(client: TestClient) -> None:
    response = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    assert response.status_code == 401


def test_create_announcement_requires_operator_role(
    client: TestClient, db_session: Session
) -> None:
    _sign_in(client, db_session, email="ta-member@example.com", role="member")
    response = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    assert response.status_code == 403, response.text
    assert response.json() == {"detail": FORBIDDEN_DETAIL}


def test_create_announcement_publishes_in_future(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="tf-admin@example.com", role="admin")
    future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    response = client.post(
        ANNOUNCEMENTS,
        json={"title": TITLE, "text": TEXT, "published_at": future},
    )
    assert response.status_code == 200, response.text


def test_create_rejects_a_blank_title_or_text(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="blank-admin@example.com", role="admin")

    blank_title = client.post(ANNOUNCEMENTS, json={"title": "   ", "text": TEXT})
    blank_text = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": " \n "})

    assert blank_title.status_code == 422, blank_title.text
    assert TITLE_REQUIRED_MESSAGE in blank_title.text
    assert blank_text.status_code == 422, blank_text.text
    assert TEXT_REQUIRED_MESSAGE in blank_text.text


def test_create_rejects_an_inverted_period(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="period-admin@example.com", role="admin")
    start = datetime.now(UTC) + timedelta(days=2)
    end = start - timedelta(hours=1)
    response = client.post(
        ANNOUNCEMENTS,
        json={
            "title": TITLE,
            "text": TEXT,
            "published_at": start.isoformat(),
            "expires_at": end.isoformat(),
        },
    )
    assert response.status_code == 422, response.text
    assert PERIOD_INVALID_MESSAGE in response.text


# --- Создание из кабинета оператора (сервисный токен) -----------------------


def test_operator_can_create_without_a_user_session(
    client: TestClient, operator_token: None
) -> None:
    response = client.post(
        ANNOUNCEMENTS,
        headers=OPERATOR_HEADERS,
        json={"title": TITLE, "text": TEXT},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["title"] == TITLE
    # У оператора платформы нет строки в `users`: автор — `null`.
    assert data["author_id"] is None


def test_operator_wrong_token_is_unauthorized(client: TestClient, operator_token: None) -> None:
    response = client.post(
        ANNOUNCEMENTS,
        headers=WRONG_HEADERS,
        json={"title": TITLE, "text": TEXT},
    )
    assert response.status_code == 401
    assert response.json() == {"detail": INVALID_OPERATOR_TOKEN_DETAIL}


# --- Чтение -----------------------------------------------------------------


def test_list_active_unread_announcements(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="la-author@example.com", role="admin")
    client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    client.post(ANNOUNCEMENTS, json={"title": "Второе объявление", "text": "Текст второго"})

    # Другой пользователь — видит оба объявления.
    _sign_in(client, db_session, email="la-reader@example.com", role="member")
    response = client.get(ANNOUNCEMENTS)
    assert response.status_code == 200, response.text
    items = response.json()
    assert len(items) == 2
    assert {item["title"] for item in items} == {TITLE, "Второе объявление"}
    for item in items:
        assert item["is_active"] is True


def test_list_excludes_future_expired_and_foreign_organization(
    client: TestClient, db_session: Session
) -> None:
    author = _sign_in(client, db_session, email="lf-author@example.com", role="admin")
    organization_id = author.active_organization_id
    assert organization_id is not None
    now = datetime.now(UTC)
    payloads: list[dict[str, object]] = [
        {"title": "Сейчас", "text": TEXT},
        {
            "title": "В будущем",
            "text": TEXT,
            "published_at": (now + timedelta(days=1)).isoformat(),
        },
        {
            "title": "Истекло",
            "text": TEXT,
            "expires_at": (now - timedelta(hours=1)).isoformat(),
        },
        {"title": "Чужой организации", "text": TEXT, "organization_id": organization_id + 999},
    ]
    for payload in payloads:
        created = client.post(ANNOUNCEMENTS, json=payload)
        assert created.status_code == 200, created.text

    _sign_in(client, db_session, email="lf-reader@example.com", role="member")
    items = client.get(ANNOUNCEMENTS).json()
    assert [item["title"] for item in items] == ["Сейчас"]


def test_list_excludes_read_and_inactive(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="le-author@example.com", role="admin")
    client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    client.post(ANNOUNCEMENTS, json={"title": "Снятое", "text": "Текст", "is_active": False})

    reader = _sign_in(client, db_session, email="le-reader@example.com", role="member")
    response = client.get(ANNOUNCEMENTS)
    assert response.status_code == 200, response.text
    items = response.json()
    assert len(items) == 1
    assert items[0]["title"] == TITLE

    # Помечаем прочитанным — больше не показывается.
    announcement_id = items[0]["id"]
    read_response = client.post(f"{ANNOUNCEMENTS}/{announcement_id}/read")
    assert read_response.status_code == 204, read_response.text

    response = client.get(ANNOUNCEMENTS)
    assert response.status_code == 200, response.text
    assert response.json() == []

    row = db_session.get(PlatformAnnouncementRead, (reader.id, announcement_id))
    assert row is not None

    # Повторная отметка идемпотентна: тот же `204` без второй строки.
    assert client.post(f"{ANNOUNCEMENTS}/{announcement_id}/read").status_code == 204


def test_mark_read_nonexistent(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="mr-reader@example.com", role="member")
    response = client.post(f"{ANNOUNCEMENTS}/999999/read")
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": ANNOUNCEMENT_NOT_FOUND_DETAIL}


def test_operator_registry_lists_all_announcements(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    _sign_in(client, db_session, email="or-author@example.com", role="admin")
    client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    client.post(ANNOUNCEMENTS, json={"title": "Снятое", "text": "Текст", "is_active": False})
    now = datetime.now(UTC)
    client.post(
        ANNOUNCEMENTS,
        json={
            "title": "Истекло",
            "text": TEXT,
            "expires_at": (now - timedelta(hours=1)).isoformat(),
        },
    )

    response = client.get(ALL_ANNOUNCEMENTS, headers=OPERATOR_HEADERS)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3
    assert [item["title"] for item in body["items"]] == ["Истекло", "Снятое", TITLE]


def test_operator_registry_requires_the_service_token(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    """Сессия основного кабинета операторский реестр не открывает."""
    _sign_in(client, db_session, email="og-author@example.com", role="owner")
    missing = client.get(ALL_ANNOUNCEMENTS)
    wrong = client.get(ALL_ANNOUNCEMENTS, headers=WRONG_HEADERS)
    assert missing.status_code == 401
    assert missing.json() == {"detail": INVALID_OPERATOR_TOKEN_DETAIL}
    assert wrong.status_code == 401
    assert wrong.json() == {"detail": INVALID_OPERATOR_TOKEN_DETAIL}


# --- Снятие с публикации ----------------------------------------------------


def test_patch_deactivate_removes_for_all(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="pa-author@example.com", role="admin")
    created = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    assert created.status_code == 200, created.text
    announcement_id = created.json()["id"]

    _sign_in(client, db_session, email="pa-reader@example.com", role="member")
    assert len(client.get(ANNOUNCEMENTS).json()) == 1

    # Снова автор — снимает с публикации.
    _login(client, "pa-author@example.com")
    response = client.patch(f"{ANNOUNCEMENTS}/{announcement_id}", json={"is_active": False})
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False

    _login(client, "pa-reader@example.com")
    assert client.get(ANNOUNCEMENTS).json() == []


def test_operator_can_deactivate_with_service_token(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    _sign_in(client, db_session, email="od-author@example.com", role="admin")
    created = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    announcement_id = created.json()["id"]
    client.cookies.clear()

    response = client.patch(
        f"{ANNOUNCEMENTS}/{announcement_id}",
        headers=OPERATOR_HEADERS,
        json={"is_active": False},
    )

    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False
    row = db_session.get(PlatformAnnouncement, announcement_id)
    assert row is not None
    assert row.is_active is False


def test_patch_rejects_null_required_fields_and_inverted_period(
    client: TestClient, db_session: Session
) -> None:
    _sign_in(client, db_session, email="pv-author@example.com", role="admin")
    created = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    announcement_id = created.json()["id"]
    now = datetime.now(UTC)

    null_title = client.patch(f"{ANNOUNCEMENTS}/{announcement_id}", json={"title": None})
    inverted = client.patch(
        f"{ANNOUNCEMENTS}/{announcement_id}",
        json={
            "published_at": now.isoformat(),
            "expires_at": (now - timedelta(minutes=5)).isoformat(),
        },
    )

    assert null_title.status_code == 422, null_title.text
    assert inverted.status_code == 422, inverted.text
    assert inverted.json() == {"detail": PERIOD_INVALID_MESSAGE}


def test_patch_deactivate_ignores_unchanged_inverted_period(
    client: TestClient, db_session: Session
) -> None:
    """Снятие с публикации не перепроверяет период, если даты не меняются."""
    _sign_in(client, db_session, email="pv-legacy@example.com", role="admin")
    now = datetime.now(UTC)
    legacy = PlatformAnnouncement(
        title=TITLE,
        text=TEXT,
        published_at=now,
        expires_at=now - timedelta(hours=1),
        is_active=True,
    )
    db_session.add(legacy)
    db_session.commit()
    db_session.refresh(legacy)

    response = client.patch(f"{ANNOUNCEMENTS}/{legacy.id}", json={"is_active": False})

    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False


def test_patch_requires_operator_role(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="po-author@example.com", role="admin")
    created = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    announcement_id = created.json()["id"]

    _sign_in(client, db_session, email="po-member@example.com", role="member")
    response = client.patch(f"{ANNOUNCEMENTS}/{announcement_id}", json={"is_active": False})
    assert response.status_code == 403, response.text


def test_patch_nonexistent(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="pn-author@example.com", role="admin")
    response = client.patch(f"{ANNOUNCEMENTS}/999999", json={"is_active": False})
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": ANNOUNCEMENT_NOT_FOUND_DETAIL}


def test_patch_requires_session(client: TestClient) -> None:
    response = client.patch(f"{ANNOUNCEMENTS}/1", json={"is_active": False})
    assert response.status_code == 401


def test_get_requires_session(client: TestClient) -> None:
    response = client.get(ANNOUNCEMENTS)
    assert response.status_code == 401


# --- Журнал действий --------------------------------------------------------


def test_publication_is_audited(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="audit-author@example.com", role="admin")
    before = _audit_count(db_session)
    client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    after = _audit_count(db_session)
    assert after == before + 1

    event = db_session.execute(
        select(audit.AuditEvent).order_by(audit.AuditEvent.id.desc()).limit(1)
    ).scalar_one()
    assert event.action == "post_platform_announcements"
    assert event.actor_id is not None
    assert event.kind == "security"


def test_operator_publication_is_audited(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    before = _audit_count(db_session)
    response = client.post(
        ANNOUNCEMENTS,
        headers=OPERATOR_HEADERS,
        json={"title": TITLE, "text": TEXT},
    )
    assert response.status_code == 200, response.text
    assert _audit_count(db_session) == before + 1

    event = db_session.execute(
        select(audit.AuditEvent).order_by(audit.AuditEvent.id.desc()).limit(1)
    ).scalar_one()
    assert event.action == "post_platform_announcements"
    # Оператор кабинета — не пользователь платформы: актора у него нет.
    assert event.actor_id is None
    assert event.kind == "security"
