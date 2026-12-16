"""Права изменения разделов: чтение открыто, запись закрыта (#360)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.reports import REPORT_STRUCTURE_FORBIDDEN_DETAIL
from app.models.dormitory import Dormitory
from app.models.organization import OrganizationMember
from app.models.personnel import Employee
from app.models.role_permission import RolePermission
from app.role_permissions import EXPORT_FORBIDDEN_DETAIL
from app.section_permissions import (
    CARD_EDIT_DETAIL,
    OVERVIEW_EDIT_DETAIL,
    PERSONNEL_EDIT_DETAIL,
    STATISTICS_EDIT_DETAIL,
)
from tests.conftest import sign_in

DEFAULTS = {
    "manager": {
        "export_enabled": False,
        "documents_enabled": False,
        "shop_enabled": False,
        "organization_enabled": False,
        "members_enabled": False,
        "hostel_manage_enabled": False,
        "table_settings_enabled": False,
        "overview_edit_enabled": False,
        "personnel_edit_enabled": False,
        "statistics_edit_enabled": False,
        "report_structure_enabled": False,
    },
    "commandant": {
        "export_enabled": False,
        "documents_enabled": False,
        "shop_enabled": False,
        "organization_enabled": False,
        "members_enabled": False,
        "dormitory_manage_enabled": False,
        "hostel_manage_enabled": False,
        "table_settings_enabled": False,
        "overview_edit_enabled": False,
        "personnel_edit_enabled": False,
        "statistics_edit_enabled": False,
        "report_structure_enabled": False,
    },
}


@pytest.fixture
def role_setup(client: TestClient, db_session: Session) -> Iterator:
    def setup(role: str, **overrides: bool) -> tuple[int, int]:
        user = sign_in(client, db_session)
        dorm = client.post("/api/dormitories", json={"name": "Дом", "client_name": "Завод"}).json()[
            "id"
        ]
        member = db_session.scalar(
            select(OrganizationMember).where(OrganizationMember.user_id == user.id)
        )
        assert member is not None
        member.role = role
        if role == "commandant":
            dormitory = db_session.get(Dormitory, dorm)
            assert dormitory is not None
            dormitory.curator_id = user.id
        if role != "owner":
            values = {**DEFAULTS.get(role, {}), **overrides}
            existing = db_session.get(RolePermission, role)
            if existing is None:
                db_session.add(RolePermission(role=role, **values))
            else:
                for field, value in values.items():
                    setattr(existing, field, value)
        db_session.commit()
        assert user.active_organization_id is not None
        return dorm, user.active_organization_id

    yield setup


def employee_for(db: Session, organization_id: int, number: str = "T-1") -> Employee:
    employee = Employee(
        organization_id=organization_id,
        full_name="Первый",
        personnel_number=number,
        identity_status="confirmed",
    )
    db.add(employee)
    db.commit()
    return employee


@pytest.mark.parametrize("role", ["manager", "commandant"])
def test_sections_open_for_read_and_closed_for_write(
    client: TestClient, db_session: Session, role_setup, role: str
) -> None:
    role_setup(role)
    assert (
        client.get("/api/dashboard", params={"from": "2026-12-01", "to": "2026-12-31"}).status_code
        == 200
    )
    assert client.get("/api/personnel").status_code == 200
    assert client.get("/api/statistics/reports").status_code == 200

    assert client.put(
        "/api/dashboard/layout", json={"revision": 0, "order": [], "hidden": []}
    ).json() == {"detail": OVERVIEW_EDIT_DETAIL}
    assert client.post("/api/statistics/reports", json={"name": "Отчёт"}).json() == {
        "detail": STATISTICS_EDIT_DETAIL
    }
    assert client.post("/api/personnel/employees", json={"personnel_number": "M-1"}).json() == {
        "detail": PERSONNEL_EDIT_DETAIL
    }


def test_admin_can_write_sections(client: TestClient, db_session: Session, role_setup) -> None:
    role_setup("admin")
    layout = client.get("/api/dashboard/layout").json()
    response = client.put(
        "/api/dashboard/layout",
        json={"revision": layout["revision"], "order": layout["order"], "hidden": []},
    )
    assert response.status_code == 200, response.text
    assert client.post("/api/statistics/reports", json={"name": "Отчёт"}).status_code == 201
    assert (
        client.post("/api/personnel/employees", json={"personnel_number": "A-1"}).status_code == 201
    )


def test_personnel_whitelist_and_export_detail(
    client: TestClient, db_session: Session, role_setup
) -> None:
    _, organization_id = role_setup("manager")
    employee = employee_for(db_session, organization_id)

    # Рабочие таблицы общежития и импорт не закрыты правом раздела.
    assert client.post("/api/personnel/records", json={}).status_code == 422
    assert client.post("/api/personnel/rows", json={}).status_code != 403
    assert client.post("/api/personnel/link", json={}).status_code != 403
    assert client.post("/api/personnel/import/jobs").status_code == 422
    assert client.post("/api/personnel/check", json={}).status_code != 403
    assert (
        client.post(
            "/api/personnel/employee-profile/by-name", json={"full_name": "Первый"}
        ).status_code
        != 403
    )

    exported = client.post("/api/personnel/export", json={"employee_ids": []})
    assert exported.status_code == 403
    assert exported.json() == {"detail": EXPORT_FORBIDDEN_DETAIL}

    # Карточка правится отдельным правом даже при закрытом «Персонале».
    saved = client.patch(
        f"/api/personnel/employees/{employee.id}", json={"phone": "+7 900 111-22-33"}
    )
    assert saved.status_code == 200, saved.text
    assert (
        client.patch(
            f"/api/personnel/employees/{employee.id}",
            json={"personnel_number": "T-2"},
        ).status_code
        == 200
    )
    # Заметки — право «Персонал», оно выключено.
    notes = client.post(f"/api/personnel/employees/{employee.id}/notes", json={"text": "x"})
    assert notes.status_code == 403
    assert notes.json() == {"detail": PERSONNEL_EDIT_DETAIL}


def test_card_edit_can_be_revoked(client: TestClient, db_session: Session, role_setup) -> None:
    _, organization_id = role_setup("manager", personnel_card_edit_enabled=False)
    employee = employee_for(db_session, organization_id)
    response = client.patch(
        f"/api/personnel/employees/{employee.id}", json={"phone": "+7 900 111-22-33"}
    )
    assert response.status_code == 403
    assert response.json() == {"detail": CARD_EDIT_DETAIL}


@pytest.mark.parametrize("role", ["manager", "commandant"])
def test_report_rows_closed_but_cells_editable(
    client: TestClient, db_session: Session, role: str
) -> None:
    # Строку заводит владелец: у должности право структуры уже выключено.
    user = sign_in(client, db_session)
    dorm = client.post("/api/dormitories", json={"name": "Дом", "client_name": "Завод"}).json()[
        "id"
    ]
    row = client.post(f"/api/dormitories/{dorm}/report/rows", json={"name": "Своя строка"}).json()
    member = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == user.id)
    )
    assert member is not None
    member.role = role
    if role == "commandant":
        dormitory = db_session.get(Dormitory, dorm)
        assert dormitory is not None
        dormitory.curator_id = user.id
    values = DEFAULTS[role]
    existing = db_session.get(RolePermission, role)
    if existing is None:
        db_session.add(RolePermission(role=role, **values))
    else:
        for field, value in values.items():
            setattr(existing, field, value)
    db_session.commit()

    row_id = row["id"]
    path = f"/api/dormitories/{dorm}/report/rows"

    assert client.post(path, json={"name": "Ещё"}).json() == {
        "detail": REPORT_STRUCTURE_FORBIDDEN_DETAIL
    }
    assert client.patch(f"{path}/{row_id}", json={"name": "Другая"}).json() == {
        "detail": REPORT_STRUCTURE_FORBIDDEN_DETAIL
    }
    assert client.patch(f"{path}/{row_id}/move", json={"direction": "up"}).json() == {
        "detail": REPORT_STRUCTURE_FORBIDDEN_DETAIL
    }
    assert client.delete(f"{path}/{row_id}").json() == {"detail": REPORT_STRUCTURE_FORBIDDEN_DETAIL}

    cells = client.put(
        f"/api/dormitories/{dorm}/report/cells",
        json={"cells": [{"row_id": row_id, "report_date": "2026-12-01", "value": "5"}]},
    )
    assert cells.status_code == 204, cells.text
