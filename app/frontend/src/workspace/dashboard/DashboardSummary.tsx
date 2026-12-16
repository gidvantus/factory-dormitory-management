import { useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { api, ApiError } from '../../api/client';
import { DEFAULT_DASHBOARD_SUMMARY } from '../../api/dashboardBlocks';
import type {
  DashboardLayout,
  DashboardSummarySeries,
  DashboardSummarySettings,
  DashboardSummarySource,
} from '../../api/dashboardBlocks';
import { WorkspaceIcon } from '../WorkspaceIcon';
import resident from '../../assets/avatar-rezident.svg';
import manager from '../../assets/avatar-kadrovik.svg';
import commandant from '../../assets/avatar-komendant.svg';
import type { DashboardData, DormitoryMetrics } from './data';
import { formatCount } from './data';
import { dateNumber, formatDate, todayDate } from './dates';
import type { DateRange } from './dates';
import { filteredDays } from './chart';
import { reportReady, totalTurnover } from './summary';
import { DashboardSummarySettingsForm } from './DashboardSummarySettingsForm';
import { summarySourceKey, summarySourceLabel } from './summaryModel';
import { useDashboardSummaryReports } from './useDashboardSummaryReports';
import s from './DashboardSummary.module.css';

function Sparkline({
  rows,
  range,
  metric,
  color,
  displayPercent,
  percentDates,
  bounds,
}: {
  rows: DashboardSummarySeries['daily'];
  range: DateRange;
  metric: DashboardSummarySource;
  color: string;
  displayPercent: boolean;
  percentDates?: string[];
  bounds?: [number, number];
}): JSX.Element {
  const id = useId();
  const days = filteredDays(rows, range);
  const values = days.flatMap(({ value }) => (value === null ? [] : [value]));
  if (!values.length) return <span className={s.noTrend}>Нет данных о динамике</span>;
  const lowest = Math.min(...values);
  const highest = Math.max(...values);
  const [min, max] = bounds ?? [lowest > 0 ? lowest * 0.98 : lowest, highest > 0 ? highest : 1];
  const duration = dateNumber(range.to) - dateNumber(range.from);
  const x = (date: string): number =>
    4 + (duration ? (dateNumber(date) - dateNumber(range.from)) / duration : 0.5) * 232;
  const y = (value: number): number => 49 - ((value - min) / (max - min)) * 42;
  const paths: string[] = [];
  let segment = '',
    previousDate: string | null = null;
  for (const day of days) {
    if (
      day.value === null ||
      (previousDate && dateNumber(day.date) - dateNumber(previousDate) !== 86_400_000)
    ) {
      if (segment) paths.push(segment);
      segment = '';
    }
    if (day.value !== null) segment += `${segment ? ' L' : 'M'}${x(day.date)},${y(day.value)}`;
    previousDate = day.date;
  }
  if (segment) paths.push(segment);
  return (
    <svg
      className={s.sparkline}
      viewBox="0 0 240 56"
      preserveAspectRatio="none"
      role="img"
      aria-labelledby={id}
      data-testid={`summary-trend-${summarySourceKey(metric)}`}
    >
      <title id={id}>
        {summarySourceLabel(metric)} по всем общежитиям с {formatDate(range.from)} по{' '}
        {formatDate(range.to)}.{' '}
        {days
          .filter((day) => day.value !== null)
          .map(
            (day) =>
              `${formatDate(day.date, false)}: ${formatCount(day.value, percentDates?.includes(day.date) ?? displayPercent)}`,
          )
          .join('; ')}
      </title>
      {paths.map((path, i) => (
        <path
          key={i}
          d={path}
          stroke={color}
          strokeWidth="2.5"
          fill="none"
          strokeLinecap="round"
          strokeLinejoin="round"
          vectorEffect="non-scaling-stroke"
        />
      ))}
      {days.map(
        ({ date, value }) =>
          value !== null && <circle key={date} cx={x(date)} cy={y(value)} r="2.2" fill={color} />,
      )}
    </svg>
  );
}

export function ReportProgress({
  dormitories,
  date,
  dark = false,
}: {
  dormitories: DormitoryMetrics[];
  date: string;
  dark?: boolean;
}): JSX.Element {
  const states = dormitories.map((dorm) => reportReady(dorm, date));
  const ready = states.filter((state) => state === true).length;
  const unknown = states.filter((state) => state === null).length;
  const known = states.length - unknown;
  return (
    <div className={s.reportProgress} data-dark={dark}>
      <div className={s.reportCount}>
        <strong data-testid={dark ? 'dashboard-reports-ready' : undefined}>
          {known ? ready : '—'}
        </strong>
        <span>{dormitories.length ? `из ${dormitories.length} готовы` : 'Пока нет общежитий'}</span>
      </div>
      {!!states.length && (
        <div
          className={s.reportTrack}
          aria-label={`Готовы ${ready} из ${states.length} отчётов; статус недоступен: ${unknown}`}
          role="img"
        >
          <span style={{ width: `${(ready / states.length) * 100}%` }} />
          <i style={{ width: `${(unknown / states.length) * 100}%` }} />
        </div>
      )}
      {unknown > 0 && <span className={s.unknownReports}>Статус недоступен: {unknown}</span>}
    </div>
  );
}

function metricSeries(data: DashboardData, key: DashboardSummarySource): DashboardSummarySeries {
  if (typeof key !== 'string') {
    return (
      data.summaryReportMetrics?.[summarySourceKey(key)] ?? {
        value: null,
        display_percent: false,
        daily: [],
      }
    );
  }
  const series = data.summaryMetrics?.[key];
  if (series) return series;
  if (key === 'inflow' || key === 'outflow' || key === 'staffing') {
    return { value: null, display_percent: key === 'staffing', daily: [] };
  }
  return {
    value: key === 'turnover' ? totalTurnover(data.dormitories) : data.totals[key],
    display_percent: data.percentMetrics?.includes(key) ?? false,
    daily: data.daily.map((day) => ({ date: day.date, value: day[key] })),
  };
}

function MetricNumber({
  metric,
  series,
  large = false,
}: {
  metric: DashboardSummarySource;
  series: DashboardSummarySeries;
  large?: boolean;
}): JSX.Element {
  return (
    <div
      className={large ? s.residents : s.value}
      data-testid={`dashboard-total-${summarySourceKey(metric)}`}
    >
      <strong>{formatCount(series.value, series.display_percent)}</strong>
      {typeof metric === 'string' && series.value !== null && !series.display_percent && (
        <span>{large ? 'человек' : 'чел.'}</span>
      )}
    </div>
  );
}

type SummaryProps = {
  data: DashboardData;
  range: DateRange;
  snapshot: string;
  loading: boolean;
};

export function DashboardSummaryPreview({
  data,
  range,
  snapshot,
  loading,
  settings,
  action,
}: SummaryProps & { settings: DashboardSummarySettings; action?: ReactNode }): JSX.Element {
  const trendRange = { ...range, to: range.to < snapshot ? range.to : snapshot };
  const reportDate = data.reportDate ?? todayDate();
  const main = metricSeries(data, settings.primary);
  const chart = metricSeries(data, settings.chart);
  const movement = settings.movement.map((metric) => ({
    metric,
    series: metricSeries(data, metric),
  }));
  const combined = movement.flatMap(({ series }) =>
    filteredDays(series.daily, trendRange).flatMap(({ value }) => (value === null ? [] : [value])),
  );
  const movementBounds: [number, number] | undefined =
    movement.every(({ metric }) => typeof metric === 'string') &&
    movement[0].series.display_percent === movement[1].series.display_percent
      ? [Math.min(0, ...combined), Math.max(1, ...combined)]
      : undefined;
  return (
    <section className={s.hero} aria-label="Общие данные" aria-busy={loading}>
      <div className={s.heroHeader}>
        <p className={s.date}>Сводка на {formatDate(snapshot)}</p>
        {action}
      </div>
      <div className={s.intro}>
        <h2>{settings.title.trim() || DEFAULT_DASHBOARD_SUMMARY.title}</h2>
        <p className={s.residentsLabel}>{summarySourceLabel(settings.primary)}</p>
        <MetricNumber metric={settings.primary} series={main} large />
        <div className={s.people} aria-hidden="true">
          {[resident, manager, commandant].map((src) => (
            <img key={src} src={src} alt="" />
          ))}
        </div>
        <p className={s.scope}>По всем общежитиям</p>
      </div>
      <div className={s.cells}>
        <article className={`${s.cell} ${s.mainCard}`}>
          <div className={s.cardHeading}>
            <WorkspaceIcon name="chart" />
            <h3>{summarySourceLabel(settings.chart)}</h3>
          </div>
          <MetricNumber metric={settings.chart} series={chart} />
          {settings.show_charts && (
            <Sparkline
              rows={loading ? [] : chart.daily}
              range={trendRange}
              metric={settings.chart}
              color="#a7d8ee"
              displayPercent={chart.display_percent}
              percentDates={chart.percent_dates}
            />
          )}
        </article>
        <article className={s.cell}>
          <div className={s.cardHeading}>
            <WorkspaceIcon name="door" />
            <h3>{settings.movement_title.trim() || DEFAULT_DASHBOARD_SUMMARY.movement_title}</h3>
          </div>
          <div className={s.metricPair}>
            {movement.map(({ metric, series }, index) => {
              const color = index ? '#f5c99f' : '#9ad3ba';
              return (
                <div className={s.pairItem} key={summarySourceKey(metric)}>
                  <p className={s.metricLabel} style={{ color }}>
                    {summarySourceLabel(metric)}
                  </p>
                  <MetricNumber metric={metric} series={series} />
                  {settings.show_charts && (
                    <Sparkline
                      rows={loading ? [] : series.daily}
                      range={trendRange}
                      metric={metric}
                      color={color}
                      displayPercent={series.display_percent}
                      percentDates={series.percent_dates}
                      bounds={movementBounds}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </article>
        {settings.show_reports && (
          <article className={`${s.cell} ${s.reportCell}`}>
            <div className={s.reportHeading}>
              <WorkspaceIcon name="document" />
              <h3>Отчёты сегодня</h3>
              <span>{formatDate(reportDate)}</span>
            </div>
            <ReportProgress dormitories={data.dormitories} date={reportDate} dark />
          </article>
        )}
      </div>
    </section>
  );
}

function settingsKey(settings: DashboardSummarySettings): string {
  return JSON.stringify([
    settings.title,
    settings.primary,
    settings.chart,
    settings.movement_title,
    ...settings.movement,
    settings.show_reports,
    settings.show_charts,
  ]);
}

export function DashboardSummary({
  onSaved,
  onRefresh,
  ...props
}: SummaryProps & {
  onSaved?: (layout: DashboardLayout) => void;
  onRefresh?: () => void;
}): JSX.Element {
  const { data, loading } = props;
  const formId = useId();
  const configure = useRef<HTMLButtonElement>(null);
  const [draft, setDraft] = useState<DashboardSummarySettings | null>(null);
  const [saved, setSaved] = useState<DashboardLayout | null>(null);
  const [base, setBase] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const layout = saved && saved.revision > (data.layout?.revision ?? -1) ? saved : data.layout;
  const settings = layout?.summary_settings ?? DEFAULT_DASHBOARD_SUMMARY;
  const reports = useDashboardSummaryReports(draft, props.range, data.summaryReportMetrics);

  const close = (): void => {
    setDraft(null);
    setError('');
    configure.current?.focus();
  };

  const save = async (): Promise<void> => {
    if (!draft || !layout || saving || loading) return;
    const current = settingsKey(settings);
    if (base !== current) {
      setBase(current);
      setError(
        'Настройки сводки изменились. Проверьте свой вариант и нажмите «Сохранить настройки» ещё раз.',
      );
      return;
    }
    setError('');
    setSaving(true);
    try {
      const { revision, order, hidden } = layout;
      const updated = await api.saveDashboardLayout({
        revision,
        order,
        hidden,
        summary_settings: {
          ...draft,
          title: draft.title.trim() || DEFAULT_DASHBOARD_SUMMARY.title,
          movement_title: draft.movement_title.trim() || DEFAULT_DASHBOARD_SUMMARY.movement_title,
        },
      });
      setSaved(updated);
      onSaved?.(updated);
      close();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось сохранить сводку.');
      if (caught instanceof ApiError && caught.status === 409) onRefresh?.();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={s.summary}>
      <DashboardSummaryPreview
        {...props}
        data={{ ...data, summaryReportMetrics: reports.metrics }}
        settings={draft ?? settings}
        action={
          layout && (
            <button
              className={s.configure}
              type="button"
              ref={configure}
              aria-expanded={draft !== null}
              aria-controls={draft ? formId : undefined}
              disabled={loading || saving}
              onClick={() => {
                if (draft) close();
                else {
                  setBase(settingsKey(settings));
                  setDraft(settings);
                }
              }}
            >
              {draft ? 'Закрыть настройки' : 'Настроить сводку'}
            </button>
          )
        }
      />
      {draft && (
        <DashboardSummarySettingsForm
          id={formId}
          draft={draft}
          saving={saving}
          error={error}
          reportRows={reports.rows}
          reportStatus={reports.status}
          onRetryReports={reports.retry}
          onChange={setDraft}
          onCancel={close}
          onSave={() => void save()}
        />
      )}
    </div>
  );
}
