"""Справочник ролей и сотрудников CRM в шлюзе (#479)."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.organization import OrganizationMember
from app.models.role_permission import OrganizationRole
from app.role_permissions import ensure_system_role
from tests.conftest import (
    TEST_PASSWORD,
    create_user,
    login,
    organizations_for,
    sign_in,
)

ROLES = "/api/crm/directory/roles"
EMPLOYEES = "/api/crm/directory/employees"
FORBIDDEN = "Доступ к разделу «CRM» отключён для вашей должности"
ROLE_NOT_FOUND = "Роль не найдена"


def add_member(
    db_session: Session,
    organization_id: int,
    *,
    email: str,
    full_name: str,
    role_code: str = "manager",
    is_active: bool = True,
    deactivated: bool = False,
) -> int:
    role = ensure_system_role(db_session, organization_id, role_code)
    user = create_user(
        db_session,
        email=email,
        full_name=full_name,
        is_active=is_active,
    )
    user.active_organization_id = organization_id
    membership = OrganizationMember(
        organization_id=organization_id,
        user_id=user.id,
        role=role.code,
        role_id=role.id,
        deactivated_at=datetime.now(UTC) if deactivated else None,
    )
    db_session.add(membership)
    db_session.commit()
    db_session.refresh(user)
    return user.id


def role_id(db_session: Session, organization_id: int, code: str) -> int:
    role = ensure_system_role(db_session, organization_id, code)
    return role.id


def test_directory_roles_lists_organization_roles_sorted_by_id(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    membership = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == owner.id)
    )
    assert membership is not None
    custom = OrganizationRole(
        organization_id=membership.organization_id,
        name="Куратор заселения",
    )
    db_session.add(custom)
    db_session.commit()
    db_session.refresh(custom)

    response = client.get(ROLES)

    assert response.status_code == 200, response.text
    assert response.json() == [
        {"id": membership.role_id, "name": "Владелец"},
        {"id": role_id(db_session, membership.organization_id, "admin"), "name": "Администратор"},
        {"id": role_id(db_session, membership.organization_id, "manager"), "name": "Менеджер"},
        {"id": custom.id, "name": "Куратор заселения"},
    ]


def test_directory_employees_filters_role_active_and_deactivated_and_sorts(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    membership = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == owner.id)
    )
    assert membership is not None
    org_id = membership.organization_id
    first = add_member(
        db_session,
        org_id,
        email="Petrov@Example.com",
        full_name="Петров Пётр",
        role_code="manager",
    )
    second = add_member(
        db_session,
        org_id,
        email="anna@example.com",
        full_name="Анна Сидорова",
        role_code="manager",
    )
    add_member(
        db_session,
        org_id,
        email="admin@example.com",
        full_name="Админ Организации",
        role_code="admin",
    )
    add_member(
        db_session,
        org_id,
        email="inactive@example.com",
        full_name="Неактивный Сотрудник",
        role_code="manager",
        is_active=False,
    )
    add_member(
        db_session,
        org_id,
        email="deactivated@example.com",
        full_name="Деактивированный Сотрудник",
        role_code="manager",
        deactivated=True,
    )

    manager_role_id = role_id(db_session, org_id, "manager")
    response = client.get(EMPLOYEES, params={"role_id": manager_role_id})

    assert response.status_code == 200, response.text
    assert response.json() == [
        {"id": second, "full_name": "Анна Сидорова", "email": "anna@example.com"},
        {"id": first, "full_name": "Петров Пётр", "email": "petrov@example.com"},
    ]

    admin_role_id = role_id(db_session, org_id, "admin")
    admins = client.get(EMPLOYEES, params={"role_id": admin_role_id})
    assert admins.status_code == 200
    assert [item["full_name"] for item in admins.json()] == ["Админ Организации"]


def test_directory_employees_foreign_and_missing_role_and_bad_query(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    other_user = create_user(db_session, email="other@example.com")
    other_organization, other_membership = organizations_for(db_session, other_user)
    assert other_membership.role_id is not None

    response = client.get(EMPLOYEES, params={"role_id": other_membership.role_id})
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": ROLE_NOT_FOUND}

    assert client.get(EMPLOYEES, params={"role_id": 999999}).status_code == 404
    for params in ({}, {"role_id": "abc"}, {"role_id": 0}, {"role_id": -1}):
        bad = client.get(EMPLOYEES, params=params)
        assert bad.status_code == 422, params
        assert isinstance(bad.json()["detail"], list)
    assert other_organization.id


def patch_role_permissions(client: TestClient, role_name: str, permissions: dict[str, str]) -> None:
    roles = client.get("/api/organization/roles").json()["roles"]
    role = next(item for item in roles if item["name"] == role_name)
    response = client.patch(
        f"/api/organization/roles/{role['id']}", json={"permissions": permissions}
    )
    assert response.status_code == 200, response.text


def test_directory_rights_none_returns_403_and_view_allows(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    membership = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == owner.id)
    )
    assert membership is not None
    org_id = membership.organization_id
    add_member(
        db_session,
        org_id,
        email="manager@example.com",
        full_name="Менеджер Орлов",
        role_code="manager",
    )
    manager_role_id = role_id(db_session, org_id, "manager")
    patch_role_permissions(
        client, "Менеджер", {"crm_individual": "none", "crm_legal_entity": "none"}
    )

    assert login(client, "manager@example.com", TEST_PASSWORD).status_code == 200
    for url in (ROLES, f"{EMPLOYEES}?role_id={manager_role_id}"):
        denied = client.get(url)
        assert denied.status_code == 403, denied.text
        assert denied.json() == {"detail": FORBIDDEN}


def test_directory_view_right_is_enough(client: TestClient, db_session: Session) -> None:
    owner = sign_in(client, db_session)
    membership = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == owner.id)
    )
    assert membership is not None
    org_id = membership.organization_id
    colleague_id = add_member(
        db_session,
        org_id,
        email="viewer@example.com",
        full_name="Наблюдатель Николай",
        role_code="manager",
    )
    manager_role_id = role_id(db_session, org_id, "manager")
    patch_role_permissions(
        client, "Менеджер", {"crm_individual": "view", "crm_legal_entity": "none"}
    )
    assert login(client, "viewer@example.com", TEST_PASSWORD).status_code == 200

    roles = client.get(ROLES)
    assert roles.status_code == 200, roles.text
    employees = client.get(EMPLOYEES, params={"role_id": manager_role_id})
    assert employees.status_code == 200, employees.text
    assert employees.json() == [
        {
            "id": colleague_id,
            "full_name": "Наблюдатель Николай",
            "email": "viewer@example.com",
        }
    ]
