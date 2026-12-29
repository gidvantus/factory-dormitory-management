from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import organization
from app.config import get_settings
from app.models.audit import AuditEvent
from app.models.organization import OrganizationMember
from app.models.role_permission import RolePermission
from app.security import create_impersonation_token
from tests.conftest import add_colleague, create_user, login, organizations_for, sign_in

HEARTBEAT = "/api/organization/presence"
PRESENCE = "/api/organization/members/presence"


def test_presence_requires_active_membership(client: TestClient, db_session: Session) -> None:
    assert client.post(HEARTBEAT).status_code == 401
    assert client.get(PRESENCE).status_code == 401

    sign_in(client, db_session, organization=False)
    assert client.post(HEARTBEAT).status_code == 404
    assert client.get(PRESENCE).status_code == 404

    sign_in(client, db_session, email="pending@example.com", is_active=False)
    assert client.post(HEARTBEAT).status_code == 403
    assert client.get(PRESENCE).status_code == 403


def test_presence_is_private_to_the_organization_and_updates_only_the_caller(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, email="owner@example.com")
    org, owner_member = organizations_for(db_session, owner)
    colleague = add_colleague(db_session, org.id, role="manager")
    pending = add_colleague(db_session, org.id, email="pending@example.com")
    pending.is_active = False
    other = create_user(db_session, email="other@example.com")
    _, other_member = organizations_for(db_session, other)
    pending_member = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == pending.id)
    )
    assert pending_member is not None
    pending_member.last_seen_at = datetime.now(UTC)
    db_session.commit()

    assert login(client, other.email).status_code == 200
    assert client.post(HEARTBEAT).status_code == 204
    assert client.get(PRESENCE).json() == {"online_member_ids": [other_member.id]}

    assert login(client, colleague.email).status_code == 200
    assert client.get(PRESENCE).json() == {"online_member_ids": []}
    heartbeat = client.post(HEARTBEAT, json={"member_id": owner_member.id})
    assert heartbeat.status_code == 204, heartbeat.text
    members = client.get("/api/organization/members").json()
    colleague_id = next(item["id"] for item in members if item["email"] == colleague.email)
    response = client.get(PRESENCE)
    assert response.json() == {"online_member_ids": [colleague_id]}
    assert response.headers["Cache-Control"] == "no-store"
    assert db_session.scalar(select(AuditEvent.id).where(AuditEvent.path == HEARTBEAT)) is None


def test_recent_heartbeats_do_not_write_and_online_status_expires(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = create_user(db_session)
    _, member = organizations_for(db_session, user)
    assert login(client, user.email).status_code == 200
    now = datetime(2026, 12, 8, 10, tzinfo=UTC)
    monkeypatch.setattr(organization, "datetime", SimpleNamespace(now=lambda _tz: now))

    assert client.get(PRESENCE).json() == {"online_member_ids": []}
    assert client.post(HEARTBEAT).status_code == 204
    db_session.refresh(member)
    first = member.last_seen_at
    assert first is not None
    assert client.get(PRESENCE).json() == {"online_member_ids": [member.id]}

    now += timedelta(seconds=39)
    assert client.post(HEARTBEAT).status_code == 204
    db_session.refresh(member)
    assert member.last_seen_at == first
    now += timedelta(seconds=1)
    assert client.post(HEARTBEAT).status_code == 204
    db_session.refresh(member)
    assert member.last_seen_at == first + timedelta(seconds=40)

    now += timedelta(seconds=119)
    assert client.get(PRESENCE).json() == {"online_member_ids": [member.id]}
    now += timedelta(seconds=1)
    assert client.get(PRESENCE).json() == {"online_member_ids": []}


def test_heartbeat_works_even_when_the_organization_and_members_sections_are_closed(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    _, member = organizations_for(db_session, user, role="manager")
    db_session.add(
        RolePermission(
            organization_id=member.organization_id,
            role="manager",
            organization_enabled=False,
            members_enabled=False,
        )
    )
    db_session.commit()
    assert login(client, user.email).status_code == 200

    assert client.get("/api/organization").status_code == 403
    assert client.get(PRESENCE).status_code == 403
    assert client.post(HEARTBEAT).status_code == 204
    db_session.refresh(member)
    assert member.last_seen_at is not None


@pytest.mark.parametrize("audit_enabled", [True, False])
def test_support_session_does_not_mark_the_member_online(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    audit_enabled: bool,
) -> None:
    user = create_user(db_session)
    _, member = organizations_for(db_session, user)
    monkeypatch.setattr(get_settings(), "audit_enabled", audit_enabled)
    response = client.post(
        "/api/auth/impersonate", json={"token": create_impersonation_token(user.id)}
    )
    assert response.status_code == 200, response.text

    assert client.post(HEARTBEAT).status_code == 204
    assert client.get(PRESENCE).json() == {"online_member_ids": []}
    db_session.refresh(member)
    assert member.last_seen_at is None
