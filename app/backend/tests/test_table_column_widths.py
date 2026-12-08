import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.organization import OrganizationMember
from app.models.table_view import TableView
from tests.conftest import add_colleague, create_user, login, organizations_for, sign_in
from tests.test_reports import create_dormitory

PATH = "/api/table-column-widths"
TABLE = "dashboard:widget-1:summary"


def test_column_widths_patch_one_key_and_reset_without_changing_shared_view_or_zoom(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    dormitory = create_dormitory(client)
    table_key = f"dormitories/{dormitory}/table-views/report"
    path = f"{PATH}?table_key={table_key}"
    view = f"/api/{table_key}"
    layout = {"rows": [], "columns": [], "row_colors": {}, "column_colors": {"name": "peach"}}
    assert client.put(view, json={"revision": 0, "state": layout}).status_code == 200
    assert client.put(view + "/zoom", json={"percent": 125}).status_code == 200
    identifier = (user.active_organization_id, f"column-widths:user-{user.id}", table_key)

    empty = client.get(path)
    assert empty.json() == {"widths": {}}
    assert empty.headers["Cache-Control"] == "private, no-store"
    assert client.patch(path, json={"column_key": "name", "width": None}).status_code == 204
    assert db_session.get(TableView, identifier) is None
    for column, width in (("name", 190), ("2026-12-08", 92.5), ("$total", 40)):
        response = client.patch(path, json={"column_key": column, "width": width})
        assert response.status_code == 204, response.text
        assert response.content == b""
    assert client.get(path).json() == {"widths": {"name": 190, "2026-12-08": 92.5, "$total": 40}}
    assert client.patch(path, json={"column_key": "name", "width": 1200}).status_code == 204
    assert client.get(path).json() == {"widths": {"name": 1200, "2026-12-08": 92.5, "$total": 40}}

    for column in ("2026-12-08", "$total", "name", "name"):
        assert client.patch(path, json={"column_key": column, "width": None}).status_code == 204
    assert client.get(path).json() == {"widths": {}}
    assert db_session.get(TableView, identifier) is None
    assert client.get(view).json() == {"revision": 1, "state": layout}
    assert client.get(view + "/zoom").json() == {"percent": 125}


def test_widths_are_personal_and_isolated_when_switching_organizations(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    first = user.active_organization_id
    assert first is not None
    path = f"{PATH}?table_key={TABLE}"
    column = "5bd807ce-6fb1-4954-a6fb-b32ddd9ad742"
    assert client.patch(path, json={"column_key": column, "width": 210}).status_code == 204
    colleague = add_colleague(db_session, first)
    assert login(client, colleague.email).status_code == 200
    assert client.get(path).json() == {"widths": {}}
    assert client.patch(path, json={"column_key": column, "width": 88}).status_code == 204

    other_owner = create_user(db_session, email="other@example.com")
    other, _ = organizations_for(db_session, other_owner)
    db_session.add(OrganizationMember(organization_id=other.id, user_id=user.id, role="manager"))
    user.active_organization_id = other.id
    db_session.commit()
    assert login(client, user.email).status_code == 200
    assert client.get(path).json() == {"widths": {}}
    assert client.patch(path, json={"column_key": column, "width": 160}).status_code == 204

    user.active_organization_id = first
    db_session.commit()
    assert client.get(path).json() == {"widths": {column: 210}}
    other_table = client.get(PATH, params={"table_key": "dashboard:widget-2:summary"})
    assert other_table.json() == {"widths": {}}


def test_widths_need_active_membership_but_are_available_without_subscription(
    client: TestClient, db_session: Session
) -> None:
    path = f"{PATH}?table_key={TABLE}"
    payload = {"column_key": "name", "width": 90}
    assert client.get(path).status_code == 401
    assert client.patch(path, json=payload).status_code == 401

    sign_in(client, db_session, email="pending@example.com", is_active=False)
    assert client.get(path).status_code == 403
    assert client.patch(path, json=payload).status_code == 403

    sign_in(client, db_session, email="no-org@example.com", organization=False)
    assert client.get(path).status_code == 404
    assert client.patch(path, json=payload).status_code == 404

    sign_in(client, db_session, email="no-subscription@example.com", trial_active=False)
    assert client.patch(path, json=payload).status_code == 204
    assert client.get(path).json() == {"widths": {"name": 90}}


@pytest.mark.parametrize("table_key", ["", "dashboard/../summary", "a b", "a" * 121])
def test_rejects_invalid_table_key(client: TestClient, db_session: Session, table_key: str) -> None:
    sign_in(client, db_session)
    assert client.get(PATH, params={"table_key": table_key}).status_code == 422


@pytest.mark.parametrize(
    ("column_key", "width"),
    [
        ("", 50),
        ("a" * 161, 50),
        ("../id", 50),
        ("__proto__", 50),
        ("id", 39),
        ("id", 1201),
        ("id", "100"),
        ("id", True),
    ],
)
def test_rejects_invalid_column_or_width(
    client: TestClient, db_session: Session, column_key: str, width: object
) -> None:
    sign_in(client, db_session)
    response = client.patch(
        PATH, params={"table_key": TABLE}, json={"column_key": column_key, "width": width}
    )
    assert response.status_code == 422
