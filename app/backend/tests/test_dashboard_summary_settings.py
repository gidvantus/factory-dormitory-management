"""Настройки и реальные источники верхней сводки организации."""

from datetime import UTC, date, datetime

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import report_readiness
from app.models.dashboard_block import DEFAULT_DASHBOARD_ORDER, DashboardLayout
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.report import ReportCell, ReportRow
from tests.conftest import login, sign_in
from tests.migration_support import VERSIONS, load_migration, with_operations

LAYOUT = "/api/dashboard/layout"
PERIOD = "/api/dashboard?from=2026-12-01&to=2026-12-06"
FIRST = date(2026, 12, 1)
SECOND = date(2026, 12, 2)
THIRD = date(2026, 12, 3)
FUTURE = date(2026, 12, 4)


def test_summary_settings_migration_preserves_existing_layout() -> None:
    migration = load_migration(VERSIONS / "0097_dashboard_summary_settings.py")
    assert migration.down_revision == "0096_system_identity_from_card"
    metadata = sa.MetaData()
    layouts = sa.Table(
        "dashboard_layout",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("builtin_settings", sa.JSON, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
    )
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        metadata.create_all(connection)
        previous = {"attendance": {"name": "Табель"}}
        connection.execute(
            layouts.insert(), {"id": 1, "builtin_settings": previous, "revision": 11}
        )
        with_operations(migration, Operations(MigrationContext.configure(connection))).upgrade()
        migrated = sa.Table("dashboard_layout", sa.MetaData(), autoload_with=connection)
        assert connection.execute(sa.select(migrated)).mappings().one() == {
            "id": 1,
            "builtin_settings": previous,
            "revision": 11,
            "summary_settings": {},
        }
        migration.downgrade()
        assert {
            column["name"] for column in sa.inspect(connection).get_columns("dashboard_layout")
        } == {
            "id",
            "builtin_settings",
            "revision",
        }
        assert connection.execute(sa.select(layouts.c.builtin_settings)).scalar_one() == previous
    engine.dispose()


def test_summary_settings_are_shared_within_organization_and_use_layout_revision(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="summary-settings@example.com")
    initial = client.get(LAYOUT).json()
    assert initial["summary_settings"] == {
        "title": "Общежития в одном ритме",
        "primary": "residents",
        "chart": "attendance",
        "movement_title": "Текучка",
        "movement": ["inflow", "outflow"],
        "show_reports": True,
        "show_charts": True,
    }
    assert (
        db_session.scalar(
            select(DashboardLayout).where(
                DashboardLayout.organization_id == owner.active_organization_id
            )
        )
        is None
    )
    settings = {
        "title": "  Северное   направление  ",
        "primary": "staffing",
        "chart": "outflow",
        "movement_title": "Движение",
        "movement": ["attendance", "turnover"],
        "show_reports": False,
        "show_charts": False,
    }
    payload = {"revision": 0, "order": DEFAULT_DASHBOARD_ORDER}
    invalid = client.put(
        LAYOUT,
        json={**payload, "summary_settings": {**settings, "movement": ["inflow", "inflow"]}},
    )
    assert invalid.status_code == 422
    saved = client.put(LAYOUT, json={**payload, "summary_settings": settings})
    assert saved.is_success, saved.text
    expected = {**settings, "title": "Северное направление"}
    assert saved.json()["summary_settings"] == expected
    assert saved.json()["revision"] == 1
    assert client.put(LAYOUT, json={**payload, "summary_settings": {}}).status_code == 409

    # Сохранение старой формой или из редактора нижнего блока оставляет верхнюю сводку.
    reordered = client.put(LAYOUT, json={**payload, "revision": 1, "hidden": ["reports"]})
    assert reordered.is_success, reordered.text
    assert reordered.json()["summary_settings"] == expected
    assert client.get(LAYOUT).json()["summary_settings"] == expected

    sign_in(client, db_session, email="summary-settings-other@example.com")
    assert client.get(LAYOUT).json() == initial
    assert login(client, owner.email).is_success
    assert client.get(LAYOUT).json() == reordered.json()


def _dorm(db: Session, owner: int, name: str, *, archived: bool = False) -> Dormitory:
    dorm = Dormitory(organization_id=owner, name=name, client_name="Клиент", is_archived=archived)
    db.add(dorm)
    db.flush()
    return dorm


def _add_staffing_report(
    db: Session,
    dormitory_id: int,
    name: str,
    numerator_values: dict[date, str],
    denominator_values: dict[date, str],
    attendance: int,
) -> None:
    rows = [
        ReportRow(dormitory_id=dormitory_id, name="На линии", position=1),
        ReportRow(dormitory_id=dormitory_id, name="В заявке", position=2),
        ReportRow(
            dormitory_id=dormitory_id,
            name=name,
            position=3,
            formula="=[На линии]/[В заявке]",
            display_percent=True,
        ),
        ReportRow(
            dormitory_id=dormitory_id,
            name="Выход",
            position=4,
            metric_key="attendance",
            formula=f"={attendance}",
        ),
    ]
    db.add_all(rows)
    db.flush()
    db.add_all(
        ReportCell(row_id=row.id, report_date=day, value=value)
        for row, values in zip(rows[:2], (numerator_values, denominator_values), strict=True)
        for day, value in values.items()
    )


def test_summary_values_group_movement_and_weight_staffing_across_active_dormitories(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(report_readiness, "today_moscow", lambda: THIRD)
    owner = sign_in(client, db_session, email="summary-values@example.com")
    foreign_owner = sign_in(client, db_session, email="summary-values-other@example.com")
    assert owner.active_organization_id is not None
    assert foreign_owner.active_organization_id is not None
    north = _dorm(db_session, owner.active_organization_id, "Северное")
    south = _dorm(db_session, owner.active_organization_id, "Южное")
    archive = _dorm(db_session, owner.active_organization_id, "Архивное", archived=True)
    foreign = _dorm(db_session, foreign_owner.active_organization_id, "Чужое")
    _add_staffing_report(
        db_session,
        north.id,
        "% Укомплектованности",
        {FIRST: "8", THIRD: "7"},
        {FIRST: "10", THIRD: "10"},
        11,
    )
    _add_staffing_report(
        db_session,
        south.id,
        "Уровень укомплектованности, %",
        {FIRST: "6", SECOND: "12"},
        {FIRST: "30", SECOND: "0"},
        19,
    )
    for dorm in (archive, foreign):
        _add_staffing_report(
            db_session, dorm.id, "Укомплектованность", {FIRST: "90"}, {FIRST: "100"}, 50
        )

    db_session.add_all(
        PersonnelInflow(dormitory_id=dorm.id, settlement_date=day)
        for dorm, day in (
            (north, FIRST),
            (south, FIRST),
            (south, THIRD),
            (south, FUTURE),
            (archive, FIRST),
            (foreign, FIRST),
        )
    )
    db_session.add(
        PersonnelInflow(dormitory_id=north.id, created_at=datetime(2026, 12, 2, tzinfo=UTC))
    )
    db_session.add_all(
        PersonnelOutflow(dormitory_id=dorm.id, departure_date=day)
        for dorm, day in ((north, SECOND), (south, SECOND), (archive, SECOND), (foreign, SECOND))
    )
    db_session.commit()
    assert login(client, owner.email).is_success
    response = client.get(PERIOD + f"&dormitory_id={north.id}")
    assert response.is_success, response.text
    result = response.json()
    summary = result["summary_metrics"]
    assert set(summary) == {"attendance", "residents", "turnover", "inflow", "outflow", "staffing"}
    assert summary["attendance"]["value"] == 30
    assert result["daily"][-1]["attendance"] == 11

    assert summary["inflow"] == {
        "value": 1,
        "display_percent": False,
        "daily": [
            {"date": "2026-12-01", "value": 2},
            {"date": "2026-12-02", "value": 0},
            {"date": "2026-12-03", "value": 1},
        ],
    }
    assert [point["value"] for point in summary["outflow"]["daily"]] == [0, 2, 0]
    assert summary["outflow"]["value"] == 0
    assert summary["staffing"]["display_percent"] is True
    assert [point["value"] for point in summary["staffing"]["daily"]] == [0.35, None, 0.7]
    assert summary["staffing"]["value"] == 0.7

    future = client.get("/api/dashboard?from=2026-12-04&to=2026-12-06").json()["summary_metrics"]
    assert all(series["value"] is None and series["daily"] == [] for series in future.values())
