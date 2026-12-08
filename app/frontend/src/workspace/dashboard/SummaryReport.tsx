import type { CSSProperties } from 'react';
import type { WidgetConfig, WidgetResult } from '../../api/dashboardBlocks';
import { ResizableTable } from '../../components/ResizableTable';
import { formatCount, showsPercentOnDate } from './data';
import { SUMMARY_AGGREGATES } from './summaryModel';
import styles from './SummaryReport.module.css';

const shortDate = (day: string): string => day.slice(8, 10) + '.' + day.slice(5, 7);

export function SummaryReport({
  result,
  config,
  widgetId,
}: {
  result: WidgetResult;
  config: WidgetConfig;
  widgetId?: number;
}): JSX.Element {
  const data = result.summary;
  if (!data?.rows.length) return <p>Нет данных для выбранных общежитий.</p>;
  const daily = config.summary?.view === 'daily';
  const scroll = daily && data.dates.length > 31;
  const showMetrics = data.rows.some((row) => row.metric !== data.rows[0].metric);
  const colors = new Map(config.summary?.metrics.map(({ name, color }) => [name, color]));
  const rowColor = (metric: string) => {
    const color = colors.get(metric);
    return color
      ? {
          'data-table-color': color,
          style: { '--summary-row-fill': `var(--table-fill-${color})` } as CSSProperties,
        }
      : {};
  };
  const groups = new Map<number, typeof data.rows>();
  for (const row of data.rows) {
    const group = groups.get(row.dormitory_id);
    if (group) group.push(row);
    else groups.set(row.dormitory_id, [row]);
  }
  const multipleMonths = data.dates[0]?.slice(0, 7) !== data.dates.at(-1)?.slice(0, 7);
  return (
    <div
      className={styles.report}
      data-testid="summary-report"
      data-scroll={scroll}
      data-metrics={showMetrics}
    >
      <div
        className={styles.scroll}
        tabIndex={scroll ? 0 : undefined}
        role={scroll ? 'region' : undefined}
        aria-label={scroll ? 'Сводный отчёт по дням, горизонтальная прокрутка' : undefined}
      >
        <ResizableTable
          resizeKey={
            widgetId === undefined
              ? undefined
              : `dashboard/summary/${widgetId}/${daily ? 'daily' : 'totals'}`
          }
          columnKeys={[
            'label',
            ...(showMetrics ? ['metric'] : []),
            ...(daily ? data.dates : []),
            'total',
          ]}
          className={styles.table}
          style={{ '--summary-days': data.dates.length } as CSSProperties}
        >
          <caption className="visually-hidden">{config.name}</caption>
          <colgroup>
            <col className={styles.labelColumn} />
            {showMetrics && <col className={styles.metricColumn} />}
            {daily && data.dates.map((day) => <col key={day} />)}
            <col className={styles.totalColumn} />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">{config.summary?.label === 'client' ? 'Клиент' : 'Общежитие'}</th>
              {showMetrics && <th scope="col">Показатель</th>}
              {daily &&
                data.dates.map((day) => (
                  <th key={day} scope="col" title={shortDate(day)}>
                    <time dateTime={day}>
                      {scroll || multipleMonths ? shortDate(day) : day.slice(8, 10)}
                    </time>
                  </th>
                ))}
              <th scope="col">Итог</th>
            </tr>
          </thead>
          {Array.from(groups, ([id, rows]) => (
            <tbody key={id}>
              {rows.map((row, index) => (
                <tr key={row.metric} {...rowColor(row.metric)}>
                  {index === 0 && (
                    <th
                      scope={showMetrics ? 'rowgroup' : 'row'}
                      rowSpan={rows.length}
                      className={styles.groupLabel}
                    >
                      <strong>{row.label}</strong>
                    </th>
                  )}
                  {showMetrics && <th scope="row">{row.row_name ?? row.metric}</th>}
                  {daily &&
                    row.daily.map((cell) => {
                      const percent = showsPercentOnDate(row, cell.date);
                      return (
                        <td
                          key={cell.date}
                          title={shortDate(cell.date) + ': ' + formatCount(cell.value, percent)}
                        >
                          {formatCount(cell.value, percent, false)}
                        </td>
                      );
                    })}
                  <td
                    className={styles.total}
                    title={`${SUMMARY_AGGREGATES[row.aggregate]}: ${formatCount(row.value, row.display_percent)}`}
                  >
                    {formatCount(row.value, row.display_percent)}
                  </td>
                </tr>
              ))}
            </tbody>
          ))}
        </ResizableTable>
      </div>
      {daily && !scroll && (
        <div className={styles.mobile}>
          {Array.from(groups, ([id, rows]) => (
            <section className={styles.mobileRow} key={id}>
              <strong>{rows[0].label}</strong>
              {rows.map((row) => (
                <div key={row.metric} className={styles.mobileMetric} {...rowColor(row.metric)}>
                  {showMetrics && <strong>{row.row_name ?? row.metric}</strong>}
                  <dl className={styles.days}>
                    {row.daily.map((cell) => {
                      const value = formatCount(
                        cell.value,
                        showsPercentOnDate(row, cell.date),
                        false,
                      );
                      return (
                        <div key={cell.date}>
                          <dt>{shortDate(cell.date)}</dt>
                          <dd title={value}>{value}</dd>
                        </div>
                      );
                    })}
                  </dl>
                  <p>
                    Итог: <strong>{formatCount(row.value, row.display_percent)}</strong>
                  </p>
                </div>
              ))}
            </section>
          ))}
        </div>
      )}
      {daily && (
        <p className={styles.note}>
          Даты: {shortDate(data.dates[0])} — {shortDate(data.dates[data.dates.length - 1])}. «—» —
          нет значения или ошибка в источнике.
        </p>
      )}
    </div>
  );
}
