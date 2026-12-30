"""Деактивация и активация сотрудника организации (#455).

Владелец или администратор закрывает сотруднику доступ к кабинету
(`organization_members.deactivated_at`), не удаляя членство, роль и данные.
Отключённый не входит по паролю, не работает в кабинете, не занимает место и не
считается активным сотрудником ни в одном списке.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, notifications_push, push_events
from app.config import get_settings
from app.file_access import can_read
from app.journal_titles import FIELD_TITLES
from app.membership_access import MEMBER_ACCESS_DISABLED_DETAIL
from app.models.activation import ActivationToken
from app.models.audit import AuditEvent
from app.models.organization import Organization, OrganizationMember
from app.models.push import PushEventSetting
from app.models.telegram import NotificationDelivery
from app.models.user import User
from app.security import create_access_token, issue_activation_token
from tests.conftest import (
    add_colleague,
    add_tariff,
    create_user,
    give_solution,
    give_tariff,
    login,
    organizations_for,
    set_role_permissions,
)
from tests.test_file_access import KEY, store_import, user_with_dormitory
from tests.test_inactive_guard import concrete, working_operations

OWNER_EMAIL = "owner@example.com"
ADMIN_EMAIL = "admin@example.com"
MANAGER_EMAIL = "manager@example.com"
COMMANDANT_EMAIL = "commandant@example.com"
TARGET_EMAIL = "target@example.com"

FORBIDDEN = "Недостаточно прав"
OWNER_FORBIDDEN = "Владельца деактивировать нельзя"
SELF_FORBIDDEN = "Себя деактивировать нельзя"
MEMBER_NOT_FOUND = "Участник не найден"
ALREADY_DEACTIVATED = "Сотрудник уже деактивирован"
NOT_DEACTIVATED = "Сотрудник не деактивирован"
MEMBER_DEACTIVATED = "Сотрудник деактивирован"

MORNING = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)  # 09:00 по Москве


def owner_with_org(
    client: TestClient, db_session: Session
) -> tuple[User, Organization, OrganizationMember]:
    owner = create_user(db_session, email=OWNER_EMAIL)
    organization, owner_member = organizations_for(db_session, owner)
    assert login(client, owner.email).status_code == 200
    return owner, organization, owner_member


def member_of(db_session: Session, user: User) -> OrganizationMember:
    row = db_session.scalar(select(OrganizationMember).where(OrganizationMember.user_id == user.id))
    assert row is not None
    return row


def deactivate(client: TestClient, member_id: int):
    return client.post(f"/api/organization/members/{member_id}/deactivate")


def activate(client: TestClient, member_id: int):
    return client.post(f"/api/organization/members/{member_id}/activate")


def set_session(client: TestClient, user: User) -> None:
    client.cookies.set(get_settings().session_cookie_name, create_access_token(str(user.id)))


def add_invited(
    db_session: Session, organization_id: int, email: str = TARGET_EMAIL, role: str = "manager"
) -> User:
    """Приглашённый, ещё не активировавший кабинет сотрудник организации."""
    user = create_user(db_session, email=email, is_active=False)
    db_session.add(OrganizationMember(organization_id=organization_id, user_id=user.id, role=role))
    user.active_organization_id = organization_id
    db_session.commit()
    db_session.refresh(user)
    return user


# --- Деактивация и активация: доступ и ответы --------------------------------


def test_owner_deactivates_and_activates_employee(client: TestClient, db_session: Session) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)

    listed = client.get("/api/organization/members")
    assert listed.status_code == 200
    target_row = next(item for item in listed.json() if item["email"] == TARGET_EMAIL)
    assert target_row["is_deactivated"] is False
    assert target_row["deactivated_at"] is None

    deactivated = deactivate(client, target_member.id)

    assert deactivated.status_code == 200, deactivated.text
    body = deactivated.json()
    assert body["id"] == target_member.id
    assert body["email"] == TARGET_EMAIL
    assert body["role"] == "manager"
    assert body["is_active"] is True
    assert body["is_deactivated"] is True
    assert body["deactivated_at"] is not None
    db_session.refresh(target_member)
    assert target_member.deactivated_at is not None

    # Строка остаётся в списке, роль и данные не меняются.
    listed = client.get("/api/organization/members")
    target_row = next(item for item in listed.json() if item["email"] == TARGET_EMAIL)
    assert target_row["is_deactivated"] is True
    assert target_row["deactivated_at"] is not None
    assert target_row["role"] == "manager"

    again = deactivate(client, target_member.id)
    assert again.status_code == 409
    assert again.json()["detail"] == ALREADY_DEACTIVATED

    activated = activate(client, target_member.id)

    assert activated.status_code == 200, activated.text
    activated_body = activated.json()
    assert activated_body["is_deactivated"] is False
    assert activated_body["deactivated_at"] is None
    db_session.refresh(target_member)
    assert target_member.deactivated_at is None

    not_deactivated = activate(client, target_member.id)
    assert not_deactivated.status_code == 409
    assert not_deactivated.json()["detail"] == NOT_DEACTIVATED


def test_admin_deactivates_and_activates_employee(client: TestClient, db_session: Session) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    add_colleague(db_session, organization.id, ADMIN_EMAIL, role="admin")
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="commandant")
    target_member = member_of(db_session, target)
    assert login(client, ADMIN_EMAIL).status_code == 200

    assert deactivate(client, target_member.id).status_code == 200
    assert activate(client, target_member.id).status_code == 200


@pytest.mark.parametrize("role", ["manager", "commandant"])
def test_manager_and_commandant_cannot_change_access(
    client: TestClient, db_session: Session, role: str
) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)
    employee = add_colleague(db_session, organization.id, MANAGER_EMAIL, role=role)
    set_role_permissions(db_session, organization.id, role, members_enabled=False)
    assert login(client, employee.email).status_code == 200

    refused = deactivate(client, target_member.id)
    refused_activate = activate(client, target_member.id)

    assert refused.status_code == 403
    assert refused_activate.status_code == 403
    assert refused.json()["detail"] == (
        "Доступ к разделу «Сотрудники» отключён для вашей должности"
    )
    assert refused_activate.json()["detail"] == refused.json()["detail"]


def test_owner_and_self_cannot_be_deactivated(client: TestClient, db_session: Session) -> None:
    _owner, organization, owner_member = owner_with_org(client, db_session)
    admin = add_colleague(db_session, organization.id, ADMIN_EMAIL, role="admin")
    admin_member = member_of(db_session, admin)

    owner_refused = deactivate(client, owner_member.id)
    assert owner_refused.status_code == 403
    assert owner_refused.json()["detail"] == OWNER_FORBIDDEN

    assert login(client, admin.email).status_code == 200
    admin_on_owner = deactivate(client, owner_member.id)
    assert admin_on_owner.status_code == 403
    assert admin_on_owner.json()["detail"] == OWNER_FORBIDDEN

    self_refused = deactivate(client, admin_member.id)
    assert self_refused.status_code == 403
    assert self_refused.json()["detail"] == SELF_FORBIDDEN


def test_unknown_and_foreign_member_are_not_found(client: TestClient, db_session: Session) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)

    assert deactivate(client, 999999).status_code == 404
    assert activate(client, 999999).status_code == 404

    stranger = create_user(db_session, email="stranger@example.com")
    organizations_for(db_session, stranger)
    assert login(client, stranger.email).status_code == 200

    foreign = deactivate(client, target_member.id)
    foreign_activate = activate(client, target_member.id)
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == MEMBER_NOT_FOUND
    assert foreign_activate.status_code == 404
    assert foreign_activate.json()["detail"] == MEMBER_NOT_FOUND
    assert "deactivated_at" not in foreign.text


# --- Деактивированный: вход, сессия, рабочие ручки ----------------------------


def test_deactivated_login_is_403_without_cookie(client: TestClient, db_session: Session) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)
    assert deactivate(client, target_member.id).status_code == 200

    client.cookies.clear()
    response = login(client, target.email)

    assert response.status_code == 403
    assert response.json()["detail"] == MEMBER_ACCESS_DISABLED_DETAIL
    assert response.cookies.get(get_settings().session_cookie_name) is None
    assert client.cookies.get(get_settings().session_cookie_name) is None


def test_deactivated_existing_session_reads_me_but_working_handles_refuse(
    client: TestClient, db_session: Session
) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)
    assert deactivate(client, target_member.id).status_code == 200

    # Сессия, открытая до деактивации: cookie та же, сервер смотрит членство.
    set_session(client, target)

    me = client.get("/api/me")
    assert me.status_code == 200
    body = me.json()
    assert body["email"] == TARGET_EMAIL
    assert body["is_active"] is True
    assert body["is_deactivated"] is True
    assert body["role"] is None
    assert body["permissions"]
    assert all(value == "none" for value in body["permissions"].values())

    patch = client.patch("/api/me", json={"full_name": "Новое Имя"})
    assert patch.status_code == 403
    assert patch.json()["detail"] == MEMBER_ACCESS_DISABLED_DETAIL

    dormitories = client.get("/api/dormitories")
    assert dormitories.status_code == 403
    assert dormitories.json()["detail"] == MEMBER_ACCESS_DISABLED_DETAIL

    heartbeat = client.post("/api/organization/presence")
    assert heartbeat.status_code == 403
    assert heartbeat.json()["detail"] == MEMBER_ACCESS_DISABLED_DETAIL

    # После активации прежний пароль снова пускает, и рабочая ручка отвечает 200.
    client.cookies.clear()
    assert login(client, OWNER_EMAIL).status_code == 200
    assert activate(client, target_member.id).status_code == 200
    assert login(client, target.email).status_code == 200
    assert client.get("/api/dormitories").status_code == 200
    me_again = client.get("/api/me").json()
    assert me_again["is_deactivated"] is False
    assert me_again["role"] == "manager"


def test_deactivated_on_closed_trial_gets_access_disabled_before_tariff(
    client: TestClient, db_session: Session
) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)
    # Кабинет закрыт истёкшим пробным периодом: проверка тарифа срабатывает
    # раньше гейта членства, но текст отказа обязан остаться про доступ.
    target.trial_ends_at = None
    db_session.commit()
    assert deactivate(client, target_member.id).status_code == 200
    set_session(client, target)

    refused = client.get("/api/dormitories")

    assert refused.status_code == 403
    assert refused.json()["detail"] == MEMBER_ACCESS_DISABLED_DETAIL


# --- Приглашение деактивированного ------------------------------------------


def test_deactivated_invitation_token_and_resend(client: TestClient, db_session: Session) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    invited = add_invited(db_session, organization.id)
    invited_member = member_of(db_session, invited)
    token = issue_activation_token(db_session, invited.id, kind="invitation")
    db_session.commit()

    assert deactivate(client, invited_member.id).status_code == 200

    # Живые токены погашены деактивацией: ссылка отвечает прежним 410.
    rows = list(
        db_session.scalars(select(ActivationToken).where(ActivationToken.user_id == invited.id))
    )
    assert rows and all(row.used_at is not None for row in rows)
    used = client.post(
        "/api/auth/activate",
        json={
            "token": token,
            "password": "new-password-123",
            "consent": True,
            "terms_accepted": True,
        },
    )
    assert used.status_code == 410
    assert used.json()["detail"] == "Ссылка активации уже использована"

    # Свежий (живой) токен всё равно упирается в отключённый доступ и ничего не меняет.
    live_token = issue_activation_token(db_session, invited.id, kind="invitation")
    db_session.commit()
    blocked = client.post(
        "/api/auth/activate",
        json={
            "token": live_token,
            "password": "new-password-123",
            "consent": True,
            "terms_accepted": True,
        },
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == MEMBER_ACCESS_DISABLED_DETAIL
    db_session.refresh(invited)
    assert invited.is_active is False

    resend = client.post(f"/api/organization/members/{invited_member.id}/invitation/resend")
    assert resend.status_code == 409
    assert resend.json()["detail"] == MEMBER_DEACTIVATED

    # После активации приглашённый снова может получить письмо.
    assert activate(client, invited_member.id).status_code == 200
    old_tokens = db_session.scalars(
        select(ActivationToken).where(ActivationToken.user_id == invited.id)
    )
    for row in old_tokens:
        row.created_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.commit()
    resent = client.post(f"/api/organization/members/{invited_member.id}/invitation/resend")
    assert resent.status_code == 200, resent.text
    assert resent.json()["is_deactivated"] is False


def test_activation_resend_skips_deactivated_user(client: TestClient, db_session: Session) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    invited = add_invited(db_session, organization.id)
    invited_member = member_of(db_session, invited)
    assert deactivate(client, invited_member.id).status_code == 200

    response = client.post("/api/auth/activate/resend", json={"email": invited.email})

    assert response.status_code == 200
    assert (
        client.post("/api/auth/activate/resend", json={"email": invited.email}).status_code == 200
    )
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(ActivationToken).where(
                ActivationToken.user_id == invited.id, ActivationToken.used_at.is_(None)
            )
        )
        is None
    )


# --- Место в лимите и активные списки ----------------------------------------


def test_deactivated_employee_frees_a_seat(client: TestClient, db_session: Session) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    give_tariff(db_session, organization, tariff=add_tariff(db_session, max_members=1))
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)
    from app.models.role_permission import OrganizationRole

    manager_role = db_session.scalar(
        select(OrganizationRole).where(
            OrganizationRole.organization_id == organization.id,
            OrganizationRole.code == "manager",
        )
    )
    assert manager_role is not None
    payload = {
        "email": "new@example.com",
        "full_name": "Новый Сотрудник",
        "role_id": manager_role.id,
    }

    full = client.post("/api/organization/invitations", json=payload)
    assert full.status_code == 409
    assert "предел мест" in full.json()["detail"].lower()

    assert deactivate(client, target_member.id).status_code == 200

    freed = client.post("/api/organization/invitations", json=payload)
    assert freed.status_code == 201, freed.text


def test_deactivated_is_excluded_from_presence(client: TestClient, db_session: Session) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)
    target_member.last_seen_at = datetime.now(UTC)
    db_session.commit()

    before = client.get("/api/organization/members/presence")
    assert before.status_code == 200
    assert target_member.id in before.json()["online_member_ids"]

    assert deactivate(client, target_member.id).status_code == 200

    after = client.get("/api/organization/members/presence")
    assert after.status_code == 200
    assert target_member.id not in after.json()["online_member_ids"]

    set_session(client, target)
    refused = client.post("/api/organization/presence")
    assert refused.status_code == 403
    assert refused.json()["detail"] == MEMBER_ACCESS_DISABLED_DETAIL


def test_deactivated_commandant_is_not_curator_or_candidate(
    client: TestClient, db_session: Session
) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    commandant = add_colleague(db_session, organization.id, COMMANDANT_EMAIL, role="commandant")
    commandant_member = member_of(db_session, commandant)
    dormitory = client.post(
        "/api/dormitories", json={"name": "Северное", "client_name": "Стройкомплект"}
    )
    assert dormitory.status_code == 201, dormitory.text
    dormitory_id = dormitory.json()["id"]
    assigned = client.put(
        f"/api/dormitories/{dormitory_id}/curator", json={"curator_id": commandant.id}
    )
    assert assigned.status_code == 200, assigned.text

    candidates = client.get(f"/api/dormitories/{dormitory_id}/curator-candidates").json()
    assert commandant.id in {item["id"] for item in candidates}

    assert deactivate(client, commandant_member.id).status_code == 200

    candidates = client.get(f"/api/dormitories/{dormitory_id}/curator-candidates").json()
    assert commandant.id not in {item["id"] for item in candidates}
    details = client.get(f"/api/dormitories/{dormitory_id}")
    assert details.json()["curator"] is None
    listed = client.get("/api/dormitories").json()
    assert listed[0]["curator"] is None
    rejected = client.put(
        f"/api/dormitories/{dormitory_id}/curator", json={"curator_id": commandant.id}
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"] == "Выберите коменданта этой организации"


def test_deactivated_manager_is_excluded_from_arrival_managers(
    client: TestClient, db_session: Session
) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    manager = add_colleague(db_session, organization.id, MANAGER_EMAIL, role="manager")
    manager_member = member_of(db_session, manager)

    before = client.get("/api/personnel/arrivals")
    assert before.status_code == 200, before.text
    assert manager.id in {item["id"] for item in before.json()["arrival_managers"]}

    assert deactivate(client, manager_member.id).status_code == 200

    after = client.get("/api/personnel/arrivals")
    assert after.status_code == 200, after.text
    assert manager.id not in {item["id"] for item in after.json()["arrival_managers"]}


def _subscribe(db_session: Session, user: User, suffix: str) -> None:
    notifications_push.subscribe_push(
        db_session,
        user,
        endpoint=f"https://push.example.test/send/{suffix}",
        p256dh="p256dh-key",
        auth="auth-key",
    )
    db_session.commit()


def _enable(db_session: Session, user: User, code: str) -> None:
    db_session.add(
        PushEventSetting(user_id=user.id, event_code=code, is_enabled=True, notify_time="09:00")
    )
    db_session.commit()


def test_deactivated_is_excluded_from_push_settings_and_events(
    client: TestClient, db_session: Session
) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    manager = add_colleague(db_session, organization.id, MANAGER_EMAIL, role="manager")
    manager_member = member_of(db_session, manager)
    _subscribe(db_session, manager, "manager")
    _enable(db_session, manager, push_events.ADMIN_MANAGER_REPORTS_READY)
    _enable(db_session, manager, push_events.COMMANDANT_APPOINTED)

    assert deactivate(client, manager_member.id).status_code == 200

    assert manager.id not in {
        user.id for user, _role in push_events.organization_employees(db_session, organization.id)
    }
    assert push_events.active_employee(db_session, organization.id, manager.id) is None
    assert (
        push_events.queue_event_for_organization(
            db_session,
            organization.id,
            push_events.ADMIN_MANAGER_REPORTS_READY,
            "ready:2026-12-21",
            now=MORNING,
        )
        == 0
    )
    assert (
        push_events.queue_event_for_user(
            db_session,
            manager.id,
            push_events.COMMANDANT_APPOINTED,
            "curator:1:1:uuid",
            organization_id=organization.id,
            now=MORNING,
        )
        == 0
    )
    assert (
        db_session.scalar(
            select(NotificationDelivery.id).where(NotificationDelivery.user_id == manager.id)
        )
        is None
    )

    # Списки push-настроек кабинета деактивированного не показывают.
    give_solution(db_session, organization, code="push_notifications")
    assert login(client, OWNER_EMAIL).status_code == 200
    employees = client.get("/api/push/employees")
    assert employees.status_code == 200, employees.text
    assert manager.id not in {item["user_id"] for item in employees.json()}
    settings = client.get("/api/push/settings", params={"employee_id": manager.id})
    assert settings.status_code == 404
    assert settings.json()["detail"] == "Сотрудник не найден"


def test_daily_events_skip_deactivated_membership(db_session: Session) -> None:
    owner = create_user(db_session, email=OWNER_EMAIL)
    organization, owner_member = organizations_for(db_session, owner)
    give_tariff(db_session, organization, ends_at=MORNING + timedelta(days=5))
    _subscribe(db_session, owner, "owner")
    _enable(db_session, owner, push_events.OWNER_SUBSCRIPTION_EXPIRING)
    owner_member.deactivated_at = datetime.now(UTC)
    db_session.commit()

    assert push_events.process_due_events(db_session, now=MORNING) == 0


def test_deactivated_member_cannot_read_organization_file(db_session: Session) -> None:
    user, dormitory = user_with_dormitory(db_session)
    store_import(db_session, dormitory, KEY)
    membership = member_of(db_session, user)
    assert can_read(db_session, KEY, user) is True

    membership.deactivated_at = datetime.now(UTC)
    db_session.commit()

    assert can_read(db_session, KEY, user) is False


# --- Журнал действий ----------------------------------------------------------


def test_deactivate_and_activate_are_titled_in_journal(
    client: TestClient, db_session: Session
) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)

    assert deactivate(client, target_member.id).status_code == 200
    assert activate(client, target_member.id).status_code == 200

    db_session.expire_all()
    rows = list(
        db_session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.path.in_(
                    [
                        "/api/organization/members/{member_id}/deactivate",
                        "/api/organization/members/{member_id}/activate",
                    ]
                )
            )
            .order_by(AuditEvent.id)
        )
    )
    assert [row.action for row in rows] == [
        "post_organization_members_deactivate",
        "post_organization_members_activate",
    ]
    assert [audit.action_title(row.action) for row in rows] == [
        "Деактивировать сотрудника",
        "Активировать сотрудника",
    ]
    assert FIELD_TITLES["deactivated_at"] == "Доступ отключён с"


# --- Все рабочие ручки для деактивированного --------------------------------


def test_deactivated_gets_403_with_access_disabled_on_every_working_operation(
    client: TestClient, db_session: Session
) -> None:
    _owner, organization, _owner_member = owner_with_org(client, db_session)
    target = add_colleague(db_session, organization.id, TARGET_EMAIL, role="manager")
    target_member = member_of(db_session, target)
    assert deactivate(client, target_member.id).status_code == 200
    set_session(client, target)

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["is_deactivated"] is True

    missed: list[str] = []
    for method, path in working_operations(client):
        response = client.request(method, concrete(path))
        if (
            response.status_code != 403
            or response.json().get("detail") != MEMBER_ACCESS_DISABLED_DETAIL
        ):
            missed.append(f"{method} {path}: {response.status_code} {response.text[:120]}")

    assert missed == []
