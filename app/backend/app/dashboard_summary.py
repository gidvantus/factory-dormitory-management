"""Сводный отчёт: стабильные строки источников и отдельные значения по общежитиям."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import read_cache
from app.models.dormitory import Dormitory
from app.models.report import ReportRow
from app.models.user import User
from app.report_defaults import normalized_report_name as normalized_name
from app.report_formula import FormulaError, direct_ratio_references
from app.schemas.dashboard_block import (
    SummaryResult,
    SummaryTotal,
    SummaryValue,
    WidgetConfig,
    WidgetDefinition,
    WidgetPoint,
    WidgetResult,
)
from app.schemas.report import ReportRowResponse
from app.section_state import require_section
from app.sql_diagnostics import stage

type Ratio = tuple[Decimal, Decimal]


@dataclass(slots=True)
class CombinedValue:
    total: Decimal = Decimal(0)
    count: int = 0
    has_number: bool = False
    has_percent: bool = False
    numerator: Decimal = Decimal(0)
    denominator: Decimal = Decimal(0)
    ratio_count: int = 0

    def add(self, value: Decimal | None, percent: bool, ratio: Ratio | None) -> None:
        if value is None:
            return
        self.has_number |= not percent
        self.has_percent |= percent
        self.total += value
        self.count += 1
        if ratio is not None:
            self.numerator += ratio[0]
            self.denominator += ratio[1]
            self.ratio_count += 1

    @property
    def mixed(self) -> bool:
        return self.has_number and self.has_percent

    @property
    def display_percent(self) -> bool:
        return self.has_percent and not self.has_number

    def result(self) -> Decimal | None:
        if not self.count or self.mixed:
            return None
        if self.ratio_count == self.count:
            return self.numerator / self.denominator if self.denominator else None
        return self.total / self.count if self.display_percent else self.total


def _read_number(row: ReportRowResponse, day: str) -> tuple[Decimal | None, str | None]:
    if error := row.errors.get(day):
        return None, error
    raw = row.values.get(day)
    if raw is None or not raw.strip():
        return None, None
    try:
        value = Decimal(raw.replace(",", "."))
        if value.is_finite():
            return value, None
    except InvalidOperation:
        pass
    return None, "значение должно быть числом"


def _aggregate(values: list[Decimal | None], operation: str) -> Decimal | None:
    if operation == "last":
        return values[-1] if values else None
    available = [value for value in values if value is not None]
    if not available:
        return None
    total = sum(available, Decimal(0))
    return total / len(available) if operation == "average" else total


@dataclass(frozen=True, slots=True)
class RatioSource:
    numerator_id: int
    denominator_id: int
    daily: dict[str, Ratio]


def _ratio_operands(
    row: ReportRowResponse, by_name: dict[str, ReportRowResponse]
) -> tuple[ReportRowResponse, ReportRowResponse] | None:
    if not row.formula or "/" not in row.formula or row.link:
        return None
    try:
        references = direct_ratio_references(row.formula)
    except FormulaError:
        return None
    if references is None:
        return None
    numerator, denominator = (by_name.get(name) for name in references)
    if numerator is None or denominator is None:
        return None
    return numerator, denominator


def _ratios_and_errors(
    report_rows: list[ReportRowResponse],
    selected_ids: set[int],
    days: list[str],
    issues: dict[str, list[str]],
) -> tuple[dict[int, RatioSource], set[tuple[int, str]], set[tuple[int, str]]]:
    by_name = {row.name: row for row in report_rows}
    ratios: dict[int, RatioSource] = {}
    invalid_inputs: set[tuple[int, str]] = set()
    reported_divisions: set[tuple[int, str]] = set()
    for row in report_rows:
        operands = _ratio_operands(row, by_name)
        if operands is None:
            continue
        numerator, denominator = operands
        if row.id not in selected_ids and numerator.id not in selected_ids:
            continue
        pairs: dict[str, Ratio] = {}
        ratios[row.id] = RatioSource(numerator.id, denominator.id, pairs)
        for day in days:
            dividend, dividend_error = _read_number(numerator, day)
            divisor, divisor_error = _read_number(denominator, day)
            if dividend_error or divisor_error:
                continue
            if not divisor:
                reported_divisions.add((row.id, day))
                if dividend:
                    invalid_inputs.add((numerator.id, day))
                    reason = (
                        f"«{numerator.name}» задано при пустом или нулевом «{denominator.name}»"
                    )
                    issues[reason].append(day)
            elif dividend is not None:
                pairs[day] = dividend, divisor
    return ratios, invalid_inputs, reported_divisions


def _summary_cell(
    row: ReportRowResponse,
    day: str,
    ratio_source: RatioSource | None,
    invalid_inputs: set[tuple[int, str]],
) -> tuple[Decimal | None, str | None, Ratio | None]:
    value, error = _read_number(row, day)
    ratio = None
    if ratio_source is not None:
        ratio = ratio_source.daily.get(day)
        if (
            ratio is None
            or (ratio_source.numerator_id, day) in invalid_inputs
            or (ratio_source.denominator_id, day) in invalid_inputs
        ):
            value = None
    if (row.id, day) in invalid_inputs:
        value = None
    return value, error, ratio


def add_report_summary_values(
    report_rows: list[ReportRowResponse],
    selected: dict[str, ReportRowResponse],
    days: list[str],
    totals: dict[str, list[CombinedValue]],
) -> None:
    if not selected:
        return
    ratios, invalid_inputs, _ = _ratios_and_errors(
        report_rows, {row.id for row in selected.values()}, days, defaultdict(list)
    )
    for key, row in selected.items():
        ratio_source = ratios.get(row.id)
        for day, total in zip(days, totals[key], strict=True):
            value, _, ratio = _summary_cell(row, day, ratio_source, invalid_inputs)
            total.add(value, row.shows_percent(day), ratio)


def add_staffing_values(
    report_rows: list[ReportRowResponse], days: list[str], totals: list[CombinedValue]
) -> None:
    names = {"укомплектованность", "укомплектованности"}
    qualifiers = {"процент", "процентов", "уровень", "итого", "общая"}
    candidates = []
    preferred = []
    for row in report_rows:
        if not (row.display_percent or row.percent_dates):
            continue
        words = set(re.findall(r"[^\W_]+", row.name.casefold()))
        if words & names:
            candidates.append(row)
            if words - qualifiers <= names:
                preferred.append(row)
    matches = preferred or candidates
    if len(matches) != 1:
        return

    source = matches[0]
    operands = _ratio_operands(source, {row.name: row for row in report_rows})
    for day, total in zip(days, totals, strict=True):
        if not source.shows_percent(day):
            continue
        value, _ = _read_number(source, day)
        if value is None:
            continue
        ratio = None
        if operands is not None:
            numerator, _ = _read_number(operands[0], day)
            denominator, _ = _read_number(operands[1], day)
            if numerator is None or not denominator:
                continue
            ratio = numerator, denominator
        total.add(value, True, ratio)


def validate_summary(db: Session, config: WidgetConfig, organization_id: int) -> None:
    summary = config.summary
    assert summary is not None
    ids = set(summary.dormitory_ids) | set(config.excluded_dormitory_ids)
    for metric in summary.metrics:
        for source in metric.sources:
            ids.add(source.dormitory_id)
            row = db.get(ReportRow, source.row_id)
            if row is None or row.dormitory_id != source.dormitory_id:
                raise HTTPException(422, "Строка показателя отсутствует в выбранном общежитии")
    owned = set(
        db.scalars(select(Dormitory.id).where(Dormitory.organization_id == organization_id))
    )
    if not ids <= owned:
        raise HTTPException(404, "Общежитие не найдено")


def calculate_summary(
    db: Session,
    user: User,
    block: WidgetDefinition,
    dormitories: list[Dormitory],
    start: date,
    end: date,
) -> WidgetResult:
    """Сводный блок в целом: период, строки источников и сборка результата."""
    with stage("widget_summary"):
        return _calculate_summary(db, user, block, dormitories, start, end)


def _calculate_summary(
    db: Session,
    user: User,
    block: WidgetDefinition,
    dormitories: list[Dormitory],
    start: date,
    end: date,
) -> WidgetResult:
    config = block.config
    summary = config.summary
    assert summary is not None
    days = [start + timedelta(days=index) for index in range((end - start).days + 1)]
    iso_days = [day.isoformat() for day in days]
    day_labels = {day.isoformat(): day.strftime("%d.%m.%Y") for day in days}
    rows: list[SummaryValue] = []
    errors: list[str] = []
    totals: list[SummaryTotal] = []
    expandable = summary.view == "expandable"
    daily_totals = (
        {metric.name: [CombinedValue() for _ in days] for metric in summary.metrics}
        if expandable
        else {}
    )
    included = [
        dorm
        for dorm in dormitories
        if not dorm.is_archived
        and dorm.id not in config.excluded_dormitory_ids
        and (config.all_dormitories or dorm.id in summary.dormitory_ids)
    ]
    client_counts = Counter(dorm.client_name for dorm in included)
    for dorm in included:
        issue_label = dorm.name
        if dorm.client_name and dorm.client_name != dorm.name:
            issue_label = f"{dorm.client_name} ({dorm.name})"
        report = None
        try:
            require_section(db, dorm.id, "report")
            # Ключ кэша включает период, поэтому сводный блок читает свой
            # период и не делит его со снимком обычных блоков.
            report = read_cache.report(db, dorm.id, dorm, start, end)
        except HTTPException:
            errors.append(f"{issue_label}: общий отчёт недоступен")
        label = dorm.name
        if summary.label == "client":
            label = dorm.client_name or "Без клиента"
            if client_counts[dorm.client_name] > 1:
                label = f"{label} ({dorm.name})"
        report_rows = report.rows if report else []
        by_id = {row.id: row for row in report_rows}
        by_name: dict[str, list[ReportRowResponse]] = defaultdict(list)
        for row in report_rows:
            by_name[normalized_name(row.name)].append(row)
        selected: dict[str, ReportRowResponse] = {}
        for metric in summary.metrics:
            explicit = next(
                (source for source in metric.sources if source.dormitory_id == dorm.id), None
            )
            if explicit:
                source_row = by_id.get(explicit.row_id)
            else:
                candidates = by_name.get(normalized_name(metric.name), [])
                source_row = candidates[0] if len(candidates) == 1 else None
            if source_row is not None:
                selected[metric.name] = source_row
            elif report is not None:
                errors.append(
                    f"{issue_label}: показатель «{metric.name}» отсутствует или неоднозначен"
                )
        issues: dict[str, list[str]] = defaultdict(list)
        ratios, invalid_inputs, reported_divisions = _ratios_and_errors(
            report_rows, {row.id for row in selected.values()}, iso_days, issues
        )
        for metric in summary.metrics:
            source_row = selected.get(metric.name)
            percent_days: list[date] = []
            values: list[Decimal | None] = []
            combined_days = daily_totals.get(metric.name)
            if source_row is None:
                values = [None] * len(days)
            else:
                ratio_source = ratios.get(source_row.id)
                for index, iso_day in enumerate(iso_days):
                    value, error, ratio = _summary_cell(
                        source_row, iso_day, ratio_source, invalid_inputs
                    )
                    key = (source_row.id, iso_day)
                    if (
                        error
                        and iso_day not in source_row._empty_division_dates
                        and key not in reported_divisions
                    ):
                        issues[f"«{metric.name}» — {error}"].append(iso_day)
                    percent = source_row.shows_percent(iso_day)
                    if percent:
                        percent_days.append(days[index])
                    values.append(value)
                    if combined_days is not None:
                        combined_days[index].add(value, percent, ratio)
            total = _aggregate(values, metric.aggregate)
            display_percent = (
                end in percent_days
                if metric.aggregate == "last"
                else len(percent_days) == len(days)
            )
            rows.append(
                SummaryValue(
                    dormitory_id=dorm.id,
                    label=label,
                    metric=metric.name,
                    row_name=source_row.name if source_row else None,
                    aggregate=metric.aggregate,
                    value=float(total) if total is not None else None,
                    display_percent=display_percent,
                    percent_dates=percent_days if len(percent_days) < len(days) else [],
                    daily=[
                        WidgetPoint(date=day, value=float(value) if value is not None else None)
                        for day, value in zip(days, values, strict=True)
                    ],
                )
            )
        for reason, issue_days in issues.items():
            dates = ", ".join(day_labels[day] for day in sorted(set(issue_days)))
            errors.append(f"{issue_label}: {reason} ({dates})")
    if not included:
        errors.append("Нет выбранных действующих общежитий")
    if expandable:
        for metric in summary.metrics:
            combined_days = daily_totals[metric.name]
            period_days = combined_days[-1:] if metric.aggregate == "last" else combined_days
            has_percent = any(day.has_percent for day in period_days)
            has_number = any(day.has_number for day in period_days)
            mixed = has_percent and has_number
            if mixed:
                errors.append(f"«{metric.name}» — в общем итоге смешаны числа и проценты")
            daily_values = [day.result() for day in combined_days]
            total = None if mixed else _aggregate(daily_values, metric.aggregate)
            totals.append(
                SummaryTotal(
                    metric=metric.name,
                    aggregate=metric.aggregate,
                    value=float(total) if total is not None else None,
                    display_percent=has_percent and not has_number,
                    daily=[
                        WidgetPoint(date=day, value=float(value) if value is not None else None)
                        for day, value in zip(days, daily_values, strict=True)
                    ],
                    percent_dates=[
                        day
                        for day, combined in zip(days, combined_days, strict=True)
                        if combined.display_percent
                    ],
                )
            )
    return WidgetResult(
        id=block.id,
        value=None,
        items=[],
        errors=errors,
        summary=SummaryResult(dates=days, rows=rows, totals=totals),
    )
