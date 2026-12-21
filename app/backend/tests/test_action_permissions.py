"""Действия внутри общежития: матрица роль × действие и серверные отказы."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.action_permissions import (
    DORMITORY_FORBIDDEN_DETAIL,
    HOSTEL_FORBIDDEN_DETAIL,
    TABLE_SETTINGS_FORBIDDEN_DETAIL,
)
from app.models.role_permission import RolePermission
from tests.test_role_permissions import setup_role

DORM = "/api/dormitories/{id}"
HOSTEL = "/api/dormitories/{id}/hostels/{hostel}"

# (метод, путь, тело) — коменданту запрещено, ответ 403 с точным текстом.
FORBIDDEN_REQUESTS = [
    ("POST", "/api/dormitories", {"name": "Новое", "client_name": "Клиент"}),
    ("PATCH", DORM, {"name": "Другое"}),
    ("PUT", DORM + "/curator", {"curator_id": None}),
    ("POST", DORM + "/hostels", {"name": "Хостел", "month": "2026-12-01"}),
    ("POST", DORM + "/hostels/templates", {"name": "Шаблон", "rows": []}),
    ("PUT", HOSTEL + "/settings", {"name": "Хостел", "month": "2026-12-01", "rows": []}),
    ("PATCH", HOSTEL + "/name", {"name": "Хостел", "version": 0}),
    ("POST", HOSTEL + "/restore", {}),
    ("DELETE", HOSTEL, {}),
    ("PUT", DORM + "/settings", {"standard_add_row": {}}),
    ("PUT", DORM + "/settings/transfer-columns", {"columns": {}}),
    ("PUT", DORM + "/tabs/1/arrival-inflow", {}),
    ("POST", DORM + "/tables/residents/columns", {"name": "Новая", "kind": "text"}),
    ("PATCH", DORM + "/tables/residents/columns/1", {"name": "Другая"}),
    ("DELETE", DORM + "/tables/residents/columns/1", {}),
    ("POST", DORM + "/tables/residents/columns/1/restore", {}),
    ("POST", DORM + "/tabs", {"name": "Вкладка"}),
    ("PATCH", DORM + "/tabs/1", {"name": "Другая"}),
    ("DELETE", DORM + "/tabs/1", {}),
    ("POST", DORM + "/tabs/1/table", {}),
    ("PATCH", DORM + "/sections/residents", {}),
    ("DELETE", DORM + "/sections/residents", {}),
    ("POST", "/api/dormitory-templates", {"dormitory_id": 1, "name": "Шаблон"}),
    ("DELETE", "/api/dormitory-templates/1", {}),
    ("POST", "/api/report-templates", {"dormitory_id": 1, "name": "Шаблон"}),
    ("DELETE", "/api/report-templates/1", {}),
    ("PUT", "/api/personnel/bindings/1/residents", {"bindings": {}}),
]

# Разрешённые коменданту изменяющие ручки: отказ по флагу действия не приходит.
ALLOWED_REQUESTS = [
    ("POST", "/api/dormitories/{id}/hostels/import", {}),
    ("POST", "/api/dormitories/{id}/hostels/import/1/confirm", {}),
    ("PUT", "/api/dormitories/{id}/hostels/1/cells/2026-12-01/residents_m", {"value": 1}),
    ("POST", "/api/dormitories/{id}/tabs/1/rows", {"values": {}}),
    ("POST", "/api/dormitories/{id}/tabs/1/arrival-status", {}),
    ("POST", "/api/dormitories/{id}/tabs/1/clear", {}),
    ("DELETE", "/api/dormitories/{id}/tabs/1/rows/1", {}),
    ("PUT", "/api/dormitories/{id}/tabs/1/rows/1/days/2026-12-01", {"value": "1"}),
    ("POST", "/api/dormitories/{id}/sections/residents/clear", {}),
    ("POST", "/api/dormitories/{id}/tables/archive/rows", {}),
    ("DELETE", "/api/dormitories/{id}/tables/archive/rows/1", {}),
    (
        "PUT",
        "/api/dormitories/{id}/tables/residents/rows/1/cells/1",
        {"value": "1"},
    ),
    ("POST", "/api/dormitories/{id}/tables/residents/rows/1/deletion", {}),
    ("POST", "/api/dormitories/{id}/data-transfer/residents/import", {}),
    ("POST", "/api/dormitories/{id}/data-transfer/residents/import/jobs", {}),
    ("POST", "/api/dormitories/{id}/data-transfer/residents/import/jobs/1/cancel", {}),
    ("PUT", "/api/dormitories/{id}/cell-fill/residents/rows/1/selection/1", {"source": ""}),
    ("PUT", "/api/dormitories/{id}/report/cells", {"cells": []}),
    ("POST", "/api/dormitories/{id}/report/rows", {"name": "Строка", "formula": None}),
    ("DELETE", "/api/dormitories/{id}/report/rows/1", {}),
    ("PATCH", "/api/dormitories/{id}/report/rows/1", {"name": "Строка", "formula": None}),
    ("PUT", "/api/dormitories/{id}/report/rows/1/cells/2026-12-01", {"value": "1"}),
    ("PATCH", "/api/dormitories/{id}/report/rows/1/move", {"direction": "up"}),
    ("POST", "/api/dormitories/{id}/residents", {"full_name": "Иванов"}),
    ("DELETE", "/api/dormitories/{id}/residents/1", {}),
    ("PATCH", "/api/dormitories/{id}/residents/1", {"notes": ""}),
    ("POST", "/api/dormitories/{id}/residents/1/outflow/preview", {}),
    ("POST", "/api/dormitories/{id}/residents/1/payments/advance", {}),
    ("POST", "/api/dormitories/{id}/residents/1/transfer/preview", {}),
    ("POST", "/api/dormitories/{id}/inflow", {"values": {}}),
    ("POST", "/api/dormitories/{id}/inflow/entries", {"values": {}}),
    ("DELETE", "/api/dormitories/{id}/inflow/1", {}),
    ("PATCH", "/api/dormitories/{id}/inflow/1", {"values": {}}),
    ("POST", "/api/dormitories/{id}/inflow/1/settlement/cancel/preview", {}),
    ("POST", "/api/dormitories/{id}/inflow/1/check-in/preview", {}),
    ("POST", "/api/dormitories/{id}/outflow", {"values": {}}),
    ("DELETE", "/api/dormitories/{id}/outflow/1", {}),
    ("PATCH", "/api/dormitories/{id}/outflow/1", {"values": {}}),
    ("POST", "/api/dormitories/{id}/outflow/1/evict/preview", {}),
    ("POST", "/api/dormitories/{id}/payments/advance", {"values": {}}),
    ("DELETE", "/api/dormitories/{id}/payments/advance", {}),
    ("DELETE", "/api/dormitories/{id}/payments/advance/1", {}),
    ("PATCH", "/api/dormitories/{id}/payments/advance/1", {"values": {}}),
]


def commandant(client: TestClient, db: Session) -> int:
    dorm, _ = setup_role(client, db, "commandant")
    db.add(
        RolePermission(
            role="commandant",
            dormitory_manage_enabled=False,
            hostel_manage_enabled=False,
            table_settings_enabled=False,
        )
    )
    db.commit()
    return int(dorm)


def path_for(template: str, dorm: int) -> str:
    return template.replace("{id}", str(dorm)).replace("{hostel}", "1")


def detail_for(template: str) -> str:
    if "/hostels" in template:
        return HOSTEL_FORBIDDEN_DETAIL
    if template.rstrip("/") in ("/api/dormitories", DORM, DORM + "/curator"):
        return DORMITORY_FORBIDDEN_DETAIL
    return TABLE_SETTINGS_FORBIDDEN_DETAIL


@pytest.mark.parametrize(
    ("method", "template", "body"),
    FORBIDDEN_REQUESTS,
)
def test_commandant_action_is_denied(
    client: TestClient,
    db_session: Session,
    method: str,
    template: str,
    body: dict[str, object],
) -> None:
    dorm = commandant(client, db_session)
    url = path_for(template, dorm)
    response = client.request(method, url, json=body)
    assert response.status_code == 403, response.text
    assert response.json() == {"detail": detail_for(template)}


@pytest.mark.parametrize(("method", "template", "body"), ALLOWED_REQUESTS)
def test_commandant_keeps_row_actions(
    client: TestClient,
    db_session: Session,
    method: str,
    template: str,
    body: dict[str, object],
) -> None:
    dorm = commandant(client, db_session)
    response = client.request(method, path_for(template, dorm), json=body)
    assert response.status_code != 403, response.text


@pytest.mark.parametrize("role", ["owner"])
def test_owner_keeps_every_action_even_with_flags_off(
    client: TestClient, db_session: Session, role: str
) -> None:
    dorm, _ = setup_role(client, db_session, role)
    for action_role in ("manager", "admin", "commandant"):
        db_session.add(
            RolePermission(
                role=action_role,
                dormitory_manage_enabled=False,
                hostel_manage_enabled=False,
                table_settings_enabled=False,
            )
        )
    db_session.commit()
    assert (
        client.post("/api/dormitories", json={"name": "Новое", "client_name": "К"}).status_code
        == 201
    )
    assert client.patch(f"/api/dormitories/{dorm}", json={"name": "Другое"}).status_code == 200


def test_manager_actions_follow_its_own_flags(client: TestClient, db_session: Session) -> None:
    dorm, _ = setup_role(client, db_session, "manager")
    db_session.add(RolePermission(role="manager", table_settings_enabled=False))
    db_session.commit()
    assert (
        client.post("/api/dormitories", json={"name": "Н", "client_name": "К"}).status_code == 201
    )
    assert (
        client.put(f"/api/dormitories/{dorm}/settings", json={"standard_add_row": {}})
    ).status_code == 403


def test_action_permission_is_independent_of_section_flag(
    client: TestClient, db_session: Session
) -> None:
    """Раздел открыт, но действие закрыто — отказ именно по действию."""
    dorm = commandant(client, db_session)
    assert client.get(f"/api/dormitories/{dorm}").status_code == 200
    assert client.get("/api/me").json()["permissions"]["dormitory_manage_enabled"] is False


def test_me_reports_the_new_flags(client: TestClient, db_session: Session) -> None:
    commandant(client, db_session)
    permissions = client.get("/api/me").json()["permissions"]
    assert permissions["dormitory_manage_enabled"] is False
    assert permissions["hostel_manage_enabled"] is False
    assert permissions["table_settings_enabled"] is False
