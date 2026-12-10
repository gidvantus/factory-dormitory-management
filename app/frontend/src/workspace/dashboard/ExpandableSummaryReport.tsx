import { useState } from 'react';
import type { CSSProperties } from 'react';
import type { SummaryResult, SummaryTotal, WidgetConfig } from '../../api/dashboardBlocks';
import { formatCount, showsPercentOnDate } from './data';
import { formatDate, isWeekendDate, todayDate } from './dates';
import { SummaryMetricLabel } from './SummaryMetricLabel';
import { SUMMARY_AGGREGATES } from './summaryModel';
import styles from './ExpandableSummaryReport.module.css';

type SummaryRow = SummaryResult['rows'][number];
type SummaryDay = { date: string; label: string; weekend: boolean };
type MetricColors = ReadonlyMap<string, CSSProperties>;

const dormitoryPlural = new Intl.PluralRules('ru');

function DayHeadings({ days }: { days: SummaryDay[] }): JSX.Element {
  return (
    <>
      {days.map(({ date, label, weekend }) => (
        <th key={date} scope="col" data-weekend={weekend}>
          <time dateTime={date}>{label}</time>
        </th>
      ))}
    </>
  );
}

function OverviewTable({
  totals,
  days,
  colors,
}: {
  totals: SummaryTotal[];
  days: SummaryDay[];
  colors: MetricColors;
}): JSX.Element {
  const shownDays = totals.some((metric) => metric.daily?.length) ? days : [];
  const missingValues = totals.some(
    (metric) =>
      metric.value === null ||
      (metric.daily?.length ?? 0) < shownDays.length ||
      metric.daily?.some(({ value }) => value === null),
  );

  return (
    <>
      <div
        className={`${styles.scroll} ${styles.overviewScroll}`}
        role="region"
        aria-label={shownDays.length ? 'Общая сводка по дням' : 'Общие итоги за период'}
        tabIndex={0}
      >
        <table className={`${styles.table} ${styles.overviewTable}`}>
          <thead>
            <tr>
              <th scope="col">Показатель</th>
              <DayHeadings days={shownDays} />
              <th scope="col" className={styles.periodTotal}>
                Итог за период
              </th>
            </tr>
          </thead>
          <tbody>
            {totals.map((metric) => {
              const values = new Map(metric.daily?.map(({ date, value }) => [date, value]));
              const percentDates = new Set(metric.percent_dates);
              const total = formatCount(metric.value, metric.display_percent);
              return (
                <tr key={metric.metric} style={colors.get(metric.metric)}>
                  <th scope="row">
                    <SummaryMetricLabel name={metric.metric} accent />
                  </th>
                  {shownDays.map(({ date, weekend }) => {
                    const value = values.get(date) ?? null;
                    return (
                      <td key={date} data-weekend={weekend} data-empty={value === null}>
                        {formatCount(value, percentDates.has(date), false)}
                      </td>
                    );
                  })}
                  <td
                    className={styles.periodTotal}
                    data-empty={metric.value === null}
                    title={`${SUMMARY_AGGREGATES[metric.aggregate]}: ${total}`}
                  >
                    <strong>{total}</strong>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {!shownDays.length && <p className={styles.note}>Дневные итоги недоступны.</p>}
      {missingValues && (
        <p className={styles.note}>
          Прочерки обозначают пропуски или несовместимый формат значений.
        </p>
      )}
    </>
  );
}

function MetricTrend({ row, snapshot }: { row: SummaryRow; snapshot: string }): JSX.Element {
  const recordedDays = row.daily.filter(({ date }) => date <= snapshot);
  const step = Math.max(1, Math.ceil(recordedDays.length / 28));
  const points = recordedDays.filter((_, index) => index % step === 0);
  const peak = Math.max(1, ...points.map(({ value }) => Math.abs(value ?? 0)));
  return (
    <span className={styles.trend} title={`По дням · ${row.metric}`} aria-hidden="true">
      {points.map(({ date, value }) => (
        <span
          key={date}
          data-empty={value === null}
          data-negative={value !== null && value < 0}
          style={{
            blockSize: value === null ? 3 : `${Math.max(9, (Math.abs(value) / peak) * 100)}%`,
          }}
        />
      ))}
    </span>
  );
}

function DormitorySummary({
  rows,
  days,
  colors,
  defaultOpen,
  snapshot,
}: {
  rows: SummaryRow[];
  days: SummaryDay[];
  colors: MetricColors;
  defaultOpen: boolean;
  snapshot: string | null;
}): JSX.Element {
  const [expanded, setExpanded] = useState(defaultOpen);
  const { label } = rows[0];
  const trend = snapshot
    ? rows.find((row) => row.daily.some(({ date, value }) => date <= snapshot && value !== null))
    : undefined;

  return (
    <details
      className={styles.dormitory}
      open={expanded}
      onToggle={(event) => setExpanded(event.currentTarget.open)}
    >
      <summary className={styles.dormitorySummary}>
        <strong className={styles.dormitoryName}>{label}</strong>
        <span className={styles.readings}>
          {rows.map((row) => {
            const value = row.daily.find(({ date }) => date === snapshot)?.value ?? null;
            return (
              <span className={styles.reading} key={row.metric} style={colors.get(row.metric)}>
                <SummaryMetricLabel name={row.metric} />
                <strong>
                  {formatCount(value, !!snapshot && showsPercentOnDate(row, snapshot))}
                </strong>
              </span>
            );
          })}
        </span>
        {trend && snapshot ? (
          <MetricTrend row={trend} snapshot={snapshot} />
        ) : (
          <span className={styles.trend} aria-hidden="true" />
        )}
        <span className={styles.disclosure} aria-hidden="true" />
      </summary>
      {expanded && (
        <div className={styles.detail}>
          <div
            className={styles.scroll}
            role="region"
            aria-label={`Отчёт по дням, ${label}`}
            tabIndex={0}
          >
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Показатель</th>
                  <DayHeadings days={days} />
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.metric} style={colors.get(row.metric)}>
                    <th scope="row">
                      <SummaryMetricLabel name={row.row_name ?? row.metric} accent />
                    </th>
                    {row.daily.map((cell) => (
                      <td
                        key={cell.date}
                        data-weekend={isWeekendDate(cell.date)}
                        data-empty={cell.value === null}
                      >
                        {formatCount(cell.value, showsPercentOnDate(row, cell.date), false)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </details>
  );
}

export function ExpandableSummaryReport({
  data,
  config,
}: {
  data: SummaryResult;
  config: WidgetConfig;
}): JSX.Element {
  const groups = new Map<number, SummaryRow[]>();
  for (const row of data.rows) {
    const group = groups.get(row.dormitory_id);
    if (group) group.push(row);
    else groups.set(row.dormitory_id, [row]);
  }
  const colors = new Map<string, CSSProperties>();
  for (const metric of config.summary?.metrics ?? []) {
    if (metric.color)
      colors.set(metric.name, {
        '--metric-fill': `var(--table-fill-${metric.color})`,
      } as CSSProperties);
  }
  const days = data.dates.map((date) => ({
    date,
    label: formatDate(date, false),
    weekend: isWeekendDate(date),
  }));
  const firstDay = data.dates[0];
  const lastDay = data.dates.at(-1);
  const today = todayDate();
  const snapshot =
    firstDay && lastDay && firstDay <= today ? (lastDay < today ? lastDay : today) : null;
  const totals = data.totals ?? [];
  const countLabel = { one: 'общежитие', few: 'общежития', many: 'общежитий' };
  const count = `${groups.size} ${countLabel[dormitoryPlural.select(groups.size) as keyof typeof countLabel] ?? 'общежитий'}`;

  return (
    <div className={styles.report} data-testid="expandable-summary-report">
      <section className={styles.overview} aria-label="Общая сводка">
        <div className={styles.overviewHeading}>
          <h4>Общая сводка</h4>
          <span>{count}</span>
        </div>
        {totals.length ? (
          <OverviewTable totals={totals} days={days} colors={colors} />
        ) : (
          <p className={styles.note}>Общие итоги за выбранный период недоступны.</p>
        )}
      </section>
      <div className={styles.dormitories}>
        <p className={styles.snapshotNote}>
          {snapshot
            ? `На ${formatDate(snapshot)}`
            : firstDay
              ? 'Срез за будущий период пока недоступен.'
              : 'Даты для среза недоступны.'}
        </p>
        {Array.from(groups, ([id, rows], index) => (
          <DormitorySummary
            key={id}
            rows={rows}
            days={days}
            colors={colors}
            defaultOpen={index === 0}
            snapshot={snapshot}
          />
        ))}
      </div>
    </div>
  );
}
