"""Сводка и мини-графики на рабочей поверхности персонала."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import personnel
from app.models.arrival_plan import ArrivalPlan
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.personnel import Employee
from app.models.resident import Resident, ResidentHistory
from tests.conftest import sign_in
from tests.test_arrival_inflow import decision, setup_plan
from tests.test_arrival_person_actions import person_url
from tests.test_inflow_entry import settle
from tests.test_personnel import API
from tests.test_reports import create_dormitory

DAY = date(2026, 10, 27)
PREVIOUS = DAY - timedelta(days=1)
NEXT = DAY + timedelta(days=1)


@pytest.fixture(autouse=True)
def freeze_today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(personnel, "today", lambda: DAY)


def summary(
    client: TestClient, dorm: int | None = None, start: date = PREVIOUS, end: date = NEXT
) -> dict[str, Any]:
    params: dict[str, Any] = {"employees": "none", "period_from": str(start), "period_to": str(end)}
    if dorm is not None:
        params["dormitory"] = dorm
    response = client.get(API, params=params)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()["workspace_summary"]
    assert data["residents"]["value"] == response.json()["counts"]["current"]
    return data


def test_arrival_is_not_settlement_and_cancel_reverts_counts(
    client: TestClient, db_session: Session
) -> None:
    dorm, base, plan = setup_plan(client, db_session)
    assert summary(client)["directed"] == {"value": 2, "series": [0, 2, 0]}
    assert client.post(base + "/arrival-status", json=decision(plan)).status_code == 204
    (inflow,) = db_session.scalars(select(PersonnelInflow))
    assert summary(client)["settled"]["value"] == 0
    assert client.post(person_url(plan, 1) + "/cancel", json={"revision": 1}).status_code == 200
    after = summary(client)
    assert after["directed"]["value"] == after["directed_today"]["value"] == 1
    settle(client, dorm, inflow.id)
    confirmed = summary(client)
    assert confirmed["settled"] == {"value": 1, "series": [0, 1]}
    assert confirmed["residents"]["value"] == 1
    url = f"/api/dormitories/{dorm}/inflow/{inflow.id}/settlement/cancel"
    preview = client.post(url + "/preview")
    assert preview.status_code == 200, preview.text
    assert (
        client.post(url, json={"preview_token": preview.json()["preview_token"]}).status_code == 200
    )
    cancelled = summary(client)
    assert cancelled["settled"]["value"] == cancelled["residents"]["value"] == 0


def test_move_and_no_show_change_correct_dorm_without_affecting_today_filter(
    client: TestClient, db_session: Session
) -> None:
    dorm, base, plan = setup_plan(client, db_session)
    other = create_dormitory(client, "Другой дом")
    assert client.post(base + "/arrival-status", json=decision(plan, "no_show")).status_code == 204
    assert summary(client, dorm)["directed_today"]["value"] == 1
    assert summary(client, dorm, NEXT, NEXT)["directed_today"]["value"] == 1
    move = {"revision": 1, "dormitory_id": other, "date": str(NEXT)}
    assert client.post(person_url(plan, 1) + "/reschedule", json=move).status_code == 200
    assert summary(client, dorm)["directed"]["value"] == 0
    assert summary(client, other)["directed"] == {"value": 1, "series": [0, 0, 1]}
    assert summary(client)["directed_today"]["value"] == 0
    assert summary(client, other, NEXT, NEXT)["directed"]["series"] == [1]
    assert all(not metric["value"] for metric in summary(client, 999999).values())


def test_resident_history_and_today_use_distinct_cards_and_selected_dorm(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    first, second = create_dormitory(client), create_dormitory(client, "Другой дом")
    for dorm in db_session.scalars(select(Dormitory)):
        dorm.resident_history_since = DAY - timedelta(days=10)
    one, two = Employee(full_name="Первый"), Employee(full_name="Второй")
    db_session.add_all([one, two])
    db_session.flush()
    a = Resident(dormitory_id=first, employee_id=one.id, shift_end=DAY)
    b = Resident(dormitory_id=first, employee_id=one.id, shift_end=PREVIOUS)
    c = Resident(dormitory_id=second, employee_id=two.id, shift_end=NEXT)
    db_session.add_all([a, b, c])
    db_session.flush()
    a.history_started_on = b.history_started_on = c.history_started_on = DAY
    db_session.add(
        ResidentHistory(
            dormitory_id=first,
            resident_id=a.id,
            starts_on=PREVIOUS,
            ends_on=DAY,
        )
    )
    db_session.commit()
    data = summary(client, first, NEXT, NEXT)
    assert data["ending_today"] == {"value": 1, "series": [0, 0, 0, 0, 0, 1, 1]}
    assert data["residents"] == {"value": 1, "series": [0, 0, 0, 0, 0, 1, 1]}
    assert summary(client, second)["ending_today"]["value"] == 0
    assert summary(client)["residents"]["value"] == 2


def test_settlement_date_and_moscow_timestamp_fallback_and_bounded_series(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    db_session.add_all(
        [
            PersonnelInflow(dormitory_id=dorm, processed_as="residents", settlement_date=PREVIOUS),
            PersonnelInflow(
                dormitory_id=dorm,
                processed_as="residents",
                processed_at=datetime(2026, 10, 26, 22, tzinfo=UTC),
            ),
            PersonnelInflow(dormitory_id=dorm, processed_as="outflow", settlement_date=DAY),
            PersonnelInflow(dormitory_id=dorm, processed_as="residents", settlement_date=NEXT),
            ArrivalPlan(dormitory_id=dorm, date=DAY, count=2, names=[]),
        ]
    )
    db_session.commit()
    assert summary(client)["settled"] == {"value": 2, "series": [1, 1]}
    assert summary(client, dorm, NEXT, NEXT)["settled"] == {"value": 0, "series": []}
    data = summary(client, dorm, date(2000, 1, 1), date(2099, 12, 31))
    for key in ("directed", "settled"):
        assert data[key]["value"] == sum(data[key]["series"]) == 2
        assert len(data[key]["series"]) <= 96
