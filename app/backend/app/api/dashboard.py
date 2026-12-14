"""Сводные показатели действующих общежитий организации из общего отчёта."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, literal, select, union_all
from sqlalchemy.orm import Session

from app import read_cache
from app import report_readiness as readiness
from app.access import SUBSCRIBED_USER_RESPONSES, SubscribedUser, scoped_dormitories
from app.api.organization import Membership
from app.api.reports import read_report
from app.dashboard_blocks import calculate_widget, layout_response
from app.dashboard_summary import CombinedValue, add_staffing_values
from app.dashboard_summary_sources import (
    selected_summary_reports,
    summary_report_metrics,
    visible_summary_report,
)
from app.db import get_db
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.report_defaults import REPORT_METRIC_NAMES, ReportMetric
from app.schemas.dashboard import (
    DashboardBreakdown,
    DashboardBreakdownItem,
    DashboardClient,
    DashboardDay,
    DashboardDormitory,
    DashboardResponse,
    DashboardSummarySeries,
    DashboardTotals,
)
from app.schemas.dashboard_block import DashboardSummaryMetric, WidgetPoint
from app.schemas.report import ReportResponse, ReportRowResponse
from app.schemas.report_readiness import ReportReadinessResponse
from app.sql_diagnostics import stage

router = APIRouter(prefix="/dashboard", tags=["dashboard"], responses={**SUBSCRIBED_USER_RESPONSES})
DbSession = Annotated[Session, Depends(get_db)]
ATTENDANCE: ReportMetric = "attendance"
RESIDENTS: ReportMetric = "residents"
TURNOVER: ReportMetric = "turnover"


def sum_complete(values: list[Decimal | None]) -> float | None:
    """Не выдавать частичную сумму, если в одном из отчётов ошибка формулы."""
    if not values or any(value is None for value in values):
        return None
    return float(sum((value for value in values if value is not None), Decimal(0)))


def metric(row: ReportRowResponse | None, day: date) -> Decimal | None:
    if row is None:
        return None
    text = row.values.get(day.isoformat())
    return Decimal(text) if text is not None and day.isoformat() not in row.errors else None


def as_float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _dashboard_days(
    values: dict[date, dict[ReportMetric, list[Decimal | None]]],
) -> list[DashboardDay]:
    return [
        DashboardDay(
            date=day,
            attendance=sum_complete(points[ATTENDANCE]),
            residents=sum_complete(points[RESIDENTS]),
            turnover=sum_complete(points[TURNOVER]),
        )
        for day, points in values.items()
    ]


def _movement_counts(
    db: Session, dormitory_ids: list[int], start: date, end: date | None
) -> dict[str, dict[date, int]]:
    counts: dict[str, dict[date, int]] = {"inflow": {}, "outflow": {}}
    if end is None or not dormitory_ids:
        return counts
    arrivals = PersonnelInflow.settlement_date
    departures = PersonnelOutflow.departure_date
    query = union_all(
        select(literal("inflow"), arrivals, func.count())
        .where(PersonnelInflow.dormitory_id.in_(dormitory_ids), arrivals.between(start, end))
        .group_by(arrivals),
        select(literal("outflow"), departures, func.count())
        .where(PersonnelOutflow.dormitory_id.in_(dormitory_ids), departures.between(start, end))
        .group_by(departures),
    )
    for kind, day, count in db.execute(query):
        assert day is not None
        counts[kind][day] = count
    return counts


def _summary_series(
    days: list[date], values: list[float | None], display_percent: bool = False
) -> DashboardSummarySeries:
    return DashboardSummarySeries(
        value=values[-1] if values else None,
        display_percent=display_percent,
        daily=[WidgetPoint(date=day, value=value) for day, value in zip(days, values, strict=True)],
    )


@router.get("/breakdowns/{metric_key}", response_model=DashboardBreakdown)
def read_breakdown(
    metric_key: ReportMetric,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    aggregate: Literal["last", "average", "sum"] = "last",
) -> DashboardBreakdown:
    if from_date > to_date or (to_date - from_date).days > 365:
        raise HTTPException(422, "Выберите период не длиннее года")
    end = min(to_date, readiness.today_moscow())
    if end < from_date:
        return DashboardBreakdown(to_date=None, items=[])
    start = end if aggregate == "last" else from_date
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    items = []
    clients: dict[str, list[Decimal | None]] = defaultdict(list)
    numeric_clients: set[str] = set()
    for dorm in scoped_dormitories(db, membership.organization_id):
        if dorm.is_archived:
            continue
        report = read_report(dorm.id, user, db, start, end, dorm)
        row = next((row for row in report.rows if row.metric_key == metric_key), None)
        display_percent = row is not None and row.display_percent
        values = [metric(row, day) for day in days]
        value = None
        if all(day_value is not None for day_value in values):
            value = sum((day_value for day_value in values if day_value is not None), Decimal(0))
            if aggregate == "average":
                value /= len(days)
        if metric_key == ATTENDANCE:
            clients[dorm.client_name].append(value)
            if not display_percent:
                numeric_clients.add(dorm.client_name)
        else:
            items.append(
                DashboardBreakdownItem(
                    id=str(dorm.id),
                    label=dorm.name,
                    value=as_float(value),
                    display_percent=display_percent,
                )
            )
    items.extend(
        DashboardBreakdownItem(
            id=name,
            label=name,
            value=sum_complete(values),
            display_percent=name not in numeric_clients,
        )
        for name, values in clients.items()
    )
    return DashboardBreakdown(to_date=end, items=items)


@router.get("", response_model=DashboardResponse, summary="Обзор по действующим общежитиям")
def read_dashboard(
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    dormitory_id: Annotated[int | None, Query(ge=1)] = None,
) -> DashboardResponse:
    if from_date > to_date or (to_date - from_date).days > 365:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Выберите период не длиннее года")

    today = readiness.today_moscow()
    with stage("readiness"):
        report_statuses = readiness.readiness_for_day(db, today)
    snapshot_date = min(to_date, today) if from_date <= today else None
    days = (
        [
            from_date + timedelta(days=offset)
            for offset in range((min(to_date, today) - from_date).days + 1)
        ]
        if snapshot_date is not None
        else []
    )
    by_day: dict[date, dict[ReportMetric, list[Decimal | None]]] = {
        day: {key: [] for key in REPORT_METRIC_NAMES} for day in days
    }
    chart_by_day: dict[date, dict[ReportMetric, list[Decimal | None]]] = (
        by_day
        if dormitory_id is None
        else {day: {key: [] for key in REPORT_METRIC_NAMES} for day in days}
    )
    by_client: dict[str, list[Decimal | None]] = defaultdict(list)
    numeric_clients: set[str] = set()
    dormitory_results: list[DashboardDormitory] = []
    dormitories = [
        item for item in scoped_dormitories(db, membership.organization_id) if not item.is_archived
    ]
    percent_metrics = set(REPORT_METRIC_NAMES) if dormitories else set()
    chart_percent_metrics = percent_metrics.copy()
    iso_days = [day.isoformat() for day in days]
    staffing = [CombinedValue() for _ in days]

    # Раскладка нужна раньше отчётов: только сводный блок читает период до
    # `to_date`, остальным достаточно снимка. Широкий отчёт считается один раз
    # и только когда он действительно нужен сводке (#281).
    with stage("layout"):
        layout = layout_response(db, membership.organization_id)
    report_sources = selected_summary_reports(layout.summary_settings)
    summary_report_inputs: dict[int, ReportResponse] = {}
    visible_blocks = [block for block in layout.blocks if f"custom:{block.id}" not in layout.hidden]
    needs_wide_report = any(block.config.display == "summary" for block in visible_blocks)
    report_end = to_date if needs_wide_report else snapshot_date

    # Чтения идут через кэш запроса: блоки читают те же отчёты, таблицы и
    # размещение, и без кэша один дашборд набирает сотни одинаковых SQL (#242).
    with stage("reports"):
        if dormitory_id is not None and not any(item.id == dormitory_id for item in dormitories):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Общежитие не найдено")
        # Строки отчёта читаются одним запросом на все общежития: иначе каждая
        # итерация ниже — отдельный `get_rows`, и его тайминг попадает в
        # `slow_sql` отдельной строкой (#283).
        dormitory_ids = [item.id for item in dormitories]
        read_cache.set_dormitory_scope(db, dormitory_ids)
        read_cache.prefetch_report_rows(db, dormitory_ids)
        for dormitory in dormitories:
            # Один отчёт на общежитие за запрос. Снимок на `snapshot_date`
            # читается из того же отчёта: `read_cache.report` отдаёт
            # покрывающий отчёт без повторного расчёта формул.
            report = (
                read_cache.report(db, dormitory.id, dormitory, from_date, report_end)
                if report_end is not None
                else None
            )
            rows = {row.metric_key: row for row in report.rows if row.metric_key} if report else {}
            if report is not None and days:
                add_staffing_values(report.rows, iso_days, staffing)
                if report_sources and visible_summary_report(membership, dormitory):
                    summary_report_inputs[dormitory.id] = report
            dorm_percents = {name for name, row in rows.items() if row.display_percent}
            percent_metrics.intersection_update(dorm_percents)
            if dormitory_id is None or dormitory.id == dormitory_id:
                chart_percent_metrics.intersection_update(dorm_percents)
            if ATTENDANCE not in dorm_percents:
                numeric_clients.add(dormitory.client_name)

            for day in days:
                for name in REPORT_METRIC_NAMES:
                    value = metric(rows.get(name), day)
                    by_day[day][name].append(value)
                    if dormitory.id == dormitory_id:
                        chart_by_day[day][name].append(value)

            snapshot = {
                name: metric(rows.get(name), snapshot_date) if snapshot_date else None
                for name in REPORT_METRIC_NAMES
            }
            by_client[dormitory.client_name].append(snapshot[ATTENDANCE])
            dormitory_results.append(
                DashboardDormitory(
                    id=str(dormitory.id),
                    name=dormitory.name,
                    is_archived=dormitory.is_archived,
                    report_readiness=report_statuses.get(
                        dormitory.id, ReportReadinessResponse(report_date=today, is_ready=False)
                    ),
                    residents=as_float(snapshot[RESIDENTS]),
                    attendance=as_float(snapshot[ATTENDANCE]),
                    turnover=as_float(snapshot[TURNOVER]),
                    percent_metrics=sorted(dorm_percents),
                )
            )

    organization_daily = _dashboard_days(by_day)
    daily = organization_daily if dormitory_id is None else _dashboard_days(chart_by_day)
    snapshot_totals = organization_daily[-1] if organization_daily else None
    with stage("movement"):
        counts = _movement_counts(db, dormitory_ids, from_date, snapshot_date)
    summary_metrics: dict[DashboardSummaryMetric, DashboardSummarySeries] = {
        key: _summary_series(
            days, [getattr(row, key) for row in organization_daily], key in percent_metrics
        )
        for key in REPORT_METRIC_NAMES
    }
    summary_metrics["inflow"] = _summary_series(
        days, [counts["inflow"].get(day, 0) for day in days]
    )
    summary_metrics["outflow"] = _summary_series(
        days, [counts["outflow"].get(day, 0) for day in days]
    )
    summary_metrics["staffing"] = _summary_series(
        days, [as_float(total.result()) for total in staffing], display_percent=True
    )
    with stage("widgets"):
        # Параметр `reports` в `calculate_widget` остался ради сигнатуры, но
        # чтения внутри блока идут через `read_cache`: его ключ включает период,
        # поэтому локальный кэш снимка больше не нужен.
        widgets = [
            calculate_widget(
                db,
                _user,
                block,
                dormitories,
                from_date,
                to_date
                if block.config.source_kind == "arrival_plan" or block.config.display == "summary"
                else snapshot_date,
                {},
            )
            for block in visible_blocks
        ]
    return DashboardResponse(
        layout=layout,
        widgets=widgets,
        report_date=today,
        snapshot_date=snapshot_date,
        percent_metrics=sorted(percent_metrics),
        chart_percent_metrics=sorted(chart_percent_metrics),
        totals=DashboardTotals(
            attendance=snapshot_totals.attendance if snapshot_totals else None,
            residents=snapshot_totals.residents if snapshot_totals else None,
        ),
        dormitories=dormitory_results,
        clients=[
            DashboardClient(
                name=name,
                attendance=sum_complete(values),
                display_percent=name not in numeric_clients,
            )
            for name, values in by_client.items()
        ],
        daily=daily,
        summary_metrics=summary_metrics,
        summary_report_metrics=summary_report_metrics(report_sources, days, summary_report_inputs),
    )
