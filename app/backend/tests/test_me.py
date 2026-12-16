"""Личный кабинет: GET /api/me."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from tests.conftest import TEST_PASSWORD, create_user, login, organizations_for, register_user


def test_me_without_cookie_returns_401(client: TestClient) -> None:
    response = client.get("/api/me")
    assert response.status_code == 401


def test_me_with_cookie_returns_email_and_full_name(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session, full_name="Петров Пётр Петрович")
    assert login(client, user.email).status_code == 200

    response = client.get("/api/me")

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == user.email
    assert body["full_name"] == "Петров Пётр Петрович"
    assert body["created_at"]
    assert body["is_active"] is True


def test_me_does_not_return_the_password(client: TestClient, db_session: Session) -> None:
    user = create_user(db_session)
    assert login(client, user.email).status_code == 200

    response = client.get("/api/me")

    assert "password" not in response.json()
    assert "password_hash" not in response.json()
    assert TEST_PASSWORD not in response.text
    assert user.password_hash not in response.text


def test_me_of_inactive_user_answers_200_with_false(
    client: TestClient, db_session: Session
) -> None:
    """Неактивный вход разрешён: фронт по этому признаку уводит на активацию."""
    user = create_user(db_session, is_active=False)

    assert login(client, user.email).status_code == 200
    response = client.get("/api/me")

    assert response.status_code == 200
    assert response.json()["is_active"] is False


def test_me_rejects_token_signed_with_another_secret(client: TestClient) -> None:
    settings = get_settings()
    foreign = jwt.encode({"sub": "1"}, "another-secret-value-0123456789-abcdef", algorithm="HS256")
    client.cookies.set(settings.session_cookie_name, foreign)

    assert client.get("/api/me").status_code == 401


def test_me_rejects_expired_token(client: TestClient) -> None:
    settings = get_settings()
    expired = jwt.encode(
        {"sub": "1", "exp": datetime.now(UTC) - timedelta(seconds=1)},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    client.cookies.set(settings.session_cookie_name, expired)

    assert client.get("/api/me").status_code == 401


def test_me_rejects_token_of_unknown_user(client: TestClient) -> None:
    settings = get_settings()
    unknown = jwt.encode({"sub": "999"}, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    client.cookies.set(settings.session_cookie_name, unknown)

    assert client.get("/api/me").status_code == 401


# --- Роль в организации (issue #74) -------------------------------------------
#
# Роль нужна кабинету: по ней меню показывает разделы уровня владельца
# («Журнал»). Отдельная схема `MeResponse` держит это поле только у профиля,
# чтобы ответы входа и активации не изменились.


def test_me_returns_owner_role(client: TestClient, db_session: Session) -> None:
    user = create_user(db_session, email="owner@example.com")
    organizations_for(db_session, user)
    assert login(client, user.email).status_code == 200

    response = client.get("/api/me")

    assert response.status_code == 200
    assert response.json()["role"] == "owner"


def test_me_returns_null_role_without_organization(client: TestClient, db_session: Session) -> None:
    """Организации ещё нет (кабинет не активирован) — роль пустая, а не отказ."""
    user = create_user(db_session, email="noorg@example.com", is_active=False)
    assert login(client, user.email).status_code == 200

    response = client.get("/api/me")

    assert response.status_code == 200
    assert response.json()["role"] is None
    assert response.json()["is_active"] is False


def test_me_returns_employee_role(client: TestClient, db_session: Session) -> None:
    """Роль сотрудника тоже видна — по ней фронт решает, что ему закрыто."""
    user = create_user(db_session, email="admin@example.com")
    organizations_for(db_session, user, role="admin")
    assert login(client, user.email).status_code == 200

    assert client.get("/api/me").json()["role"] == "admin"


def test_login_response_has_no_role_field(client: TestClient, db_session: Session) -> None:
    """Поле добавлено только профилю: контракт входа не изменился."""
    user = create_user(db_session, email="worker@example.com")
    organizations_for(db_session, user)

    response = login(client, user.email)

    assert response.status_code == 200
    assert "role" not in response.json()


def test_register_response_has_no_role_field(client: TestClient) -> None:
    created = register_user(client)

    assert "role" not in created


# --- PATCH /api/me: своё ФИО (#346) -------------------------------------------


def test_patch_me_updates_full_name_and_keeps_email(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session, email="edit@example.com", full_name="Старое Имя")
    organizations_for(db_session, user, role="commandant")
    assert login(client, user.email).status_code == 200

    response = client.patch("/api/me", json={"full_name": "Новое   Имя"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["full_name"] == "Новое Имя"
    assert body["email"] == "edit@example.com"
    assert body["role"] == "commandant"
    assert client.get("/api/me").json()["full_name"] == "Новое Имя"
    db_session.refresh(user)
    assert user.full_name == "Новое Имя"


@pytest.mark.parametrize("payload", [{}, {"full_name": ""}, {"full_name": "   "}])
def test_patch_me_rejects_empty_full_name(
    client: TestClient, db_session: Session, payload: dict[str, object]
) -> None:
    user = create_user(db_session)
    assert login(client, user.email).status_code == 200

    assert client.patch("/api/me", json=payload).status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"full_name": "Имя", "email": "other@example.com"},
        {"full_name": "Имя", "role": "owner"},
    ],
)
def test_patch_me_rejects_other_fields(
    client: TestClient, db_session: Session, payload: dict[str, object]
) -> None:
    user = create_user(db_session)
    assert login(client, user.email).status_code == 200

    assert client.patch("/api/me", json=payload).status_code == 422
    assert client.get("/api/me").json()["email"] == user.email


def test_patch_me_requires_a_session(client: TestClient) -> None:
    assert client.patch("/api/me", json={"full_name": "Имя"}).status_code == 401
