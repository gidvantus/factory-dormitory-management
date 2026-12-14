import type { CellValue, PlaceMetric, TableColumn, TableKey } from './client';
import type { TableColor } from '../components/workingTableModel';

export interface WidgetFilter {
  column_id: number;
  operator: 'equals' | 'not_empty';
  value: CellValue;
}
export type WidgetSource =
  | { kind: 'report'; dormitory_id: number; row_id: number }
  | { kind: 'places'; dormitory_id: number; metric: PlaceMetric; hostel_id: number | null }
  | { kind: 'arrival_plan'; dormitory_id: number }
  | {
      kind: 'table';
      dormitory_id: number;
      table_key: TableKey;
      value_column_id: number | null;
      date_column_id: number | null;
      group_column_id: number | null;
      filter: WidgetFilter | null;
    };
export interface SummaryMetric {
  name: string;
  aggregate: 'sum' | 'average' | 'last';
  color?: TableColor | null;
  sources: Extract<WidgetSource, { kind: 'report' }>[];
}
export interface SummaryConfig {
  view: 'totals' | 'daily' | 'expandable';
  label: 'dormitory' | 'client';
  dormitory_ids: number[];
  metrics: SummaryMetric[];
}
export interface WidgetConfig {
  name: string;
  display: 'number' | 'list' | 'chart' | 'summary';
  summary?: SummaryConfig | null;
  chart_mode?: 'total' | 'dormitories';
  source_kind: WidgetSource['kind'];
  operation: 'count' | 'sum';
  period: 'snapshot' | 'range';
  grouping: 'dormitory' | 'value';
  all_dormitories: boolean;
  excluded_dormitory_ids: number[];
  sources: WidgetSource[];
}
export interface WidgetDefinition {
  id: number;
  config: WidgetConfig;
}
export const BUILTIN_BLOCK_NAMES = {
  residents: 'Вахтовики по общежитиям',
  turnover: 'Текучка по общежитиям',
  attendance: 'Выход на работу',
} as const;

export type BuiltinMetric = keyof typeof BUILTIN_BLOCK_NAMES;

export const DASHBOARD_SUMMARY_METRICS = {
  residents: 'Всего проживающих',
  attendance: 'Общий выход на работу',
  turnover: 'Текучка итого',
  inflow: 'Приток',
  outflow: 'Отток',
  staffing: 'Укомплектованность',
} as const;

export type DashboardSummaryMetric = keyof typeof DASHBOARD_SUMMARY_METRICS;

export interface DashboardSummaryReportSource {
  kind: 'report';
  name: string;
  sources: Extract<WidgetSource, { kind: 'report' }>[];
}

export type DashboardSummarySource = DashboardSummaryMetric | DashboardSummaryReportSource;

export interface DashboardSummarySettings {
  title: string;
  primary: DashboardSummarySource;
  chart: DashboardSummarySource;
  movement_title: string;
  movement: [DashboardSummarySource, DashboardSummarySource];
  show_reports: boolean;
  show_charts: boolean;
}

export interface DashboardSummarySeries {
  value: number | null;
  display_percent: boolean;
  daily: { date: string; value: number | null }[];
  percent_dates?: string[];
}

export type DashboardSummaryReportMetrics = Record<string, DashboardSummarySeries>;

export const DEFAULT_DASHBOARD_SUMMARY: DashboardSummarySettings = {
  title: 'Общежития в одном ритме',
  primary: 'residents',
  chart: 'attendance',
  movement_title: 'Текучка',
  movement: ['inflow', 'outflow'],
  show_reports: true,
  show_charts: true,
};

export interface BuiltinBlockConfig {
  name: string;
  date_mode: 'overview' | 'date' | 'range';
  aggregate: 'last' | 'average' | 'sum';
}

export interface DashboardBreakdown {
  to_date: string | null;
  items: { id: string; label: string; value: number | null; display_percent?: boolean }[];
}

export interface DashboardLayout {
  revision: number;
  order: string[];
  hidden: string[];
  blocks: WidgetDefinition[];
  builtin_settings?: Partial<Record<BuiltinMetric, BuiltinBlockConfig>>;
  summary_settings?: DashboardSummarySettings;
}
export interface SummaryTotal {
  metric: string;
  aggregate: SummaryMetric['aggregate'];
  value: number | null;
  display_percent: boolean;
  daily?: { date: string; value: number | null }[];
  percent_dates?: string[];
}
export interface SummaryResult {
  dates: string[];
  rows: {
    dormitory_id: number;
    label: string;
    metric: string;
    row_name?: string | null;
    aggregate: SummaryMetric['aggregate'];
    value: number | null;
    display_percent?: boolean;
    percent_dates?: string[];
    daily: { date: string; value: number | null }[];
  }[];
  totals?: SummaryTotal[];
}
export interface WidgetResult {
  id: number;
  value: number | null;
  display_percent?: boolean;
  percent_dates?: string[];
  items: { label: string; value: number | null; is_archived: boolean; display_percent?: boolean }[];
  errors: string[];
  summary?: SummaryResult | null;
  daily?: { date: string; value: number | null }[];
  series?: {
    dormitory_id: number;
    label: string;
    is_archived: boolean;
    display_percent?: boolean;
    percent_dates?: string[];
    daily: { date: string; value: number | null }[];
  }[];
}
export interface CatalogSource {
  key: string;
  name: string;
  kind: WidgetSource['kind'];
  columns: TableColumn[];
  rows: { id: number; name: string }[];
  hostels: { id: number; name: string }[];
}
export interface CatalogDormitory {
  id: number;
  name: string;
  client_name?: string | null;
  is_archived: boolean;
  sources: CatalogSource[];
}
export const DEFAULT_LAYOUT: DashboardLayout = {
  revision: 0,
  order: ['residents', 'turnover', 'attendance', 'reports'],
  hidden: [],
  blocks: [],
};
