"""Права должностей организации: владелец, изоляция организаций и отказы."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.organization import Organization, OrganizationMember
from app.models.role_permission import ACCESS_ROLES, PERMISSION_FIELDS, RolePermission
from app.role_permissions import EXPORT_FORBIDDEN_DETAIL, IMPORT_FORBIDDEN_DETAIL
from app.security import issue_activation_token
from tests.conftest import (
    add_colleague,
    create_user,
    login,
    organizations_for,
    set_role_permissions,
    sign_in,
)

ACCESS_RIGHTS = "/api/organization/access-rights"
ALL_TRUE = dict.fromkeys(PERMISSION_FIELDS, True)


def setup_role(client: TestClient, db: Session, role: str) -> tuple[int, int]:
    user = sign_in(client, db)
    dorm = client.post("/api/dormitories", json={"name": "Дом", "client_name": "Завод"}).json()[
        "id"
    ]
    member = db.scalar(select(OrganizationMember).where(OrganizationMember.user_id == user.id))
    assert member is not None
    member.role = role
    if role == "commandant":
        # Комендант видит только свои дома, поэтому созданное общежитие
        # назначается ему куратором напрямую в базе: API этого сделать не даст.
        dormitory = db.get(Dormitory, dorm)
        assert dormitory is not None
        dormitory.curator_id = user.id
    db.commit()
    assert user.active_organization_id is not None
    return dorm, user.active_organization_id


def activate_owner(client: TestClient, db: Session, email: str) -> tuple[int, Organization]:
    user = create_user(db, email=email, is_active=False)
    token = issue_activation_token(db, user.id)
    db.commit()
    response = client.post(
        "/api/auth/activate",
        json={
            "token": token,
            "password": "new-password-123",
            "consent": True,
            "terms_accepted": True,
        },
    )
    assert response.status_code == 200, response.text
    db.refresh(user)
    assert user.active_organization_id is not None
    organization = db.get(Organization, user.active_organization_id)
    assert organization is not None
    return user.id, organization


def test_only_owner_of_organization_can_read_and_change_rights(
    client: TestClient, db_session: Session
) -> None:
    assert client.get(ACCESS_RIGHTS).status_code == 401
    assert (
        client.patch(ACCESS_RIGHTS + "/manager", json={"import_enabled": False}).status_code == 401
    )

    sign_in(client, db_session)
    body = client.get(ACCESS_RIGHTS).json()
    assert [item["role"] for item in body] == list(ACCESS_ROLES)
    assert all(
        item == {"role": item["role"], **ALL_TRUE} and "organization_id" not in item
        for item in body
    )


def test_checkbox_patch_preserves_other_rights_and_other_roles(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    response = client.patch(ACCESS_RIGHTS + "/manager", json={"import_enabled": False})
    assert response.status_code == 200, response.text
    assert response.json() == {
        **ALL_TRUE,
        "role": "manager",
        "import_enabled": False,
    }
    assert "organization_id" not in response.json()
    response = client.patch(ACCESS_RIGHTS + "/manager", json={"export_enabled": False})
    assert response.json() == {
        **ALL_TRUE,
        "role": "manager",
        "import_enabled": False,
        "export_enabled": False,
    }
    loaded = client.get(ACCESS_RIGHTS).json()
    assert loaded[0] == response.json()
    assert all(item["import_enabled"] and item["export_enabled"] for item in loaded[1:])


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"import_enabled": "false"},
        {"export_enabled": 0},
        {"export_enabled": None},
        {"role": "owner"},
        {"organization_id": 1},
        {"unknown_enabled": True},
    ],
)
def test_invalid_changes_are_rejected(
    client: TestClient, db_session: Session, payload: dict[str, object]
) -> None:
    sign_in(client, db_session)
    assert client.patch(ACCESS_RIGHTS + "/manager", json=payload).status_code == 422
    assert client.get(ACCESS_RIGHTS).json()[0]["import_enabled"] is True


@pytest.mark.parametrize("role", ["owner", "member", "unknown"])
def test_cannot_configure_other_roles(client: TestClient, db_session: Session, role: str) -> None:
    sign_in(client, db_session)
    assert (
        client.patch(f"{ACCESS_RIGHTS}/{role}", json={"import_enabled": False}).status_code == 422
    )


@pytest.mark.parametrize("role", ["admin", "manager", "commandant"])
def test_non_owner_gets_forbidden(client: TestClient, db_session: Session, role: str) -> None:
    _, organization_id = setup_role(client, db_session, role)
    set_role_permissions(db_session, organization_id, role, organization_enabled=False)
    for response in (
        client.get(ACCESS_RIGHTS),
        client.patch(ACCESS_RIGHTS + "/manager", json={"import_enabled": False}),
    ):
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": "Недостаточно прав"}


def test_user_without_organization_gets_not_found(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session, organization=False)
    for response in (
        client.get(ACCESS_RIGHTS),
        client.patch(ACCESS_RIGHTS + "/manager", json={"import_enabled": False}),
    ):
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": "Организация не найдена"}


def test_two_organizations_do_not_share_role_rights(
    client: TestClient, db_session: Session
) -> None:
    owner_a = sign_in(client, db_session, email="owner-a@example.com")
    organization_a = owner_a.active_organization_id
    assert organization_a is not None
    response = client.patch(ACCESS_RIGHTS + "/manager", json={"import_enabled": False})
    assert response.status_code == 200, response.text
    manager_a = add_colleague(
        db_session, organization_a, email="manager-a@example.com", role="manager"
    )

    owner_b = sign_in(client, db_session, email="owner-b@example.com")
    organization_b = owner_b.active_organization_id
    assert organization_b is not None and organization_b != organization_a
    loaded_b = client.get(ACCESS_RIGHTS).json()
    assert loaded_b[0]["import_enabled"] is True
    response = client.patch(ACCESS_RIGHTS + "/manager", json={"export_enabled": False})
    assert response.status_code == 200, response.text
    manager_b = add_colleague(
        db_session, organization_b, email="manager-b@example.com", role="manager"
    )

    assert login(client, manager_a.email).status_code == 200
    permissions_a = client.get("/api/me").json()["permissions"]
    assert permissions_a["import_enabled"] is False
    assert permissions_a["export_enabled"] is True

    assert login(client, manager_b.email).status_code == 200
    permissions_b = client.get("/api/me").json()["permissions"]
    assert permissions_b["import_enabled"] is True
    assert permissions_b["export_enabled"] is False


def test_switching_active_organization_changes_effective_rights(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session, email="switcher@example.com")
    organization_a, _member_a = organizations_for(db_session, user, role="manager")
    organization_b, _member_b = organizations_for(db_session, user, role="manager")
    user.active_organization_id = organization_a.id
    db_session.commit()
    set_role_permissions(db_session, organization_a.id, "manager", import_enabled=False)
    set_role_permissions(db_session, organization_b.id, "manager", import_enabled=True)

    assert login(client, user.email).status_code == 200
    assert client.get("/api/me").json()["permissions"]["import_enabled"] is False
    user.active_organization_id = organization_b.id
    db_session.commit()
    assert client.get("/api/me").json()["permissions"]["import_enabled"] is True


@pytest.mark.parametrize("role", [*ACCESS_ROLES, "member"])
def test_denied_roles_cannot_use_any_exchange_endpoint(
    client: TestClient, db_session: Session, role: str
) -> None:
    dorm, organization_id = setup_role(client, db_session, role)
    set_role_permissions(
        db_session,
        organization_id,
        "manager" if role == "member" else role,
        import_enabled=False,
        export_enabled=False,
    )
    assert client.get("/api/me").json()["permissions"] == {
        **ALL_TRUE,
        "import_enabled": False,
        "export_enabled": False,
    }
    exchange = f"/api/dormitories/{dorm}/data-transfer/residents"
    hostels = f"/api/dormitories/{dorm}/hostels/import"
    responses = [
        (client.get(exchange + "/template"), IMPORT_FORBIDDEN_DETAIL),
        (client.get(exchange + "/export"), EXPORT_FORBIDDEN_DETAIL),
        (
            client.post(exchange + "/import", files={"file": ("test.xlsx", b"invalid")}),
            IMPORT_FORBIDDEN_DETAIL,
        ),
        (client.get(hostels + "/template?month=2026-11-01"), IMPORT_FORBIDDEN_DETAIL),
        (client.post(hostels, files={"file": ("test.xlsx", b"invalid")}), IMPORT_FORBIDDEN_DETAIL),
        (client.post(hostels + "/1/confirm"), IMPORT_FORBIDDEN_DETAIL),
        (
            client.post("/api/personnel/export", json={"employee_ids": [str(uuid4())]}),
            EXPORT_FORBIDDEN_DETAIL,
        ),
    ]
    for response, detail in responses:
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": detail}


def test_import_and_export_are_independent_and_revoked_in_active_session(
    client: TestClient, db_session: Session
) -> None:
    dorm, organization_id = setup_role(client, db_session, "admin")
    exchange = f"/api/dormitories/{dorm}/data-transfer/residents"
    # Импорт отключён для всех ролей (#350), экспорт подчиняется своему праву.
    assert client.get(exchange + "/template").status_code == 403
    set_role_permissions(db_session, organization_id, "admin", import_enabled=False)
    assert client.get(exchange + "/template").status_code == 403
    assert client.get(exchange + "/export").status_code == 200
    set_role_permissions(
        db_session, organization_id, "admin", import_enabled=True, export_enabled=False
    )
    assert client.get(exchange + "/template").status_code == 403
    assert client.get(exchange + "/export").status_code == 403


def test_owner_always_keeps_both_rights(client: TestClient, db_session: Session) -> None:
    dorm, organization_id = setup_role(client, db_session, "owner")
    for role in ACCESS_ROLES:
        set_role_permissions(
            db_session, organization_id, role, import_enabled=False, export_enabled=False
        )
    assert client.get("/api/me").json()["permissions"] == ALL_TRUE
    exchange = f"/api/dormitories/{dorm}/data-transfer/residents"
    assert client.get(exchange + "/template").status_code == 403
    assert client.get(exchange + "/export").status_code == 200


def test_edit_permissions_are_partial_and_independent(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    response = client.patch(ACCESS_RIGHTS + "/manager", json={"overview_edit_enabled": False})
    assert response.status_code == 200, response.text
    assert response.json()["overview_edit_enabled"] is False
    assert response.json()["personnel_edit_enabled"] is True
    response = client.patch(ACCESS_RIGHTS + "/manager", json={"report_structure_enabled": False})
    assert response.json()["overview_edit_enabled"] is False
    assert response.json()["personnel_edit_enabled"] is True
    assert response.json()["report_structure_enabled"] is False


def test_activation_seeds_three_role_rows_with_all_rights(
    client: TestClient, db_session: Session
) -> None:
    _user_id, organization = activate_owner(client, db_session, "new-owner@example.com")
    rows = list(
        db_session.scalars(
            select(RolePermission).where(RolePermission.organization_id == organization.id)
        )
    )
    assert len(rows) == len(ACCESS_ROLES)
    assert {row.role for row in rows} == set(ACCESS_ROLES)
    for row in rows:
        assert {field: getattr(row, field) for field in PERMISSION_FIELDS} == ALL_TRUE


def test_invited_employee_activation_does_not_seed_role_rows(
    client: TestClient, db_session: Session
) -> None:
    _owner_id, organization = activate_owner(client, db_session, "seed-owner@example.com")
    invited = create_user(db_session, email="invited@example.com", is_active=False)
    db_session.add(
        OrganizationMember(
            organization_id=organization.id,
            user_id=invited.id,
            role="manager",
        )
    )
    invited.active_organization_id = organization.id
    token = issue_activation_token(db_session, invited.id)
    db_session.commit()

    response = client.post(
        "/api/auth/activate",
        json={
            "token": token,
            "password": "new-password-123",
            "consent": True,
            "terms_accepted": True,
        },
    )
    assert response.status_code == 200, response.text
    count = db_session.scalar(
        select(func.count())
        .select_from(RolePermission)
        .where(RolePermission.organization_id == organization.id)
    )
    assert count == len(ACCESS_ROLES)
    assert db_session.scalar(select(func.count()).select_from(Organization)) == 1


def test_removed_platform_routes_no_longer_answer_200(client: TestClient) -> None:
    for response in (
        client.get("/api/platform/access-rights"),
        client.patch(
            "/api/platform/access-rights/manager",
            json={"import_enabled": False},
        ),
    ):
        assert response.status_code != 200
        assert response.status_code == 404
