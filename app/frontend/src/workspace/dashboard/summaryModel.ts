import { DASHBOARD_SUMMARY_METRICS } from '../../api/dashboardBlocks';
import type {
  DashboardSummaryReportSource,
  DashboardSummarySettings,
  DashboardSummarySource,
} from '../../api/dashboardBlocks';

export const normalizeMetric = (name: string): string =>
  name.toLocaleLowerCase('ru').replaceAll('ё', 'е').trim().replace(/\s+/g, ' ');

export function summarySourceKey(source: DashboardSummarySource): string {
  return typeof source === 'string' ? source : `report:${normalizeMetric(source.name)}`;
}

export function summarySourceLabel(source: DashboardSummarySource): string {
  return typeof source === 'string' ? DASHBOARD_SUMMARY_METRICS[source] : source.name;
}

export function selectedSummaryReportSources(
  settings: DashboardSummarySettings,
): DashboardSummaryReportSource[] {
  const sources = new Map<string, DashboardSummaryReportSource>();
  for (const source of [settings.primary, settings.chart, ...settings.movement]) {
    if (typeof source !== 'string') sources.set(summarySourceKey(source), source);
  }
  return [...sources.values()];
}

export const SUMMARY_AGGREGATES = {
  sum: 'Сумма за период',
  average: 'Среднее за день',
  last: 'На последнюю дату',
};
