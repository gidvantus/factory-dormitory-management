"""Помесячная история хостелов и автосохранение таблиц мест."""

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.hostel import HostelCell
from tests.conftest import sign_in

PLACES_EMAIL = "places@example.com"


def create_dormitory(client: TestClient) -> int:
    response = client.post("/api/dormitories", json={"name": "Северное", "client_name": "Клиент"})
    assert response.status_code == 201
    return response.json()["id"]


def test_hostels_carry_forward_and_keep_past_months(
    client: TestClient, db_session: Session
) -> None:
    assert client.get("/api/dormitories/1/hostels?from=2025-10-01&to=2025-10-31").status_code == 401
    sign_in(client, db_session, email=PLACES_EMAIL)
    base = f"/api/dormitories/{create_dormitory(client)}/hostels"
    october = "2025-10-01"
    first = client.post(base, json={"name": "Хостел 1", "month": october})
    second = client.post(base, json={"name": "Хостел 2", "month": october})
    assert first.status_code == second.status_code == 201
    first_id = first.json()["id"]
    second_id = second.json()["id"]
    assert client.post(base, json={"name": "хостел 2", "month": october}).status_code == 409

    cell_base = f"{base}/{second_id}/cells/2025-10-15"
    assert client.put(f"{cell_base}/residents_m", json={"value": 4}).status_code == 204
    assert client.put(f"{cell_base}/residents_f", json={"value": 3}).status_code == 204
    assert client.put(f"{cell_base}/paid_m", json={"value": 6}).status_code == 204
    assert client.put(f"{cell_base}/paid_f", json={"value": 5}).status_code == 204

    assert client.delete(f"{base}/{second_id}?month=2025-11-01").status_code == 204
    assert (
        client.put(
            f"{base}/{second_id}/cells/2025-11-10/residents_m", json={"value": 1}
        ).status_code
        == 409
    )
    assert client.delete(f"{base}/{second_id}?month=2025-11-01").status_code == 409

    replacement = client.post(base, json={"name": "Хостел 2", "month": "2025-12-01"})
    assert replacement.status_code == 201
    assert replacement.json()["id"] != second_id
    response = client.get(f"{base}?from=2025-10-01&to=2026-01-31")
    assert response.status_code == 200, response.text
    months = {item["month"]: item for item in response.json()["months"]}
    assert [item["name"] for item in months["2025-10-01"]["hostels"]] == ["Хостел 1", "Хостел 2"]
    assert [item["name"] for item in months["2025-11-01"]["hostels"]] == ["Хостел 1"]
    assert [item["name"] for item in months["2025-12-01"]["hostels"]] == ["Хостел 1", "Хостел 2"]
    assert [item["name"] for item in months["2026-01-01"]["hostels"]] == ["Хостел 1", "Хостел 2"]
    assert months["2025-10-01"]["days"][0] == "2025-10-01"
    old_hostel = months["2025-10-01"]["hostels"][1]
    assert old_hostel["id"] == second_id
    assert old_hostel["values"]["residents_total"]["2025-10-15"] == 7
    assert old_hostel["values"]["free_total"]["2025-10-15"] == 4
    assert old_hostel["values"]["paid_total"]["2025-10-15"] == 11
    assert months["2025-12-01"]["hostels"][1]["values"]["residents_total"] == {}
    assert months["2026-01-01"]["hostels"][0]["id"] == first_id


def test_hostel_dates_values_and_isolation(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session, email=PLACES_EMAIL)
    dormitory_id = create_dormitory(client)
    base = f"/api/dormitories/{dormitory_id}/hostels"
    assert client.post(base, json={"name": "А", "month": "2025-10-15"}).status_code == 422
    hostel_id = client.post(base, json={"name": "А", "month": "2025-10-01"}).json()["id"]
    assert client.post(base, json={"name": "А", "month": "2025-09-01"}).status_code == 409
    assert (
        client.put(f"{base}/{hostel_id}/cells/2025-09-30/paid_m", json={"value": 1}).status_code
        == 409
    )
    assert (
        client.put(f"{base}/{hostel_id}/cells/2025-10-15/paid_m", json={"value": -1}).status_code
        == 422
    )
    assert (
        client.put(f"{base}/{hostel_id}/cells/2025-10-15/paid_m", json={"value": 0}).status_code
        == 204
    )
    assert client.get(f"{base}?from=2025-10-15&to=2025-10-16").json()["months"][0]["days"] == [
        "2025-10-15",
        "2025-10-16",
    ]
    assert (
        client.put(f"{base}/{hostel_id}/cells/2025-10-15/paid_m", json={"value": None}).status_code
        == 204
    )
    assert (
        client.get(f"{base}?from=2025-10-15&to=2025-10-15").json()["months"][0]["hostels"][0][
            "values"
        ]["free_total"]
        == {}
    )
    other = create_dormitory(client)
    assert (
        client.get(f"/api/dormitories/{other}/hostels?from=2025-10-01&to=2025-10-31").json()[
            "months"
        ][0]["hostels"]
        == []
    )
    assert (
        client.delete(f"/api/dormitories/{other}/hostels/{hostel_id}?month=2025-11-01").status_code
        == 404
    )
    assert (
        client.post(f"/api/dormitories/{other}/hostels/{hostel_id}/restore?version=0").status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/dormitories/{other}/hostels/{hostel_id}/name",
            json={"name": "Новое", "version": 0},
        ).status_code
        == 404
    )


def test_restore_preserves_hostel_values_and_allows_rename_to_resolve_name_conflict(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dormitory = f"/api/dormitories/{create_dormitory(client)}"
    base = dormitory + "/hostels"
    october, november, december = "2025-10-01", "2025-11-01", "2025-12-01"
    created = client.post(base, json={"name": "Квартира", "month": october})
    assert created.is_success, created.text
    hostel_id = created.json()["id"]
    path = f"{base}/{hostel_id}"
    assert client.put(f"{path}/cells/{november}/paid_m", json={"value": 7}).is_success
    report = client.post(
        dormitory + "/report/rows",
        json={
            "name": "Места в квартире",
            "link": {"table_key": "places", "hostel_id": hostel_id, "metric": "paid_total"},
        },
    )
    assert report.is_success, report.text
    assert client.delete(f"{path}?month={november}").is_success
    settings_url = f"{base}/settings?month={november}"
    settings = client.get(settings_url).json()
    assert settings["hostels"] == []
    removed = settings["removed_hostels"][0]
    assert (removed["id"], removed["removed_from_month"]) == (hostel_id, november)

    replacement = client.post(base, json={"name": "квартира", "month": december})
    assert replacement.is_success, replacement.text
    assert client.post(f"{path}/restore?version={removed['version']}").status_code == 409
    renamed = client.patch(
        f"{path}/name",
        json={
            "name": "  Старая квартира  ",
            "version": removed["version"],
        },
    )
    assert renamed.is_success, renamed.text
    assert client.post(f"{path}/restore?version={removed['version']}").status_code == 409
    version = client.get(settings_url).json()["removed_hostels"][0]["version"]
    assert client.post(f"{path}/restore?version={version}").status_code == 204
    assert client.post(f"{path}/restore?version={version}").status_code == 204
    settings = client.get(settings_url).json()
    assert settings["removed_hostels"] == []
    assert [(item["id"], item["name"]) for item in settings["hostels"]] == [
        (hostel_id, "Старая квартира"),
    ]
    periods = client.get(f"{base}?from={october}&to={december}").json()["months"]
    restored = periods[1]["hostels"][0]
    assert restored["id"] == hostel_id and restored["values"]["paid_m"] == {november: 7}
    assert periods[0]["hostels"][0]["name"] == "Старая квартира"
    rows = client.get(f"{dormitory}/report?from={november}&to={november}").json()["rows"]
    assert next(item["values"] for item in rows if item["id"] == report.json()["id"]) == {
        november: "7"
    }


def test_free_places_follow_sources_and_ignore_old_manual_values(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    base = f"/api/dormitories/{create_dormitory(client)}/hostels"
    hostel_id = client.post(base, json={"name": "А", "month": "2025-10-01"}).json()["id"]
    cells = f"{base}/{hostel_id}/cells"
    inputs = {
        "2025-10-15": {"paid_m": 10, "paid_f": 8, "residents_m": 6, "residents_f": 3},
        "2025-10-16": {"paid_m": 2, "residents_m": 5},
        "2025-10-17": {"paid_m": 0, "residents_m": 0, "paid_f": 0},
        "2025-10-18": {"residents_f": 3},
        "2025-11-01": {"paid_m": 100},
    }
    for day, fields in inputs.items():
        for field, value in fields.items():
            assert client.put(f"{cells}/{day}/{field}", json={"value": value}).status_code == 204

    old_cell = HostelCell(
        hostel_id=hostel_id, report_date=date(2025, 10, 15), field="free_m", value=99
    )
    db_session.add_all(
        [
            old_cell,
            HostelCell(
                hostel_id=hostel_id, report_date=date(2025, 10, 19), field="free_f", value=99
            ),
        ]
    )
    db_session.commit()

    def values() -> dict[str, dict[str, int]]:
        response = client.get(f"{base}?from=2025-10-15&to=2025-10-19")
        assert response.status_code == 200
        result: dict[str, dict[str, int]] = response.json()["months"][0]["hostels"][0]["values"]
        return result

    result = values()
    assert result["free_m"] == {"2025-10-15": 4, "2025-10-16": -3, "2025-10-17": 0}
    assert result["free_f"] == {"2025-10-15": 5, "2025-10-17": 0, "2025-10-18": -3}
    assert result["free_total"] == {
        "2025-10-15": 9,
        "2025-10-16": -3,
        "2025-10-17": 0,
        "2025-10-18": -3,
    }
    for field in ("free_m", "free_f", "free_total"):
        for manual_value in (1, None):
            assert (
                client.put(f"{cells}/2025-10-15/{field}", json={"value": manual_value}).status_code
                == 422
            )

    assert client.put(f"{cells}/2025-10-15/paid_m", json={"value": 12}).status_code == 204
    assert values()["free_total"]["2025-10-15"] == 11
    assert client.put(f"{cells}/2025-10-15/residents_m", json={"value": None}).status_code == 204
    assert values()["free_m"]["2025-10-15"] == 12
    assert client.put(f"{cells}/2025-10-15/paid_m", json={"value": None}).status_code == 204
    result = values()
    assert "2025-10-15" not in result["free_m"]
    assert result["free_total"]["2025-10-15"] == 5
    db_session.refresh(old_cell)
    assert old_cell.value == 99
