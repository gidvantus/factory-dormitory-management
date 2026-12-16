import { api } from '../../api/client';
import type { DailyReportReadiness } from '../../api/client';
import type {
  BuiltinMetric,
  DashboardLayout,
  DashboardSummaryMetric,
  DashboardSummaryReportMetrics,
  DashboardSummarySeries,
  WidgetResult,
} from '../../api/dashboardBlocks';
import { formatPercent } from '../../components/formatPercent';
import { formatWholeNumber } from '../../components/formatWholeNumber';
import type { DateRange } from './dates';

export type Metric = BuiltinMetric;

export interface DailyMetrics {
  /** Календарный день YYYY-MM-DD; одна запись на день по всем общежитиям. */
  date: string;
  attendance: number | null;
  residents: number | null;
  /** Значение строки «Текучка Итого» за день. */
  turnover: number | null;
}

export interface DormitoryMetrics {
  report_readiness?: DailyReportReadiness;
  id: string;
  name: string;
  is_archived?: boolean;
  residents: number | null;
  attendance: number | null;
  /** Значение строки «Текучка Итого» на дату среза. */
  turnover: number | null;
  vacancies: number | null;
  percent_metrics?: Metric[];
}

export interface DashboardData {
  layout?: DashboardLayout;
  widgets?: WidgetResult[];
  reportDate?: string;
  /** Дата среза численности и выхода; null, если среза ещё нет. */
  snapshotDate: string | null;
  percentMetrics?: Metric[];
  chartPercentMetrics?: Metric[];
  summaryMetrics?: Partial<Record<DashboardSummaryMetric, DashboardSummarySeries>>;
  summaryReportMetrics?: DashboardSummaryReportMetrics;
  totals: { attendance: number | null; residents: number | null };
  dormitories: DormitoryMetrics[];
  clients: { name: string; attendance: number | null; display_percent?: boolean }[];
  daily: DailyMetrics[];
}

export type DashboardLoader = (
  range: DateRange,
  signal: AbortSignal,
  dormitoryId?: string | null,
) => Promise<DashboardData>;

export const EMPTY_DASHBOARD: DashboardData = {
  snapshotDate: null,
  totals: { attendance: null, residents: null },
  dormitories: [],
  clients: [],
  daily: [],
};

export const loadDashboard: DashboardLoader = async (range, signal, dormitoryId) => {
  const response = await api.dashboard(range.from, range.to, signal, dormitoryId);
  return {
    layout: response.layout,
    widgets: response.widgets,
    reportDate: response.report_date,
    snapshotDate: response.snapshot_date,
    percentMetrics: response.percent_metrics,
    chartPercentMetrics: response.chart_percent_metrics,
    summaryMetrics: response.summary_metrics,
    summaryReportMetrics: response.summary_report_metrics,
    totals: response.totals,
    dormitories: response.dormitories,
    clients: response.clients,
    daily: response.daily,
  };
};

export const METRICS: { key: Metric; label: string; color: string }[] = [
  { key: 'attendance', label: 'Выход', color: '#427caf' },
  { key: 'residents', label: 'Проживающие', color: '#2d8069' },
  { key: 'turnover', label: 'Текучка', color: '#9b6544' },
];

export function formatCount(value: number | null, displayPercent = false, grouped = true): string {
  if (value === null) return '—';
  return displayPercent ? formatPercent(value, grouped) : formatWholeNumber(value, grouped);
}

export function showsPercentOnDate(
  source: Pick<WidgetResult, 'display_percent' | 'percent_dates'>,
  date: string,
): boolean {
  return source.percent_dates?.length
    ? source.percent_dates.includes(date)
    : !!source.display_percent;
}
