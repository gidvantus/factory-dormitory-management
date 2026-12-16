"""Поимённый состав с даты включения, включая поздние изменения."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from app import resident_history
from app.api import residents as residents_api
from app.hostel_resident_fields import set_occupancy_day
from app.models.dormitory import Dormitory
from app.models.resident import Resident
from tests.conftest import sign_in
from tests.test_reports import create_dormitory


def test_initial_roster_late_arrival_and_departure(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    sign_in(client, db_session)
    dormitory_id = create_dormitory(client)
    before_launch = date(2026, 12, 1)
    launched = date(2026, 12, 2)
    today = date(2026, 12, 6)
    monkeypatch.setattr(resident_history, "occupancy_today", lambda: today)
    monkeypatch.setattr(residents_api, "occupancy_today", lambda: today)
    dormitory = db_session.get(Dormitory, dormitory_id)
    assert dormitory is not None
    dormitory.resident_history_since = launched

    original = Resident(dormitory_id=dormitory_id, full_name="Первый проживающий")
    db_session.add(original)
    db_session.flush()
    db_session.execute(
        update(Resident).where(Resident.id == original.id).values(history_started_on=None)
    )
    late = Resident(dormitory_id=dormitory_id, full_name="Заселён задним числом")
    set_occupancy_day(late, date(2026, 12, 3))
    db_session.add(late)
    db_session.commit()

    def report(day: date):
        response = client.get(
            f"/api/dormitories/{dormitory_id}/residents/history", params={"day": day.isoformat()}
        )
        assert response.status_code == 200, response.text
        return response.json()

    assert report(before_launch)["availability"] == "before_history"
    assert report(launched)["total"] == 1
    assert report(date(2026, 12, 3))["total"] == 2
    set_occupancy_day(original, date(2026, 12, 4))
    db_session.delete(original)
    db_session.commit()
    assert report(date(2026, 12, 3))["total"] == 2
    assert report(date(2026, 12, 4))["rows"][0]["id"] == late.id
    assert report(date(2026, 12, 4))["total"] == 1
    resident_history.cancel_history(late)
    db_session.delete(late)
    db_session.commit()
    assert report(date(2026, 12, 3))["total"] == 1
    assert report(date(2026, 12, 4))["total"] == 0
    assert report(date(2026, 12, 7))["availability"] == "future"


def test_history_transfer_and_server_paging(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    sign_in(client, db_session)
    source_id = create_dormitory(client, "Северное")
    target_id = create_dormitory(client, "Южное")
    today = date(2026, 12, 5)
    first = date(2026, 12, 3)
    monkeypatch.setattr(resident_history, "occupancy_today", lambda: today)
    monkeypatch.setattr(residents_api, "occupancy_today", lambda: today)
    db_session.execute(
        update(Dormitory)
        .where(Dormitory.id.in_([source_id, target_id]))
        .values(resident_history_since=first)
    )
    residents = [
        Resident(dormitory_id=source_id, full_name=f"Рабочий {index:03}") for index in range(103)
    ]
    for row in residents:
        set_occupancy_day(row, first)
    db_session.add_all(residents)
    db_session.commit()
    moved = residents[0]
    moved.dormitory_id = target_id
    db_session.commit()

    def report(dormitory_id: int, day: date, page: int = 1):
        response = client.get(
            f"/api/dormitories/{dormitory_id}/residents/history",
            params={"day": day.isoformat(), "page": page},
        )
        assert response.status_code == 200, response.text
        return response.json()

    past = report(source_id, first, 2)
    assert past["total"] == 103
    assert len(past["rows"]) == 3
    assert moved.id in {row["id"] for row in past["rows"]}
    assert report(target_id, first)["total"] == 0
    assert report(source_id, today)["total"] == 102
    assert report(target_id, today)["rows"][0]["id"] == moved.id
