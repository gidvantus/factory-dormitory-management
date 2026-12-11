"""Смена роли сотрудника в списке участников организации (issue #372).

Роль участника меняется ручкой `PATCH /api/organization/members/{member_id}`.
Доступ открыт тому, кто правит организацию, — `owner`/`admin`; чужому участнику
сервер отвечает `404`, а не `403`, чтобы по коду ответа нельзя было перечислять
строки других организаций. Владельца и собственную роль менять нельзя.

Приглашение закрыто тем же гейтом: `manager`/`commandant` получают `403` и на
`PATCH`, и на `POST /invitations` — иначе `manager` выдал бы себе `admin`.
"""

from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.organization import OrganizationMember
from app.models.user import User
from app.security import create_access_token
from tests.conftest import add_colleague, create_user, login, organizations_for

OWNER_EMAIL = "owner@example.com"
ADMIN_EMAIL = "admin@example.com"
MANAGER_EMAIL = "manager@example.com"
COMMANDANT_EMAIL = "commandant@example.com"

FORBIDDEN = "Недостаточно прав"
OWNER_IMMUTABLE = "Роль владельца изменить нельзя"
SELF_IMMUTABLE = "Свою роль изменить нельзя"
MEMBER_NOT_FOUND = "Участник не найден"
INACTIVE_DETAIL = "Активируйте личный кабинет"


def owner_with_org(client: TestClient, db_session: Session) -> tuple[User, int, int]:
    """Владелец с организацией, вошедший в кабинет.

    Возвращает пользователя, id организации и id строки его членства.
    """
    owner = create_user(db_session, email=OWNER_EMAIL)
    organization, membership = organizations_for(db_session, owner)
    assert login(client, owner.email).status_code == 200
    return owner, organization.id, membership.id


def membership_for(db_session: Session, user: User) -> OrganizationMember:
    row = db_session.scalar(select(OrganizationMember).where(OrganizationMember.user_id == user.id))
    assert row is not None
    return row


def patch_role(client: TestClient, member_id: int, role: str) -> Response:
    return client.patch(f"/api/organization/members/{member_id}", json={"role": role})


# --- Смена роли доступным ролям ----------------------------------------------


def test_owner_changes_commandant_to_manager(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    colleague = add_colleague(db_session, organization_id, COMMANDANT_EMAIL, role="commandant")
    member_id = membership_for(db_session, colleague).id

    response = patch_role(client, member_id, "manager")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == member_id
    assert body["role"] == "manager"
    assert body["email"] == COMMANDANT_EMAIL


def test_admin_changes_manager_to_admin(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    add_colleague(db_session, organization_id, ADMIN_EMAIL, role="admin")
    target = add_colleague(db_session, organization_id, MANAGER_EMAIL, role="manager")
    member_id = membership_for(db_session, target).id
    assert login(client, ADMIN_EMAIL).status_code == 200

    response = patch_role(client, member_id, "admin")

    assert response.status_code == 200, response.text
    assert response.json()["role"] == "admin"


# --- Нет прав: менеджер и комендант ------------------------------------------


def test_manager_cannot_change_roles_nor_invite(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization_id, COMMANDANT_EMAIL, role="commandant")
    member_id = membership_for(db_session, target).id
    add_colleague(db_session, organization_id, MANAGER_EMAIL, role="manager")
    assert login(client, MANAGER_EMAIL).status_code == 200

    changed = patch_role(client, member_id, "manager")
    invited = client.post(
        "/api/organization/invitations",
        json={"email": "novyi@example.com", "full_name": "Петров Пётр", "role": "manager"},
    )

    assert changed.status_code == 403, changed.text
    assert changed.json()["detail"] == FORBIDDEN
    assert invited.status_code == 403, invited.text
    assert invited.json()["detail"] == FORBIDDEN


# --- Владелец и своя строка ---------------------------------------------------


def test_admin_cannot_change_the_owner(client: TestClient, db_session: Session) -> None:
    _, organization_id, owner_member_id = owner_with_org(client, db_session)
    add_colleague(db_session, organization_id, ADMIN_EMAIL, role="admin")
    assert login(client, ADMIN_EMAIL).status_code == 200

    response = patch_role(client, owner_member_id, "admin")

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == OWNER_IMMUTABLE


def test_admin_cannot_change_own_role(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    admin = add_colleague(db_session, organization_id, ADMIN_EMAIL, role="admin")
    admin_member_id = membership_for(db_session, admin).id
    assert login(client, ADMIN_EMAIL).status_code == 200

    response = patch_role(client, admin_member_id, "manager")

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == SELF_IMMUTABLE


# --- Чужая организация и несуществующий участник ----------------------------


def test_member_of_another_organization_is_not_found(
    client: TestClient, db_session: Session
) -> None:
    owner_with_org(client, db_session)
    stranger = create_user(db_session, email="stranger@example.com")
    _, stranger_membership = organizations_for(db_session, stranger, name="ООО Чужая")

    response = patch_role(client, stranger_membership.id, "admin")

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == MEMBER_NOT_FOUND


def test_unknown_member_is_not_found(client: TestClient, db_session: Session) -> None:
    owner_with_org(client, db_session)

    response = patch_role(client, 999_999, "admin")

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == MEMBER_NOT_FOUND


# --- Валидация тела -----------------------------------------------------------


def test_owner_role_and_member_role_are_rejected(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    colleague = add_colleague(db_session, organization_id, COMMANDANT_EMAIL, role="commandant")
    member_id = membership_for(db_session, colleague).id

    owner_role = patch_role(client, member_id, "owner")
    member_role = patch_role(client, member_id, "member")

    assert owner_role.status_code == 422, owner_role.text
    assert member_role.status_code == 422, member_role.text


def test_extra_field_is_rejected(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    colleague = add_colleague(db_session, organization_id, COMMANDANT_EMAIL, role="commandant")
    member_id = membership_for(db_session, colleague).id

    response = client.patch(
        f"/api/organization/members/{member_id}",
        json={"role": "manager", "full_name": "Нельзя"},
    )

    assert response.status_code == 422, response.text


# --- Авторизация и неактивный кабинет ----------------------------------------


def test_without_a_session_returns_401(client: TestClient) -> None:
    assert client.patch("/api/organization/members/1", json={"role": "manager"}).status_code == 401


def test_inactive_user_gets_403_on_role_change(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    colleague = add_colleague(db_session, organization_id, MANAGER_EMAIL, role="manager")
    membership = membership_for(db_session, colleague)
    # Неактивной учётке пароль неизвестен: сессию ставим токеном напрямую.
    settings = get_settings()
    client.cookies.set(settings.session_cookie_name, create_access_token(str(colleague.id)))
    db_session.get(User, colleague.id).is_active = False
    db_session.commit()

    response = patch_role(client, membership.id, "admin")

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == INACTIVE_DETAIL


# --- Приглашение и роль ещё не активированного сотрудника --------------------


def test_changing_role_of_an_invited_inactive_member_works(
    client: TestClient, db_session: Session
) -> None:
    _, _, _ = owner_with_org(client, db_session)
    created = client.post(
        "/api/organization/invitations",
        json={"email": "novyi@example.com", "full_name": "Петров Пётр", "role": "commandant"},
    )
    assert created.status_code == 201, created.text
    member_id = created.json()["id"]

    response = patch_role(client, member_id, "manager")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "manager"
    assert body["is_active"] is False


def test_owner_can_invite(client: TestClient, db_session: Session) -> None:
    owner_with_org(client, db_session)

    response = client.post(
        "/api/organization/invitations",
        json={"email": "novyi@example.com", "full_name": "Петров Пётр", "role": "manager"},
    )

    assert response.status_code == 201, response.text


def test_admin_can_invite(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    add_colleague(db_session, organization_id, ADMIN_EMAIL, role="admin")
    assert login(client, ADMIN_EMAIL).status_code == 200

    response = client.post(
        "/api/organization/invitations",
        json={"email": "novyi@example.com", "full_name": "Петров Пётр", "role": "manager"},
    )

    assert response.status_code == 201, response.text
