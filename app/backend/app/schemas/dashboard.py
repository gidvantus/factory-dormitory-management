"""Показатели обзора, рассчитанные из обязательных строк отчётов."""

from datetime import date

from pydantic import BaseModel, Field

from app.report_defaults import ReportMetric
from app.schemas.dashboard_block import (
    DashboardSummaryMetric,
    LayoutResponse,
    WidgetPoint,
    WidgetResult,
)
from app.schemas.report_readiness import ReportReadinessResponse


class DashboardTotals(BaseModel):
    attendance: float | None
    residents: float | None


class DashboardDormitory(BaseModel):
    id: str
    name: str
    is_archived: bool = False
    residents: float | None
    attendance: float | None
    turnover: float | None
    vacancies: float | None = None
    report_readiness: ReportReadinessResponse
    percent_metrics: list[ReportMetric] = Field(default_factory=list)


class DashboardClient(BaseModel):
    name: str
    attendance: float | None
    display_percent: bool = False


class DashboardDay(BaseModel):
    date: date
    attendance: float | None
    residents: float | None
    turnover: float | None


class DashboardBreakdownItem(BaseModel):
    id: str
    label: str
    value: float | None
    display_percent: bool = False


class DashboardBreakdown(BaseModel):
    to_date: date | None
    items: list[DashboardBreakdownItem]


class DashboardSummarySeries(BaseModel):
    value: float | None
    display_percent: bool
    daily: list[WidgetPoint]


class DashboardSummaryMixedReportSeries(DashboardSummarySeries):
    percent_dates: list[date]


DashboardSummaryReportSeries = DashboardSummaryMixedReportSeries | DashboardSummarySeries


class DashboardResponse(BaseModel):
    layout: LayoutResponse
    widgets: list[WidgetResult]
    report_date: date
    snapshot_date: date | None
    percent_metrics: list[ReportMetric] = Field(default_factory=list)
    chart_percent_metrics: list[ReportMetric] = Field(default_factory=list)
    totals: DashboardTotals
    dormitories: list[DashboardDormitory]
    clients: list[DashboardClient]
    daily: list[DashboardDay]
    summary_metrics: dict[DashboardSummaryMetric, DashboardSummarySeries]
    summary_report_metrics: dict[str, DashboardSummaryReportSeries] = Field(default_factory=dict)
