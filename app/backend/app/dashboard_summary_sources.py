"""Каталог и расчёт строк общего отчёта, выбранных в верхней сводке обзора."""

from collections import Counter, defaultdict
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import read_cache
from app.dashboard_summary import CombinedValue, add_report_summary_values
from app.dormitory_curator import curator_scope_blocks
from app.models.dormitory import Dormitory
from app.models.organization import OrganizationMember
from app.models.report import ReportRow
from app.report_defaults import normalized_report_name
from app.schemas.dashboard import (
    DashboardSummaryMixedReportSeries,
    DashboardSummaryReportSeries,
    DashboardSummarySeries,
)
from app.schemas.dashboard_block import (
    SUMMARY_REPORT_SOURCE_LIMIT,
    DashboardSummaryReportSource,
    DashboardSummarySettings,
    ReportWidgetSource,
    WidgetPoint,
)
from app.schemas.report import ReportResponse, ReportRowResponse
from app.section_state import section_ancestors, section_status


def visible_summary_report(membership: OrganizationMember, dorm: Dormitory) -> bool:
    return (
        not dorm.is_archived
        and not curator_scope_blocks(membership, dorm)
        and all(section_status(dorm, key) != "deleted" for key in section_ancestors(dorm, "report"))
    )


def selected_summary_reports(
    settings: DashboardSummarySettings,
) -> list[DashboardSummaryReportSource]:
    return [
        source
        for source in (settings.primary, settings.chart, *settings.movement)
        if isinstance(source, DashboardSummaryReportSource)
    ]


def summary_report_catalog(
    db: Session, membership: OrganizationMember, dormitories: list[Dormitory]
) -> list[DashboardSummaryReportSource]:
    eligible = [dorm.id for dorm in dormitories if visible_summary_report(membership, dorm)]
    read_cache.prefetch_report_rows(db, eligible)
    groups: dict[str, DashboardSummaryReportSource] = {}
    for dormitory_id in eligible:
        local_groups: dict[str, list[ReportRow]] = defaultdict(list)
        for row in read_cache.report_rows(db, dormitory_id):
            if name := normalized_report_name(row.name):
                local_groups[name].append(row)
        for key, rows in local_groups.items():
            if len(rows) == 1:
                row = rows[0]
                if key not in groups:
                    groups[key] = DashboardSummaryReportSource(kind="report", name=row.name)
                if len(groups[key].sources) < SUMMARY_REPORT_SOURCE_LIMIT:
                    groups[key].sources.append(
                        ReportWidgetSource(kind="report", dormitory_id=dormitory_id, row_id=row.id)
                    )
    return [groups[key] for key in sorted(groups)]


def _merge_anchors(sources: list[DashboardSummaryReportSource]) -> dict[str, dict[int, int]]:
    by_key: dict[str, dict[int, int]] = {}
    for group in sources:
        anchors = by_key.setdefault(group.key, {})
        for source in group.sources:
            saved = anchors.setdefault(source.dormitory_id, source.row_id)
            if saved != source.row_id:
                raise HTTPException(422, "Выберите одну строку показателя на общежитие")
    return by_key


def validate_summary_report_sources(
    db: Session,
    membership: OrganizationMember,
    dormitories: list[Dormitory],
    sources: list[DashboardSummaryReportSource],
    stored: DashboardSummarySettings,
) -> None:
    anchors = _merge_anchors(sources)
    previous = {
        (group.key, source.dormitory_id, source.row_id)
        for group in selected_summary_reports(stored)
        for source in group.sources
    }
    owned = {dorm.id: dorm for dorm in dormitories}
    referenced_ids = {dormitory_id for group in anchors.values() for dormitory_id in group}
    if not referenced_ids:
        return
    external_ids = referenced_ids - owned.keys()
    # Удалённое общежитие можно оставить в прежней раскладке. Принадлежащий
    # другой организации ID нельзя сохранить, даже если он уже встречался.
    existing_external = (
        set(db.scalars(select(Dormitory.id).where(Dormitory.id.in_(external_ids))))
        if external_ids
        else set()
    )
    if existing_external:
        raise HTTPException(404, "Общежитие не найдено")
    lookup_ids = referenced_ids & owned.keys()
    read_cache.prefetch_report_rows(db, lookup_ids)
    lookups = {}
    for dormitory_id in lookup_ids:
        report_rows = read_cache.report_rows(db, dormitory_id)
        lookups[dormitory_id] = (
            {row.id: normalized_report_name(row.name) for row in report_rows},
            Counter(normalized_report_name(row.name) for row in report_rows),
        )
    for key, group in anchors.items():
        expected = key.removeprefix("report:")
        for dormitory_id, row_id in group.items():
            if (key, dormitory_id, row_id) in previous:
                continue
            dorm = owned.get(dormitory_id)
            if dorm is None or not visible_summary_report(membership, dorm):
                raise HTTPException(404, "Общежитие не найдено")
            names, counts = lookups[dormitory_id]
            if names.get(row_id) != expected or counts[expected] != 1:
                raise HTTPException(422, "Строка показателя отсутствует или неоднозначна")


def summary_report_metrics(
    sources: list[DashboardSummaryReportSource],
    days: list[date],
    reports: dict[int, ReportResponse],
) -> dict[str, DashboardSummaryReportSeries]:
    if not sources:
        return {}
    anchors = _merge_anchors(sources)
    totals = {key: [CombinedValue() for _ in days] for key in anchors}
    iso_days = [day.isoformat() for day in days]
    for dormitory_id, report in reports.items():
        by_id = {row.id: row for row in report.rows}
        by_name: dict[str, list[ReportRowResponse]] = defaultdict(list)
        for row in report.rows:
            by_name[normalized_report_name(row.name)].append(row)
        selected: dict[str, ReportRowResponse] = {}
        for key, group in anchors.items():
            row_id = group.get(dormitory_id)
            if row_id is not None:
                source_row = by_id.get(row_id)
            else:
                candidates = by_name.get(key.removeprefix("report:"), [])
                source_row = candidates[0] if len(candidates) == 1 else None
            if source_row is not None:
                selected[key] = source_row
        add_report_summary_values(report.rows, selected, iso_days, totals)

    result: dict[str, DashboardSummaryReportSeries] = {}
    for key, combined in totals.items():
        points: list[WidgetPoint] = []
        percent_dates: list[date] = []
        has_number = False
        for day, point in zip(days, combined, strict=True):
            value = point.result()
            if value is not None:
                if point.display_percent:
                    percent_dates.append(day)
                else:
                    has_number = True
            points.append(WidgetPoint(date=day, value=float(value) if value is not None else None))
        last = points[-1] if points else None
        display_percent = (
            combined[-1].display_percent
            if last and last.value is not None
            else bool(percent_dates) and not has_number
        )
        if percent_dates and has_number:
            result[key] = DashboardSummaryMixedReportSeries(
                value=last.value if last else None,
                display_percent=display_percent,
                daily=points,
                percent_dates=percent_dates,
            )
        else:
            result[key] = DashboardSummarySeries(
                value=last.value if last else None,
                display_percent=display_percent,
                daily=points,
            )
    return result
