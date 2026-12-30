"""Смена роли сотрудника в списке участников организации (issue #372, #468).

Роль участника меняется ручкой `PATCH /api/organization/members/{member_id}` по
`role_id` из ролей организации. Доступ открыт участнику с правом `members`
уровня edit (по умолчанию — владелец и администратор). Чужой участник — `404`.
Владельца и собственную роль менять нельзя.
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
MEMBERS_EDIT = "Нет права на изменение раздела «Сотрудники»"
OWNER_IMMUTABLE = "Роль владельца изменить нельзя"
SELF_IMMUTABLE = "Свою роль изменить нельзя"
MEMBER_NOT_FOUND = "Участник не найден"
INACTIVE_DETAIL = "Активируйте личный кабинет"
ROLE_NAMES = {
    "owner": "Владелец",
    "admin": "Администратор",
    "manager": "Менеджер",
    "commandant": "Комендант",
}


def owner_with_org(client: TestClient, db_session: Session) -> tuple[User, int, int]:
    owner = create_user(db_session, email=OWNER_EMAIL)
    organization, membership = organizations_for(db_session, owner)
    assert login(client, owner.email).status_code == 200
    return owner, organization.id, membership.id


def membership_for(db_session: Session, user: User) -> OrganizationMember:
    row = db_session.scalar(select(OrganizationMember).where(OrganizationMember.user_id == user.id))
    assert row is not None
    return row


def role_id_for(db_session: Session, organization_id: int, code: str) -> int:
    from app.models.role_permission import OrganizationRole

    role = db_session.scalar(
        select(OrganizationRole).where(
            OrganizationRole.organization_id == organization_id,
            OrganizationRole.code == code,
        )
    )
    assert role is not None
    return role.id


def patch_role(client: TestClient, member_id: int, role_id: int) -> Response:
    return client.patch(f"/api/organization/members/{member_id}", json={"role_id": role_id})


def test_owner_changes_commandant_to_manager(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    colleague = add_colleague(db_session, organization_id, COMMANDANT_EMAIL, role="commandant")
    member_id = membership_for(db_session, colleague).id
    manager_id = role_id_for(db_session, organization_id, "manager")

    response = patch_role(client, member_id, manager_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == member_id
    assert body["role"] == "manager"
    assert body["role_name"] == "Менеджер"
    assert body["email"] == COMMANDANT_EMAIL


def test_admin_changes_manager_to_admin(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    add_colleague(db_session, organization_id, ADMIN_EMAIL, role="admin")
    target = add_colleague(db_session, organization_id, MANAGER_EMAIL, role="manager")
    member_id = membership_for(db_session, target).id
    admin_role_id = role_id_for(db_session, organization_id, "admin")
    assert login(client, ADMIN_EMAIL).status_code == 200

    response = patch_role(client, member_id, admin_role_id)

    assert response.status_code == 200, response.text
    assert response.json()["role"] == "admin"
    assert response.json()["role_name"] == "Администратор"


def test_manager_cannot_change_roles_nor_invite(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization_id, COMMANDANT_EMAIL, role="commandant")
    member_id = membership_for(db_session, target).id
    add_colleague(db_session, organization_id, MANAGER_EMAIL, role="manager")
    assert login(client, MANAGER_EMAIL).status_code == 200
    manager_role_id = role_id_for(db_session, organization_id, "manager")

    changed = client.patch(
        f"/api/organization/members/{member_id}", json={"role_id": manager_role_id}
    )
    invited = client.post(
        "/api/organization/invitations",
        json={"email": "novyi@example.com", "full_name": "Петров Пётр", "role_id": manager_role_id},
    )

    assert changed.status_code == 403, changed.text
    assert changed.json()["detail"] == MEMBERS_EDIT
    assert invited.status_code == 403, invited.text
    assert invited.json()["detail"] == MEMBERS_EDIT


def test_admin_cannot_change_the_owner(client: TestClient, db_session: Session) -> None:
    _, organization_id, owner_member_id = owner_with_org(client, db_session)
    add_colleague(db_session, organization_id, ADMIN_EMAIL, role="admin")
    admin_role_id = role_id_for(db_session, organization_id, "admin")
    assert login(client, ADMIN_EMAIL).status_code == 200

    response = patch_role(client, owner_member_id, admin_role_id)

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == OWNER_IMMUTABLE


def test_admin_cannot_change_own_role(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    admin = add_colleague(db_session, organization_id, ADMIN_EMAIL, role="admin")
    admin_member_id = membership_for(db_session, admin).id
    manager_id = role_id_for(db_session, organization_id, "manager")
    assert login(client, ADMIN_EMAIL).status_code == 200

    response = patch_role(client, admin_member_id, manager_id)

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == SELF_IMMUTABLE


def test_member_of_another_organization_is_not_found(
    client: TestClient, db_session: Session
) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    stranger = create_user(db_session, email="stranger@example.com")
    _, stranger_membership = organizations_for(db_session, stranger, name="ООО Чужая")
    admin_role_id = role_id_for(db_session, organization_id, "admin")

    response = patch_role(client, stranger_membership.id, admin_role_id)

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == MEMBER_NOT_FOUND


def test_unknown_member_is_not_found(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    admin_role_id = role_id_for(db_session, organization_id, "admin")

    response = patch_role(client, 999_999, admin_role_id)

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == MEMBER_NOT_FOUND


def test_owner_role_and_unknown_role_are_rejected(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    colleague = add_colleague(db_session, organization_id, COMMANDANT_EMAIL, role="commandant")
    member_id = membership_for(db_session, colleague).id
    roles = client.get("/api/organization/roles").json()["roles"]
    owner_role_id = next(item["id"] for item in roles if item["is_owner"])

    owner_role = client.patch(
        f"/api/organization/members/{member_id}", json={"role_id": owner_role_id}
    )
    unknown_role = client.patch(f"/api/organization/members/{member_id}", json={"role_id": 999_999})

    assert owner_role.status_code == 422, owner_role.text
    assert owner_role.json() == {"detail": "Роль не найдена"}
    assert unknown_role.status_code == 422, unknown_role.text
    assert unknown_role.json() == {"detail": "Роль не найдена"}


def test_extra_field_and_old_role_field_are_rejected(
    client: TestClient, db_session: Session
) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    colleague = add_colleague(db_session, organization_id, COMMANDANT_EMAIL, role="commandant")
    member_id = membership_for(db_session, colleague).id
    manager_role_id = role_id_for(db_session, organization_id, "manager")

    extra = client.patch(
        f"/api/organization/members/{member_id}",
        json={"role_id": manager_role_id, "full_name": "Нельзя"},
    )
    old = client.patch(
        f"/api/organization/members/{member_id}",
        json={"role": "manager"},
    )

    assert extra.status_code == 422, extra.text
    assert old.status_code == 422, old.text


def test_without_a_session_returns_401(client: TestClient) -> None:
    assert client.patch("/api/organization/members/1", json={"role_id": 1}).status_code == 401


def test_inactive_user_gets_403_on_role_change(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    colleague = add_colleague(db_session, organization_id, MANAGER_EMAIL, role="manager")
    membership = membership_for(db_session, colleague)
    settings = get_settings()
    client.cookies.set(settings.session_cookie_name, create_access_token(str(colleague.id)))
    db_session.get(User, colleague.id).is_active = False
    db_session.commit()

    response = client.patch(f"/api/organization/members/{membership.id}", json={"role_id": 999_999})

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == INACTIVE_DETAIL


def test_changing_role_of_an_invited_inactive_member_works(
    client: TestClient, db_session: Session
) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    manager_role_id = role_id_for(db_session, organization_id, "manager")
    admin_role_id = role_id_for(db_session, organization_id, "admin")
    created = client.post(
        "/api/organization/invitations",
        json={
            "email": "novyi@example.com",
            "full_name": "Петров Пётр",
            "role_id": manager_role_id,
        },
    )
    assert created.status_code == 201, created.text
    member_id = created.json()["id"]

    response = client.patch(
        f"/api/organization/members/{member_id}", json={"role_id": admin_role_id}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "admin"
    assert body["role_name"] == "Администратор"
    assert body["is_active"] is False


def test_owner_can_invite(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    manager_role_id = role_id_for(db_session, organization_id, "manager")

    response = client.post(
        "/api/organization/invitations",
        json={
            "email": "novyi@example.com",
            "full_name": "Петров Пётр",
            "role_id": manager_role_id,
        },
    )

    assert response.status_code == 201, response.text


def test_admin_can_invite(client: TestClient, db_session: Session) -> None:
    _, organization_id, _ = owner_with_org(client, db_session)
    add_colleague(db_session, organization_id, ADMIN_EMAIL, role="admin")
    assert login(client, ADMIN_EMAIL).status_code == 200
    manager_role_id = role_id_for(db_session, organization_id, "manager")

    response = client.post(
        "/api/organization/invitations",
        json={
            "email": "novyi@example.com",
            "full_name": "Петров Пётр",
            "role_id": manager_role_id,
        },
    )

    assert response.status_code == 201, response.text
