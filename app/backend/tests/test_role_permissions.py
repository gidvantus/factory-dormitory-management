"""Роли организации, каталог прав «Просмотр / Изменение» и отказы API."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.organization import Organization, OrganizationMember
from app.models.role_permission import OrganizationRole
from app.permission_catalog import PERMISSION_KEYS
from app.role_permissions import (
    EXPORT_FORBIDDEN_DETAIL,
    IMPORT_FORBIDDEN_DETAIL,
    ensure_system_role,
)
from app.security import issue_activation_token
from tests.conftest import (
    add_colleague,
    create_user,
    login,
    set_role_permissions,
    sign_in,
)

ROLES = "/api/organization/roles"
ROLE_OPTIONS = "/api/organization/role-options"


def setup_role(client: TestClient, db: Session, role: str) -> tuple[int, int]:
    user = sign_in(client, db)
    dorm = client.post("/api/dormitories", json={"name": "Дом", "client_name": "Завод"}).json()[
        "id"
    ]
    member = db.scalar(select(OrganizationMember).where(OrganizationMember.user_id == user.id))
    assert member is not None
    code = "manager" if role == "member" else role
    role_obj = ensure_system_role(db, member.organization_id, code)
    member.role_id = role_obj.id
    member.role = role_obj.code
    if role == "commandant":
        dormitory = db.get(Dormitory, dorm)
        assert dormitory is not None
        dormitory.curator_id = user.id
    db.commit()
    assert user.active_organization_id is not None
    return dorm, user.active_organization_id


def role_by_code(db: Session, organization_id: int, code: str) -> OrganizationRole:
    role = db.scalar(
        select(OrganizationRole).where(
            OrganizationRole.organization_id == organization_id,
            OrganizationRole.code == code,
        )
    )
    assert role is not None
    return role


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


def test_only_owner_can_read_roles_and_anonymous_is_401(client: TestClient, db: Session) -> None:
    assert client.get(ROLES).status_code == 401
    assert client.post(ROLES, json={"name": "Роль", "permissions": {}}).status_code == 401

    sign_in(client, db)
    response = client.get(ROLES)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["key"] for item in body["catalog"]] == list(PERMISSION_KEYS)
    owner = next(item for item in body["roles"] if item["is_owner"])
    assert owner["name"] == "Владелец"
    assert owner["permissions"] == dict.fromkeys(PERMISSION_KEYS, "edit")
    assert {item["name"] for item in body["roles"] if not item["is_owner"]} == {
        "Администратор",
        "Менеджер",
    }


@pytest.mark.parametrize("role", ["admin", "manager", "commandant"])
def test_non_owner_gets_forbidden_on_roles_crud(client: TestClient, db: Session, role: str) -> None:
    setup_role(client, db, role)
    for response in (
        client.get(ROLES),
        client.post(ROLES, json={"name": "Роль", "permissions": {}}),
        client.patch(f"{ROLES}/1", json={"name": "Роль"}),
        client.delete(f"{ROLES}/1"),
    ):
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": "Недостаточно прав"}


def test_catalog_matches_contract_levels_and_parents(client: TestClient, db: Session) -> None:
    sign_in(client, db)
    catalog = {item["key"]: item for item in client.get(ROLES).json()["catalog"]}
    assert catalog["overview"]["levels"] == ["view", "edit"]
    assert catalog["dormitories"]["levels"] == ["view", "edit"]
    assert catalog["table_settings"]["levels"] == ["edit"]
    assert catalog["table_settings"]["view_label"] is None
    assert catalog["table_settings"]["parent"] == "dormitories"
    assert catalog["import"]["parent"] == "personnel"
    assert catalog["export"]["parent"] == "dormitories"
    assert catalog["report_structure"]["parent"] == "dormitories"
    assert catalog["hostels"]["levels"] == ["view", "edit"]
    assert len(catalog) == 17


def test_create_role_and_hierarchy_validation(client: TestClient, db: Session) -> None:
    sign_in(client, db)
    created = client.post(
        ROLE_OPTIONS,
        json={},
    )
    assert created.status_code == 405

    payload = {
        "name": "  Дежурная смена  ",
        "description": "Смена на объекте",
        "only_own_dormitories": True,
        "permissions": {
            "overview": "view",
            "dormitories": "edit",
            "table_settings": "edit",
            "hostels": "none",
        },
    }
    response = client.post(ROLES, json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Дежурная смена"
    assert body["description"] == "Смена на объекте"
    assert body["only_own_dormitories"] is True
    assert body["is_owner"] is False
    assert body["permissions"]["dormitories"] == "edit"
    assert body["permissions"]["table_settings"] == "edit"
    assert body["permissions"]["overview"] == "view"
    assert body["permissions"]["documents"] == "none"
    assert set(body["permissions"]) == set(PERMISSION_KEYS)

    duplicate = client.post(ROLES, json={"name": "дежурная смена", "permissions": {}})
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Роль с таким названием уже есть"}

    empty = client.post(ROLES, json={"name": "   ", "permissions": {}})
    assert empty.status_code == 422
    assert empty.json() == {"detail": "Укажите название роли"}

    unknown = client.post(ROLES, json={"name": "Роль", "permissions": {"unknown": "view"}})
    assert unknown.status_code == 422
    assert unknown.json() == {"detail": "Неизвестное право: unknown"}

    bad_level = client.post(ROLES, json={"name": "Роль", "permissions": {"overview": "read"}})
    assert bad_level.status_code == 422
    assert bad_level.json() == {"detail": "Недопустимый уровень права «overview»"}

    view_on_edit_only = client.post(
        ROLE_OPTIONS.replace("role-options", "roles"),
        json={"name": "Роль", "permissions": {"table_settings": "view"}},
    )
    assert view_on_edit_only.status_code == 422
    assert view_on_edit_only.json() == {"detail": "Недопустимый уровень права «table_settings»"}

    missing_parent = client.post(
        ROLES,
        json={"name": "Роль", "permissions": {"table_settings": "edit"}},
    )
    assert missing_parent.status_code == 422
    assert missing_parent.json() == {
        "detail": "Право «Настройки таблиц общежития» требует просмотра раздела «Общежития»"
    }

    missing_import_parent = client.post(
        ROLES,
        json={"name": "Роль", "permissions": {"import": "edit"}},
    )
    assert missing_import_parent.status_code == 422
    assert missing_import_parent.json() == {
        "detail": "Право «Импорт» требует просмотра раздела «Персонал»"
    }

    parent_view_ok = client.post(
        ROLES,
        json={
            "name": "Роль",
            "permissions": {"overview": "edit", "import": "edit", "personnel": "view"},
        },
    )
    assert parent_view_ok.status_code == 201, parent_view_ok.text
    assert parent_view_ok.json()["permissions"]["overview"] == "edit"


def test_patch_and_delete_role(client: TestClient, db: Session) -> None:
    user = sign_in(client, db)
    assert user.active_organization_id is not None
    body = client.get(ROLES).json()
    owner = next(item for item in body["roles"] if item["is_owner"])
    manager = next(item for item in body["roles"] if item["name"] == "Менеджер")

    immutable = client.patch(f"{ROLES}/{owner['id']}", json={"name": "Другое"})
    assert immutable.status_code == 403
    assert immutable.json() == {"detail": "Роль владельца изменить нельзя"}
    assert client.delete(f"{ROLES}/{owner['id']}").status_code == 403

    missing = client.patch(f"{ROLES}/999999", json={"name": "Другое"})
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Роль не найдена"}

    created = client.post(
        ROLES,
        json={
            "name": "Сезонный сотрудник",
            "permissions": {"overview": "view"},
        },
    ).json()
    patched = client.patch(
        f"{ROLES}/{created['id']}",
        json={
            "name": "Сезонный сотрудник 2",
            "description": "Лето",
            "only_own_dormitories": True,
            "permissions": {"overview": "edit", "documents": "view"},
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Сезонный сотрудник 2"
    assert patched.json()["permissions"]["overview"] == "edit"
    assert patched.json()["permissions"]["documents"] == "view"

    duplicate = client.patch(f"{ROLES}/{created['id']}", json={"name": manager["name"]})
    assert duplicate.status_code == 409

    deleted = client.delete(f"{ROLES}/{created['id']}")
    assert deleted.status_code == 204


def test_assigned_role_cannot_be_deleted_and_permissions_apply_next_me(
    client: TestClient, db: Session
) -> None:
    owner = sign_in(client, db, email="owner-roles@example.com")
    assert owner.active_organization_id is not None
    organization_id = owner.active_organization_id
    created = client.post(
        ROLES,
        json={
            "name": "Смотритель",
            "permissions": {"overview": "view", "crm_individual": "view"},
        },
    ).json()
    invite = client.post(
        "/api/organization/invitations",
        json={"email": "keeper@example.com", "full_name": "Петров Пётр", "role_id": created["id"]},
    )
    assert invite.status_code == 201, invite.text
    assert invite.json()["role_id"] == created["id"]
    assert invite.json()["role_name"] == "Смотритель"

    keeper = add_colleague(db, organization_id, email="active-keeper@example.com", role="manager")
    keeper_member = db.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == keeper.id)
    )
    assert keeper_member is not None
    assert login(client, owner.email).status_code == 200
    assigned = client.patch(
        f"/api/organization/members/{keeper_member.id}", json={"role_id": created["id"]}
    )
    assert assigned.status_code == 200, assigned.text

    assigned_delete = client.delete(f"{ROLES}/{created['id']}")
    assert assigned_delete.status_code == 409
    assert assigned_delete.json() == {"detail": "Роль назначена сотрудникам"}

    assert login(client, keeper.email).status_code == 200
    assert client.get("/api/me").json()["permissions"]["overview"] == "view"
    assert client.get("/api/me").json()["permissions"]["crm_individual"] == "view"
    assert client.get("/api/me").json()["permissions"]["dormitories"] == "none"

    assert login(client, owner.email).status_code == 200
    changed = client.patch(
        f"{ROLES}/{created['id']}",
        json={"permissions": {"overview": "edit", "dormitories": "view"}},
    )
    assert changed.status_code == 200, changed.text
    assert login(client, keeper.email).status_code == 200
    permissions = client.get("/api/me").json()["permissions"]
    assert permissions["overview"] == "edit"
    assert permissions["dormitories"] == "view"
    assert permissions["crm_individual"] == "none"

    # Смена роли на другую и на владельца/чужую.
    assert login(client, owner.email).status_code == 200
    options = client.get(ROLE_OPTIONS)
    assert options.status_code == 200
    names = {item["name"] for item in options.json()}
    assert "Смотритель" in names and "Владелец" not in names
    owner_role_id = next(
        item["id"] for item in client.get(ROLES).json()["roles"] if item["is_owner"]
    )
    to_owner = client.patch(
        f"/api/organization/members/{keeper_member.id}", json={"role_id": owner_role_id}
    )
    assert to_owner.status_code == 422
    assert to_owner.json() == {"detail": "Роль не найдена"}

    manager_id = role_by_code(db, organization_id, "manager").id
    changed_role = client.patch(
        f"/api/organization/members/{keeper_member.id}", json={"role_id": manager_id}
    )
    assert changed_role.status_code == 200, changed_role.text
    assert changed_role.json()["role_id"] == manager_id
    assert changed_role.json()["role_name"] == "Менеджер"

    # После смены роли роль без участников удаляется (но приглашённый ещё в ней).
    assert client.delete(f"{ROLES}/{created['id']}").status_code == 409


def test_custom_role_named_owner_does_not_get_owner_code(client: TestClient, db: Session) -> None:
    owner = sign_in(client, db, email="owner-custom@example.com")
    assert owner.active_organization_id is not None
    organization_id = owner.active_organization_id
    created = client.post(
        ROLES,
        json={"name": "owner", "description": "Просто имя", "permissions": {"overview": "view"}},
    )
    assert created.status_code == 201, created.text
    role = created.json()

    colleague = add_colleague(
        db, organization_id, email="employee-of-owner-role@example.com", role="manager"
    )
    membership = db.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == colleague.id)
    )
    assert membership is not None
    assigned = client.patch(
        f"/api/organization/members/{membership.id}", json={"role_id": role["id"]}
    )
    assert assigned.status_code == 200, assigned.text
    body = assigned.json()
    assert body["role_id"] == role["id"]
    assert body["role_name"] == "owner"
    assert body["role"] == "custom"

    assert login(client, colleague.email).status_code == 200
    me = client.get("/api/me").json()
    assert me["role"] == "custom"
    assert me["role_name"] == "owner"
    assert me["permissions"]["overview"] == "view"
    assert me["permissions"]["dormitories"] == "none"
    assert client.get("/api/organization/roles").status_code == 403


def test_invitation_and_member_role_require_members_edit(client: TestClient, db: Session) -> None:
    owner = sign_in(client, db, email="owner-invite@example.com")
    assert owner.active_organization_id is not None
    manager_role_id = role_by_code(db, owner.active_organization_id, "manager").id
    colleague = add_colleague(
        db, owner.active_organization_id, email="manager-inv@example.com", role="manager"
    )
    manager_membership = db.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == colleague.id)
    )
    assert manager_membership is not None
    assert login(client, "manager-inv@example.com").status_code == 200
    # У менеджера по умолчанию members только view.
    assert client.get("/api/organization/members").status_code == 200
    options = client.get(ROLE_OPTIONS)
    assert options.status_code == 403
    assert options.json() == {"detail": "Нет права на изменение раздела «Сотрудники»"}
    invite = client.post(
        "/api/organization/invitations",
        json={"email": "novyi@example.com", "full_name": "Новый", "role_id": manager_role_id},
    )
    assert invite.status_code == 403
    assert invite.json() == {"detail": "Нет права на изменение раздела «Сотрудники»"}

    assert login(client, owner.email).status_code == 200
    started = client.post(
        "/api/organization/invitations",
        json={"email": "novyi@example.com", "full_name": "Новый", "role_id": manager_role_id},
    )
    assert started.status_code == 201, started.text
    assert started.json()["role_name"] == "Менеджер"
    assert started.json()["role"] == "manager"
    assert started.json()["role_id"] == manager_role_id

    owner_role_id = next(
        item["id"] for item in client.get(ROLES).json()["roles"] if item["is_owner"]
    )
    assert client.post(
        "/api/organization/invitations",
        json={"email": "owner2@example.com", "full_name": "Нельзя", "role_id": owner_role_id},
    ).json() == {"detail": "Роль не найдена"}
    assert (
        client.post(
            "/api/organization/invitations",
            json={"email": "old@example.com", "full_name": "Старый", "role": "manager"},
        ).status_code
        == 422
    )


def test_user_without_organization_gets_not_found(client: TestClient, db: Session) -> None:
    sign_in(client, db, organization=False)
    response = client.get(ROLES)
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Организация не найдена"}


def test_activation_seeds_owner_admin_and_manager_without_commandant(
    client: TestClient, db: Session
) -> None:
    _user_id, organization = activate_owner(client, db, "new-owner@example.com")
    rows = list(
        db.scalars(
            select(OrganizationRole).where(OrganizationRole.organization_id == organization.id)
        )
    )
    assert {row.code for row in rows} == {"owner", "admin", "manager"}
    manager = next(row for row in rows if row.code == "manager")
    admin = next(row for row in rows if row.code == "admin")
    assert manager.only_own_dormitories is False
    assert admin.only_own_dormitories is False
    permissions = client.get("/api/me").json()["permissions"]
    assert all(level == "edit" for level in permissions.values())
    roles = client.get(ROLES).json()["roles"]
    manager_json = next(item for item in roles if item["name"] == "Менеджер")
    assert manager_json["permissions"]["documents"] == "view"
    assert manager_json["permissions"]["organization"] == "view"
    assert manager_json["permissions"]["members"] == "view"
    assert manager_json["permissions"]["overview"] == "edit"
    assert manager_json["permissions"]["shop"] == "edit"
    assert manager_json["permissions"]["table_settings"] == "edit"
    assert manager_json["permissions"]["import"] == "edit"


def test_invited_employee_activation_keeps_seeded_roles(client: TestClient, db: Session) -> None:
    _owner_id, organization = activate_owner(client, db, "seed-owner@example.com")
    invited = create_user(db, email="invited@example.com", is_active=False)
    manager_role = role_by_code(db, organization.id, "manager")
    db.add(
        OrganizationMember(
            organization_id=organization.id,
            user_id=invited.id,
            role="manager",
            role_id=manager_role.id,
        )
    )
    invited.active_organization_id = organization.id
    token = issue_activation_token(db, invited.id)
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
    count = len(
        list(
            db.scalars(
                select(OrganizationRole).where(OrganizationRole.organization_id == organization.id)
            )
        )
    )
    assert count == 3
    assert db.get(Organization, organization.id) is not None


def test_import_and_export_levels_deny_exchange_endpoints(client: TestClient, db: Session) -> None:
    dorm, organization_id = setup_role(client, db, "admin")
    set_role_permissions(db, organization_id, "admin", import_enabled=False, export_enabled=False)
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


def test_owner_keeps_full_permissions_and_import_export_rights(
    client: TestClient, db: Session
) -> None:
    dorm, _organization_id = setup_role(client, db, "owner")
    assert client.get("/api/me").json()["permissions"] == dict.fromkeys(PERMISSION_KEYS, "edit")
    exchange = f"/api/dormitories/{dorm}/data-transfer/residents"
    assert client.get(exchange + "/export").status_code == 200


def test_two_organizations_do_not_share_roles(client: TestClient, db: Session) -> None:
    owner_a = sign_in(client, db, email="owner-a@example.com")
    organization_a = owner_a.active_organization_id
    assert organization_a is not None
    created = client.post(ROLES, json={"name": "Своя", "permissions": {"overview": "view"}}).json()
    manager_a_role = role_by_code(db, organization_a, "manager")
    manager_a_role_id = manager_a_role.id
    assert (
        client.patch(
            f"{ROLES}/{manager_a_role_id}",
            json={"permissions": {"overview": "none"}},
        ).status_code
        == 200
    )

    owner_b = sign_in(client, db, email="owner-b@example.com")
    organization_b = owner_b.active_organization_id
    assert organization_b is not None and organization_b != organization_a
    roles_b = client.get(ROLES).json()["roles"]
    names_b = {item["name"] for item in roles_b}
    assert "Своя" not in names_b
    manager_b = role_by_code(db, organization_b, "manager")
    manager_b_json = next(item for item in roles_b if item["id"] == manager_b.id)
    assert manager_b_json["permissions"]["overview"] == "edit"
    assert manager_b.id != manager_a_role_id
    # Роль чужой организации нельзя ни изменить, ни удалить.
    assert client.patch(f"{ROLES}/{created['id']}", json={"name": "X"}).status_code == 404
    assert client.delete(f"{ROLES}/{created['id']}").status_code == 404


def test_removed_platform_routes_no_longer_answer_200(client: TestClient) -> None:
    for response in (
        client.get("/api/platform/access-rights"),
        client.patch(
            "/api/platform/access-rights/manager",
            json={"import_enabled": False},
        ),
        client.get("/api/organization/access-rights"),
    ):
        assert response.status_code != 200
        assert response.status_code == 404
