"""Платформенные баннеры-объявления (#414): ручки API.

Создание, чтение активных непрочитанных, отметка прочитанного, снятие с
публикации, защита гейтом роли и аудит публикации.
"""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.api.platform_announcements import ANNOUNCEMENT_NOT_FOUND_DETAIL, FORBIDDEN_DETAIL
from app.models.platform_announcement import PlatformAnnouncementRead
from app.models.user import User
from tests.conftest import create_user, login, organizations_for

ANNOUNCEMENTS = "/api/platform/announcements"

TITLE = "Плановое собрание"
TEXT = "В субботу в 10:00 в холле первого этажа."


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


def test_create_announcement(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="ta-admin@example.com", role="admin")
    response = client.post(
        ANNOUNCEMENTS,
        json={"title": TITLE, "text": TEXT},
    )
    assert response.status_code == 201, response.text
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
    assert response.status_code == 201, response.text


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


def test_mark_read_nonexistent(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="mr-reader@example.com", role="member")
    response = client.post(f"{ANNOUNCEMENTS}/999999/read")
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": ANNOUNCEMENT_NOT_FOUND_DETAIL}


def test_patch_deactivate_removes_for_all(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="pa-author@example.com", role="admin")
    create = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    announcement_id = create.json()["id"]

    _sign_in(client, db_session, email="pa-reader@example.com", role="member")
    assert len(client.get(ANNOUNCEMENTS).json()) == 1

    # Снова автор — снимает с публикации.
    _login(client, "pa-author@example.com")
    response = client.patch(
        f"{ANNOUNCEMENTS}/{announcement_id}", json={"is_active": False}
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False

    _login(client, "pa-reader@example.com")
    assert client.get(ANNOUNCEMENTS).json() == []


def test_patch_requires_operator_role(client: TestClient, db_session: Session) -> None:
    _sign_in(client, db_session, email="po-author@example.com", role="admin")
    create = client.post(ANNOUNCEMENTS, json={"title": TITLE, "text": TEXT})
    announcement_id = create.json()["id"]

    _sign_in(client, db_session, email="po-member@example.com", role="member")
    response = client.patch(
        f"{ANNOUNCEMENTS}/{announcement_id}", json={"is_active": False}
    )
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
