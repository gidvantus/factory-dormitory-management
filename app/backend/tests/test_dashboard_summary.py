"""Сводный отчёт: общие показатели, отдельные клиенты, пропуски и доступ."""

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import read_cache
from app.models.dormitory import Dormitory
from app.models.report import ReportCell, ReportRow
from app.schemas.report import ReportResponse, ReportRowResponse
from tests.conftest import sign_in


def setup_report(
    db: Session, name: str, row_name: str, values: list[str | None]
) -> tuple[int, int]:
    dorm = Dormitory(name=name, client_name="Общий клиент")
    db.add(dorm)
    db.flush()
    row = add_row(db, dorm.id, row_name, values)
    db.commit()
    return dorm.id, row.id


def add_row(
    db: Session,
    dorm: int,
    name: str,
    values: list[str | None],
    *,
    formula: str | None = None,
    percent: bool = False,
) -> ReportRow:
    row = ReportRow(
        dormitory_id=dorm, name=name, position=20, formula=formula, display_percent=percent
    )
    db.add(row)
    db.flush()
    for index, value in enumerate(values, 1):
        if value is not None:
            db.add(ReportCell(row_id=row.id, report_date=date(2026, 10, index), value=value))
    return row


def payload(dorm: int, row: int) -> dict[str, Any]:
    return {
        "name": "Большой отчёт",
        "display": "summary",
        "source_kind": "report",
        "period": "range",
        "sources": [],
        "all_dormitories": True,
        "summary": {
            "view": "daily",
            "label": "client",
            "dormitory_ids": [],
            "metrics": [
                {
                    "name": "Выход",
                    "aggregate": "sum",
                    "sources": [{"kind": "report", "dormitory_id": dorm, "row_id": row}],
                }
            ],
        },
    }


def test_summary_same_client_auto_match_aggregates_and_missing(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, row = setup_report(db_session, "Северное", "Выход", ["2", "4"])
    setup_report(db_session, "Южное", "  ВЫХОД  ", ["3", "7"])
    setup_report(db_session, "Западное", "Другой показатель", ["9", "9"])
    config = payload(dorm, row)
    url = "/api/dashboard/preview?from=2026-10-01&to=2026-10-02"
    for operation, expected in [("sum", [6, 10]), ("average", [3, 5]), ("last", [4, 7])]:
        config["summary"]["metrics"][0]["aggregate"] = operation
        response = client.post(url, json=config)
        assert response.status_code == 200, response.text
        result = response.json()
        rows = result["summary"]["rows"]
        assert [row["value"] for row in rows] == [*expected, None]
        assert [row["label"] for row in rows[:2]] == [
            "Общий клиент (Северное)",
            "Общий клиент (Южное)",
        ]
        assert rows[0]["daily"] == [
            {"date": "2026-10-01", "value": 2},
            {"date": "2026-10-02", "value": 4},
        ]
        assert len(result["errors"]) == 1
    config["all_dormitories"] = False
    config["summary"]["dormitory_ids"] = [dorm]
    # Сохранённый ID продолжает работать после переименования строки.
    db_session.get(ReportRow, row).name = "Выход переименован"  # type: ignore[union-attr]
    db_session.commit()
    saved = client.post("/api/dashboard/blocks", json={"revision": 0, "config": config})
    assert saved.status_code == 201, saved.text
    dashboard = client.get("/api/dashboard?from=2026-10-01&to=2026-10-02")
    assert dashboard.status_code == 200, dashboard.text
    assert len(dashboard.json()["widgets"][0]["summary"]["rows"]) == 1
    assert dashboard.json()["widgets"][0]["summary"]["rows"][0]["value"] == 4
    row = dashboard.json()["widgets"][0]["summary"]["rows"][0]
    assert row["row_name"] == "Выход переименован"
    assert row["label"] == "Общий клиент"


def test_summary_uses_recorded_days_and_keeps_all_dates(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, row = setup_report(db_session, "Северное", "Выход", ["2", None])
    config = payload(dorm, row)
    for end, count in [("2026-10-31", 31), ("2026-11-01", 32)]:
        response = client.post(f"/api/dashboard/preview?from=2026-10-01&to={end}", json=config)
        assert response.status_code == 200, response.text
        assert response.json()["errors"] == []
        result = response.json()["summary"]
        assert len(result["dates"]) == count
        assert len(result["rows"][0]["daily"]) == count
        assert result["rows"][0]["value"] == 2
        assert result["rows"][0]["daily"][1]["value"] is None
        assert result["totals"] == []


def test_expandable_summary_totals_respect_metric_order_scope_and_units(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    north, row = setup_report(db_session, "Северное", "Выход", ["2", "4"])
    south, _ = setup_report(db_session, "Южное", "Выход", ["3", "7"])
    excluded, _ = setup_report(db_session, "Исключённое", "Выход", ["99", "99"])
    archived, _ = setup_report(db_session, "Архивное", "Выход", ["99", "99"])
    archived_dormitory = db_session.get(Dormitory, archived)
    assert archived_dormitory is not None
    archived_dormitory.is_archived = True
    coverage = "Укомплектованность"
    sources = [
        ReportRow(
            dormitory_id=dormitory_id,
            name=coverage,
            formula=formula,
            display_percent=True,
            position=21,
        )
        for dormitory_id, formula in ((north, "=0.75"), (south, "=1.05"))
    ]
    db_session.add_all(sources)
    db_session.commit()
    config = payload(north, row)
    config["excluded_dormitory_ids"] = [excluded]
    config["summary"]["view"] = "expandable"
    config["summary"]["metrics"].insert(0, {"name": coverage, "aggregate": "average"})
    period = "?from=2026-10-01&to=2026-10-02"
    response = client.post("/api/dashboard/preview" + period, json=config)
    assert response.status_code == 200, response.text
    summary = response.json()["summary"]
    assert {row["dormitory_id"] for row in summary["rows"]} == {north, south}
    assert summary["totals"] == [
        {
            "metric": coverage,
            "aggregate": "average",
            "value": 0.9,
            "display_percent": True,
            "daily": [{"date": day, "value": 0.9} for day in summary["dates"]],
            "percent_dates": summary["dates"],
        },
        {
            "metric": "Выход",
            "aggregate": "sum",
            "value": 16,
            "display_percent": False,
            "daily": [
                {"date": "2026-10-01", "value": 5},
                {"date": "2026-10-02", "value": 11},
            ],
            "percent_dates": [],
        },
    ]
    saved = client.post("/api/dashboard/blocks", json={"revision": 0, "config": config})
    assert saved.status_code == 201, saved.text
    assert saved.json()["blocks"][0]["config"]["summary"]["view"] == "expandable"
    dashboard = client.get("/api/dashboard" + period)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["widgets"][0]["summary"]["totals"] == summary["totals"]

    updated = client.patch(
        f"/api/dormitories/{south}/report/rows/{sources[1].id}", json={"display_percent": False}
    )
    assert updated.is_success, updated.text
    dashboard = client.get("/api/dashboard" + period)
    assert dashboard.status_code == 200, dashboard.text
    widget = dashboard.json()["widgets"][0]
    assert widget["summary"]["totals"] == [
        {
            "metric": coverage,
            "aggregate": "average",
            "value": None,
            "display_percent": False,
            "daily": [{"date": day, "value": None} for day in summary["dates"]],
            "percent_dates": [],
        },
        summary["totals"][1],
    ]
    assert any("смешаны числа и проценты" in error for error in widget["errors"])


def test_expandable_summary_aggregates_available_days_and_dormitories(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    north, row = setup_report(db_session, "Северное", "Выход", ["2", "4"])
    setup_report(db_session, "Южное", "Выход", [None, "7"])
    config = payload(north, row)
    config["summary"]["view"] = "expandable"
    url = "/api/dashboard/preview?from=2026-10-01&to=2026-10-02"
    metric = config["summary"]["metrics"][0]
    for aggregate, expected in (("sum", 13), ("average", 6.5), ("last", 11)):
        metric["aggregate"] = aggregate
        response = client.post(url, json=config)
        assert response.status_code == 200, response.text
        assert response.json()["summary"]["totals"] == [
            {
                "metric": "Выход",
                "aggregate": aggregate,
                "value": expected,
                "display_percent": False,
                "daily": [
                    {"date": "2026-10-01", "value": 2},
                    {"date": "2026-10-02", "value": 11},
                ],
                "percent_dates": [],
            }
        ]
    setup_report(db_session, "Западное", "Другой показатель", ["9", "9"])
    response = client.post(url, json=config)
    assert response.status_code == 200, response.text
    assert response.json()["summary"]["totals"][0]["value"] == 11
    assert response.json()["errors"] == [
        "Общий клиент (Западное): показатель «Выход» отсутствует или неоднозначен"
    ]


@pytest.mark.parametrize("view", ["expandable", "daily", "totals"])
def test_summary_uses_valid_pairs_for_any_named_ratio(
    client: TestClient, db_session: Session, view: str
) -> None:
    sign_in(client, db_session)
    north, north_done = setup_report(db_session, "Северное", "Сделано", ["0", "3", "0", None])
    south, south_done = setup_report(db_session, "Южное", "Факт", ["5", "4", "4", "0"])
    north_plan = add_row(db_session, north, "Цель", ["0", None, "2", "6"])
    south_plan = add_row(db_session, south, "План", ["5", "8", "8", "0"])
    north_ratio = add_row(
        db_session, north, "Выполнение", [], formula="=([Сделано] / [Цель])", percent=True
    )
    south_ratio = add_row(db_session, south, "Доля", [], formula="=[Факт] / [План]", percent=True)
    add_row(db_session, north, "Остаток", ["5", "5", "5", "5"])
    add_row(db_session, south, "Остаток", ["10", "10", "10", "10"])
    db_session.commit()

    def metric(name: str, ids: tuple[int, int], aggregate: str = "sum") -> dict[str, Any]:
        return {
            "name": name,
            "aggregate": aggregate,
            "sources": [
                {"kind": "report", "dormitory_id": dorm, "row_id": row}
                for dorm, row in zip((north, south), ids, strict=True)
            ],
        }

    config = payload(north, north_done)
    config["summary"].update(
        view=view,
        metrics=[
            metric("Факт общий", (north_done, south_done)),
            metric("Цель общая", (north_plan.id, south_plan.id)),
            metric("Доля общая", (north_ratio.id, south_ratio.id), "average"),
            {"name": "Остаток", "aggregate": "sum"},
        ],
    )
    path = "/api/dashboard/preview?from=2026-10-01&to=2026-10-04"
    response = client.post(path, json=config)
    assert response.is_success, response.text
    widget = response.json()
    assert widget["errors"] == [
        "Общий клиент (Северное): «Сделано» задано при пустом или нулевом «Цель» (02.10.2026)"
    ]

    def daily(item: dict[str, Any]) -> list[float | None]:
        return [point["value"] for point in item["daily"]]

    north_rows = {
        row["metric"]: row for row in widget["summary"]["rows"] if row["dormitory_id"] == north
    }
    assert daily(north_rows["Факт общий"]) == [0, None, 0, None]
    assert daily(north_rows["Доля общая"]) == [None, None, 0, None]
    assert north_rows["Доля общая"]["value"] == 0
    assert north_rows["Доля общая"]["display_percent"] is True
    if view == "expandable":
        totals = {row["metric"]: row for row in widget["summary"]["totals"]}
        assert daily(totals["Факт общий"]) == [5, 4, 4, 0]
        assert daily(totals["Цель общая"]) == [5, 8, 10, 6]
        assert daily(totals["Доля общая"]) == [1, 0.5, 0.4, None]
        assert daily(totals["Остаток"]) == [15, 15, 15, 15]
        assert totals["Доля общая"]["value"] == pytest.approx((1 + 0.5 + 0.4) / 3)

        del config["summary"]["metrics"][1:]
        response = client.post(path, json=config)
        assert response.is_success, response.text
        assert response.json()["errors"] == widget["errors"]
        assert daily(response.json()["summary"]["totals"][0]) == [5, 4, 4, 0]


def test_summary_distinguishes_empty_formula_inputs_from_formula_errors(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, _ = setup_report(db_session, "Северное", "Расход", ["0", "2", "3"])
    add_row(db_session, dorm, "Лимит", [None, "0", "4"])
    calculated = add_row(db_session, dorm, "Расчёт", [], formula="=2 * ([Расход] / [Лимит])")
    add_row(db_session, dorm, "Ошибочная формула", [], formula="=0/0")
    db_session.commit()
    config = payload(dorm, calculated.id)
    config["summary"]["metrics"][0]["name"] = "Расчёт"
    config["summary"]["metrics"].append({"name": "Ошибочная формула"})
    path = "/api/dashboard/preview?from=2026-10-01&to=2026-10-03"
    response = client.post(path, json=config)
    assert response.is_success, response.text
    widget = response.json()
    assert widget["summary"]["rows"][0]["value"] == 1.5
    assert widget["errors"] == [
        "Общий клиент (Северное): «Расчёт» — Деление на ноль (02.10.2026)",
        "Общий клиент (Северное): «Ошибочная формула» — Деление на ноль "
        "(01.10.2026, 02.10.2026, 03.10.2026)",
    ]


def test_expandable_summary_keeps_daily_units_separate_from_last_day_format(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    sign_in(client, db_session)
    north, north_row = setup_report(db_session, "Северное", "Выход", [])
    south, south_row = setup_report(db_session, "Южное", "Выход", [])
    dates = ["2026-10-01", "2026-10-02", "2026-10-03"]
    rows = {
        dormitory_id: ReportRowResponse(
            id=row_id,
            name="Выход",
            position=20,
            formula=None,
            values=dict(zip(dates, values, strict=True)),
            errors={},
            percent_dates=set(dates[:percent_days]),
        )
        for dormitory_id, row_id, values, percent_days in (
            (north, north_row, ["0.75", "0.8", "0"], 2),
            (south, south_row, ["1.05", "4", "0"], 1),
        )
    }
    reads: list[int] = []

    def report(
        _db: Session, dormitory_id: int, _dormitory: Dormitory, start: date, end: date
    ) -> ReportResponse:
        reads.append(dormitory_id)
        return ReportResponse(from_date=start, to_date=end, rows=[rows[dormitory_id]])

    monkeypatch.setattr(read_cache, "report", report)
    config = payload(north, north_row)
    config["summary"]["view"] = "expandable"
    config["summary"]["metrics"][0]["aggregate"] = "last"
    response = client.post("/api/dashboard/preview?from=2026-10-01&to=2026-10-03", json=config)
    assert response.status_code == 200, response.text
    assert reads == [north, south]
    assert response.json()["summary"]["totals"] == [
        {
            "metric": "Выход",
            "aggregate": "last",
            "value": 0,
            "display_percent": False,
            "daily": [
                {"date": dates[0], "value": 0.9},
                {"date": dates[1], "value": None},
                {"date": dates[2], "value": 0},
            ],
            "percent_dates": [dates[0]],
        }
    ]


def test_saved_summary_inherits_report_format_after_source_change(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    name = "Укомплектованность"
    dorm, row = setup_report(db_session, "Северное", name, [])
    other, _ = setup_report(db_session, "Южное", name, ["4", "6"])
    source_url = f"/api/dormitories/{dorm}/report/rows/{row}"
    assert client.patch(source_url, json={"formula": "=3/4", "display_percent": True}).is_success
    config = payload(dorm, row)
    config["summary"]["metrics"][0].update(name=name, aggregate="average")
    period = "?from=2026-10-01&to=2026-10-02"
    response = client.post("/api/dashboard/preview" + period, json=config)
    assert response.is_success, response.text
    expected = [(dorm, 0.75, True), (other, 5, False)]

    def values(rows: list[dict[str, Any]]) -> list[tuple[int, float, bool]]:
        return [(item["dormitory_id"], item["value"], item["display_percent"]) for item in rows]

    assert values(response.json()["summary"]["rows"]) == expected
    assert client.post("/api/dashboard/blocks", json={"revision": 0, "config": config}).is_success
    url = "/api/dashboard" + period
    assert values(client.get(url).json()["widgets"][0]["summary"]["rows"]) == expected

    assert client.patch(source_url, json={"display_percent": False}).is_success
    assert values(client.get(url).json()["widgets"][0]["summary"]["rows"]) == [
        (dorm, 0.75, False),
        (other, 5, False),
    ]


def test_summary_persists_metric_order_and_independent_colors(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm, outflow = setup_report(db_session, "Северное", "Итого Отток", ["3"])
    resident_count = ReportRow(
        dormitory_id=dorm, name="Итого Проживает", position=21, formula="=12"
    )
    db_session.add(resident_count)
    db_session.commit()
    config = payload(dorm, outflow)
    metrics = config["summary"]["metrics"]
    metrics[0]["name"] = "Итого Отток"
    metrics.append(
        {
            "name": "Итого Проживает",
            "aggregate": "sum",
            "sources": [{"kind": "report", "dormitory_id": dorm, "row_id": resident_count.id}],
        }
    )
    created = client.post("/api/dashboard/blocks", json={"revision": 0, "config": config})
    assert created.status_code == 201, created.text
    block = created.json()["blocks"][0]
    assert all(metric["color"] is None for metric in block["config"]["summary"]["metrics"])

    metrics.reverse()
    metrics[0]["color"] = "mint"
    metrics[1]["color"] = "rose"
    url = f"/api/dashboard/blocks/{block['id']}"
    updated = client.put(url, json={"revision": 1, "config": config})
    assert updated.status_code == 200, updated.text
    loaded = client.get("/api/dashboard/layout").json()["blocks"][0]["config"]["summary"]
    assert loaded["metrics"] == metrics

    dashboard = client.get("/api/dashboard?from=2026-10-01&to=2026-10-01")
    assert dashboard.status_code == 200, dashboard.text
    rows = dashboard.json()["widgets"][0]["summary"]["rows"]
    assert [(row["metric"], row["value"]) for row in rows] == [
        ("Итого Проживает", 12),
        ("Итого Отток", 3),
    ]
    metrics[0]["color"] = "unknown"
    assert client.put(url, json={"revision": 2, "config": config}).status_code == 422


def test_summary_foreign_dormitory_is_rejected(client: TestClient, db_session: Session) -> None:
    owner = sign_in(client, db_session)
    dorm, row = setup_report(db_session, "Чужое", "Выход", ["2", "4"])
    # Переключаем владельца, оставляя источник в первой организации.
    sign_in(client, db_session, email="summary-other@example.com")
    assert owner.active_organization_id is not None
    response = client.post(
        "/api/dashboard/preview?from=2026-10-01&to=2026-10-02", json=payload(dorm, row)
    )
    assert response.status_code == 404
