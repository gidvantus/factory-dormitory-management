"""Прокси прав доступа: авторизация, передача галочки и отказа сервера."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import SERVICE_TOKEN, MainApi, login

PATH = "/api/access-rights"
ROW = {"role": "manager", "import_enabled": False, "export_enabled": True}
ROW.update(
    {
        section + "_enabled": True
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
    }
)
ROW.update({"crm_individual_enabled": True, "crm_legal_entity_enabled": True})
ROW.update(
    dict.fromkeys(
        (
            "dormitory_manage_enabled",
            "hostel_manage_enabled",
            "table_settings_enabled",
            "overview_edit_enabled",
            "personnel_edit_enabled",
            "statistics_edit_enabled",
            "personnel_card_edit_enabled",
            "report_structure_enabled",
        ),
        True,
    )
)


def test_session_is_required(client: TestClient, main_api: MainApi) -> None:
    assert client.get(PATH).status_code == 401
    assert client.patch(PATH + "/manager", json={"import_enabled": False}).status_code == 401
    assert not main_api.requests


def test_reads_platform_rights(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = lambda request: httpx.Response(200, json=[ROW])
    login(client)
    assert client.get(PATH).json() == [ROW]
    request = main_api.requests[-1]
    assert request.url.path == "/api/platform/access-rights"
    assert request.headers["X-Operator-Token"] == SERVICE_TOKEN


def test_forwards_only_changed_checkbox(client: TestClient, main_api: MainApi) -> None:
    main_api.handler = lambda request: httpx.Response(200, json=ROW)
    login(client)
    response = client.patch(PATH + "/manager", json={"import_enabled": False})
    assert response.status_code == 200
    assert response.json() == ROW
    request = main_api.requests[-1]
    assert request.method == "PATCH"
    assert request.url.path == "/api/platform/access-rights/manager"
    assert json.loads(request.content) == {"import_enabled": False}


def test_forwards_sidebar_checkbox_without_resetting_other_permissions(
    client: TestClient, main_api: MainApi
) -> None:
    main_api.handler = lambda request: httpx.Response(200, json={**ROW, "personnel_enabled": False})
    login(client)
    response = client.patch(PATH + "/manager", json={"personnel_enabled": False})
    assert response.status_code == 200
    assert response.json()["personnel_enabled"] is False
    assert response.json()["dormitories_enabled"] is True
    assert json.loads(main_api.requests[-1].content) == {"personnel_enabled": False}


@pytest.mark.parametrize(
    "field",
    ["crm_individual_enabled", "crm_legal_entity_enabled"],
)
def test_forwards_each_crm_kind_checkbox_and_keeps_both_in_response(
    client: TestClient, main_api: MainApi, field: str
) -> None:
    other = (
        "crm_legal_entity_enabled"
        if field == "crm_individual_enabled"
        else "crm_individual_enabled"
    )
    main_api.handler = lambda request: httpx.Response(
        200, json=[ROW] if request.method == "GET" else {**ROW, field: False}
    )
    login(client)
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.json()[0]["crm_individual_enabled"] is True
    assert response.json()[0]["crm_legal_entity_enabled"] is True
    assert "crm_enabled" not in response.json()[0]

    response = client.patch(PATH + "/manager", json={field: False})
    assert response.status_code == 200
    assert response.json()[field] is False
    assert response.json()[other] is True
    assert json.loads(main_api.requests[-1].content) == {field: False}


def test_keeps_edit_permissions_in_response(client: TestClient, main_api: MainApi) -> None:
    row = {
        **ROW,
        "overview_edit_enabled": False,
        "personnel_card_edit_enabled": False,
    }
    main_api.handler = lambda request: httpx.Response(200, json=[row])
    login(client)
    rights = client.get(PATH).json()[0]
    assert rights["overview_edit_enabled"] is False
    assert rights["personnel_card_edit_enabled"] is False
    assert rights["report_structure_enabled"] is True

    main_api.handler = lambda request: httpx.Response(
        200, json={**ROW, "report_structure_enabled": False}
    )
    response = client.patch(PATH + "/manager", json={"report_structure_enabled": False})
    assert response.status_code == 200
    assert response.json()["report_structure_enabled"] is False
    assert json.loads(main_api.requests[-1].content) == {"report_structure_enabled": False}


@pytest.mark.parametrize("code", [422, 503])
def test_preserves_validation_error_or_gateway_error(
    client: TestClient, main_api: MainApi, code: int
) -> None:
    main_api.handler = lambda request: httpx.Response(code, json={"detail": "Проверка права"})
    login(client)
    response = client.patch(PATH + "/manager", json={"import_enabled": "false"})
    assert response.status_code == (502 if code == 503 else code)
