"""Каталог, настройки и расчёт строк общего отчёта в верхней сводке."""

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from app import read_cache, report_readiness
from app.models.dashboard_block import DEFAULT_DASHBOARD_ORDER
from app.models.dormitory import Dormitory
from app.models.report import ReportCell, ReportRow
from app.schemas.report import ReportResponse, ReportRowResponse
from tests.conftest import add_colleague, login, sign_in

CATALOG = "/api/dashboard/summary/report-rows"
PREVIEW = "/api/dashboard/summary/preview"
DASHBOARD = "/api/dashboard"
LAYOUT = "/api/dashboard/layout"
FIRST = date(2026, 12, 1)
SECOND = date(2026, 12, 2)
FUTURE = date(2026, 12, 3)
PERIOD = "?from=2026-12-01&to=2026-12-03"


@pytest.fixture(autouse=True)
def freeze_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(report_readiness, "today_moscow", lambda: SECOND)
    monkeypatch.setattr("app.api.dashboard_blocks.today_moscow", lambda: SECOND)


def make_dorm(db: Session, owner: int, name: str, **fields: Any) -> Dormitory:
    row = Dormitory(organization_id=owner, name=name, client_name="Клиент", **fields)
    db.add(row)
    db.flush()
    return row


def make_row(
    db: Session,
    dorm: Dormitory,
    name: str,
    values: dict[date, str] | None = None,
    **fields: Any,
) -> ReportRow:
    row = ReportRow(dormitory_id=dorm.id, name=name, position=1, **fields)
    db.add(row)
    db.flush()
    db.add_all(
        ReportCell(row_id=row.id, report_date=day, value=value)
        for day, value in (values or {}).items()
    )
    return row


def source(row: ReportRow) -> dict[str, int | str]:
    return {"kind": "report", "dormitory_id": row.dormitory_id, "row_id": row.id}


def test_catalog_is_batched_scoped_and_leaves_ambiguous_names_unbound(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = sign_in(client, db_session, email="report-catalog@example.com")
    foreign = sign_in(client, db_session, email="report-catalog-other@example.com")
    assert owner.active_organization_id is not None and foreign.active_organization_id is not None
    member = add_colleague(db_session, owner.active_organization_id, role="commandant")
    north = make_dorm(db_session, owner.active_organization_id, "Север", curator_id=member.id)
    south = make_dorm(db_session, owner.active_organization_id, "Юг")
    third = make_dorm(db_session, owner.active_organization_id, "Третье")
    ambiguous = make_dorm(db_session, owner.active_organization_id, "Неоднозначное")
    archived = make_dorm(db_session, owner.active_organization_id, "Архив", is_archived=True)
    hidden = make_dorm(
        db_session, owner.active_organization_id, "Без отчёта", section_states={"report": "deleted"}
    )
    other = make_dorm(db_session, foreign.active_organization_id, "Чужое")
    first = make_row(db_session, north, "Отчёт сдачи")
    second = make_row(db_session, south, "ОТЧЕТ  СДАЧИ")
    make_row(db_session, third, "Отчет сдачи")
    ambiguous_row = make_row(db_session, ambiguous, "Отчёт сдачи")
    make_row(db_session, ambiguous, "Отчет сдачи")
    make_row(db_session, archived, "Архивное название")
    make_row(db_session, hidden, "Удалённое название")
    foreign_row = make_row(db_session, other, "Чужое название")
    db_session.commit()
    assert login(client, owner.email).is_success
    monkeypatch.setattr("app.dashboard_summary_sources.SUMMARY_REPORT_SOURCE_LIMIT", 2)
    sql: list[str] = []

    def observe(*args: Any) -> None:
        sql.append(args[2])

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", observe)
    try:
        response = client.get(CATALOG)
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert response.is_success, response.text
    assert response.json() == [
        {"kind": "report", "name": "Отчёт сдачи", "sources": [source(first), source(second)]},
    ]
    assert sum("FROM report_rows" in statement for statement in sql) == 1
    assert not any("table_columns" in statement for statement in sql)
    ambiguous_preview = client.post(
        PREVIEW + PERIOD,
        json={
            "sources": [
                {
                    "kind": "report",
                    "name": "Отчёт сдачи",
                    "sources": [source(ambiguous_row)],
                }
            ]
        },
    )
    assert ambiguous_preview.status_code == 422
    foreign_preview = client.post(
        PREVIEW + PERIOD,
        json={
            "sources": [
                {
                    "kind": "report",
                    "name": "Чужое название",
                    "sources": [source(foreign_row)],
                }
            ]
        },
    )
    assert foreign_preview.status_code == 404

    assert login(client, member.email).is_success
    assert client.get(CATALOG).json() == [
        {"kind": "report", "name": "Отчёт сдачи", "sources": [source(first)]},
    ]
    unassigned_preview = client.post(
        PREVIEW + PERIOD,
        json={
            "sources": [
                {
                    "kind": "report",
                    "name": "Отчёт сдачи",
                    "sources": [source(second)],
                }
            ]
        },
    )
    assert unassigned_preview.status_code == 404


def test_report_series_matches_preview_and_keeps_stable_saved_anchors(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = sign_in(client, db_session, email="report-summary@example.com")
    assert owner.active_organization_id is not None
    north = make_dorm(db_session, owner.active_organization_id, "Север")
    south = make_dorm(db_session, owner.active_organization_id, "Юг")
    numerator = make_row(db_session, north, "На линии", {FIRST: "8", SECOND: "17"})
    make_row(db_session, north, "В заявке", {FIRST: "10", SECOND: "0"})
    first = make_row(
        db_session, north, "Доля людей", formula="=[На линии]/[В заявке]", display_percent=True
    )
    make_row(db_session, south, "На линии", {FIRST: "6", SECOND: "4", FUTURE: "99"})
    make_row(db_session, south, "В заявке", {FIRST: "30", SECOND: "10", FUTURE: "100"})
    second = make_row(
        db_session, south, "ДОЛЯ  ЛЮДЕЙ", formula="=[На линии]/[В заявке]", display_percent=True
    )
    db_session.commit()
    choices = {group["name"]: group for group in client.get(CATALOG).json()}
    ratio_choice = choices["Доля людей"]
    count_choice = choices["На линии"]
    assert ratio_choice["sources"] == [source(first), source(second)]
    preview = client.post(PREVIEW + PERIOD, json={"sources": [ratio_choice, count_choice]})
    assert preview.is_success, preview.text
    assert preview.json() == {
        "report:доля людей": {
            "value": 0.4,
            "display_percent": True,
            "daily": [{"date": "2026-12-01", "value": 0.35}, {"date": "2026-12-02", "value": 0.4}],
        },
        "report:на линии": {
            "value": 4,
            "display_percent": False,
            "daily": [{"date": "2026-12-01", "value": 14}, {"date": "2026-12-02", "value": 4}],
        },
    }
    payload = {
        "revision": 0,
        "order": DEFAULT_DASHBOARD_ORDER,
        "summary_settings": {"primary": ratio_choice, "chart": count_choice},
    }
    saved = client.put(LAYOUT, json=payload)
    assert saved.is_success, saved.text
    assert saved.json()["summary_settings"]["primary"] == ratio_choice

    calls: list[int] = []
    original = read_cache.report

    def recorded_report(
        db: Session, dormitory_id: int, *args: Any, **kwargs: Any
    ) -> ReportResponse:
        calls.append(dormitory_id)
        return original(db, dormitory_id, *args, **kwargs)

    monkeypatch.setattr(read_cache, "report", recorded_report)
    dashboard = client.get(DASHBOARD + PERIOD + f"&dormitory_id={north.id}")
    assert dashboard.is_success, dashboard.text
    assert dashboard.json()["summary_report_metrics"] == preview.json()
    assert calls == [north.id, south.id]

    third = make_dorm(db_session, owner.active_organization_id, "Новое")
    make_row(
        db_session, third, "Доля людей", formula="=[На линии]/[В заявке]", display_percent=True
    )
    make_row(db_session, third, "На линии", {SECOND: "10"})
    make_row(db_session, third, "В заявке", {SECOND: "40"})
    first.name = "Переименованный показатель"
    db_session.commit()
    refreshed = client.get(DASHBOARD + PERIOD).json()["summary_report_metrics"]
    assert refreshed["report:доля людей"]["value"] == 0.28
    assert refreshed["report:доля людей"]["daily"][0]["value"] == 0.35
    assert refreshed["report:на линии"]["value"] == 14

    db_session.delete(first)
    make_row(db_session, north, "Доля людей", formula="=0.9", display_percent=True)
    db_session.commit()
    updated = client.put(
        LAYOUT,
        json={
            **payload,
            "revision": 1,
            "summary_settings": {
                "title": "Новый заголовок",
                "primary": ratio_choice,
                "chart": count_choice,
            },
        },
    )
    assert updated.is_success, updated.text
    assert (
        updated.json()["summary_settings"]["primary"]["sources"][0]["row_id"]
        == ratio_choice["sources"][0]["row_id"]
    )
    missing = client.get(DASHBOARD + PERIOD).json()["summary_report_metrics"]
    assert missing["report:доля людей"]["daily"][0]["value"] == 0.2
    assert numerator.id == count_choice["sources"][0]["row_id"]


def test_report_series_returns_percent_dates_for_varied_format(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = sign_in(client, db_session, email="report-summary-format@example.com")
    assert owner.active_organization_id is not None
    dorm = make_dorm(db_session, owner.active_organization_id, "Север")
    row = make_row(db_session, dorm, "Показатель")
    db_session.commit()

    def report(*_args: Any, **_kwargs: Any) -> ReportResponse:
        return ReportResponse(
            from_date=FIRST,
            to_date=SECOND,
            rows=[
                ReportRowResponse(
                    id=row.id,
                    name=row.name,
                    position=1,
                    formula=None,
                    percent_dates={FIRST.isoformat()},
                    values={FIRST.isoformat(): "0.75", SECOND.isoformat(): "4"},
                    errors={},
                )
            ],
        )

    monkeypatch.setattr(read_cache, "report", report)
    choice = {"kind": "report", "name": row.name, "sources": [source(row)]}
    result = client.post(PREVIEW + PERIOD, json={"sources": [choice]})
    assert result.is_success, result.text
    assert result.json()["report:показатель"] == {
        "value": 4,
        "display_percent": False,
        "percent_dates": [FIRST.isoformat()],
        "daily": [
            {"date": FIRST.isoformat(), "value": 0.75},
            {"date": SECOND.isoformat(), "value": 4},
        ],
    }
    future = client.post(PREVIEW + "?from=2026-12-03&to=2026-12-04", json={"sources": [choice]})
    assert future.json()["report:показатель"] == {
        "value": None,
        "display_percent": False,
        "daily": [],
    }
