"""Отдельные права разделов нельзя обойти прямым запросом к API."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import set_role_permissions
from tests.test_role_permissions import setup_role


def section_permission_keys(section: str) -> tuple[str, ...]:
    if section == "crm":
        return ("crm_individual", "crm_legal_entity")
    return (section,)


@pytest.mark.parametrize("role", ["manager", "admin", "commandant"])
@pytest.mark.parametrize(
    "section,path",
    [
        ("overview", "/api/dashboard/layout"),
        ("personnel", "/api/personnel/arrivals"),
        ("crm", "/api/crm/cards"),
        ("statistics", "/api/statistics/reports"),
        ("documents", "/api/billing/invoices"),
        ("shop", "/api/solutions"),
        ("organization", "/api/organization"),
        ("members", "/api/organization/members"),
        ("dormitories", "/api/dormitories"),
    ],
)
def test_closed_section_is_denied_and_can_be_enabled(
    client: TestClient,
    db_session: Session,
    role: str,
    section: str,
    path: str,
) -> None:
    keys = section_permission_keys(section)
    legacy_keys = tuple(key + "_enabled" for key in keys)
    dorm, organization_id = setup_role(client, db_session, role)
    set_role_permissions(db_session, organization_id, role, **dict.fromkeys(legacy_keys, False))
    assert client.get(path).status_code == 403
    permissions = client.get("/api/me").json()["permissions"]
    assert all(permissions[key] == "none" for key in keys)
    # Выключение одного раздела не выключает другой.
    alternate = "/api/dashboard/layout" if section == "dormitories" else "/api/dormitories"
    assert client.get(alternate).status_code == 200
    if section == "dormitories":
        assert client.get(f"/api/dormitories/{dorm}/settings").status_code == 403
        assert (
            client.post(
                "/api/dormitories", json={"name": "Новый", "client_name": "Клиент"}
            ).status_code
            == 403
        )
    if section == "shop":
        assert client.get("/api/solutions/entitlements").status_code == 200
    set_role_permissions(db_session, organization_id, role, **dict.fromkeys(legacy_keys, True))
    assert client.get(path).status_code == 200
    if section == "crm":
        # Одного права вида достаточно, чтобы раздел открылся.
        set_role_permissions(db_session, organization_id, role, crm_individual_enabled=False)
        assert client.get(path).status_code == 200


def test_owner_and_session_keep_access_when_all_sections_disabled(
    client: TestClient, db_session: Session
) -> None:
    _, organization_id = setup_role(client, db_session, "owner")
    for role in ("manager", "admin", "commandant"):
        set_role_permissions(
            db_session,
            organization_id,
            role,
            **{
                section + "_enabled": False
                for section in (
                    "overview",
                    "dormitories",
                    "personnel",
                    "statistics",
                    "documents",
                    "shop",
                    "organization",
                    "members",
                    "profile",
                )
            },
            crm_individual_enabled=False,
            crm_legal_entity_enabled=False,
        )
    assert all(level == "edit" for level in client.get("/api/me").json()["permissions"].values())
    assert client.get("/api/dormitories").status_code == 200
    assert client.get("/api/organization").status_code == 200
    assert client.get("/api/crm/cards").status_code == 200


def test_closed_personnel_does_not_block_adding_a_dormitory_resident(
    client: TestClient, db_session: Session
) -> None:
    from tests.test_personnel import create

    dorm, organization_id = setup_role(client, db_session, "commandant")
    set_role_permissions(db_session, organization_id, "commandant", personnel_edit_enabled=True)
    employee_id = create(client, dorm)["employee_id"]
    set_role_permissions(db_session, organization_id, "commandant", personnel_enabled=False)
    assert client.get("/api/personnel").status_code == 403
    assert client.get("/api/personnel/lookup?query=Иванов").status_code == 200
    row = create(client, dorm, employee=employee_id)
    assert row["row_id"] > 0
    assert client.get(f"/api/personnel/employees/{row['employee_id']}").status_code == 403
    assert client.get(f"/api/dormitories/{dorm}/residents?month=2026-11-01").status_code == 200
