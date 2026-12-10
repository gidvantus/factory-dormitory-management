import type { CSSProperties } from 'react';
import type { WidgetConfig, WidgetResult } from '../../api/dashboardBlocks';
import { ResizableTable } from '../../components/ResizableTable';
import { formatCount, showsPercentOnDate } from './data';
import { isWeekendDate } from './dates';
import { ExpandableSummaryReport } from './ExpandableSummaryReport';
import { SummaryMetricLabel } from './SummaryMetricLabel';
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
  if (config.summary?.view === 'expandable')
    return <ExpandableSummaryReport data={data} config={config} />;
  const daily = config.summary?.view === 'daily';
  const weekends = new Set(daily ? data.dates.filter(isWeekendDate) : []);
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
      data-scroll={daily}
      data-metrics={showMetrics}
    >
      <div
        className={styles.scroll}
        tabIndex={daily ? 0 : undefined}
        role={daily ? 'region' : undefined}
        aria-label={daily ? 'Сводный отчёт по дням, горизонтальная прокрутка' : undefined}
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
              <th scope="col" className={daily ? styles.pinStart : undefined}>
                {config.summary?.label === 'client' ? 'Клиент' : 'Общежитие'}
              </th>
              {showMetrics && (
                <th scope="col" className={daily ? styles.metricHead : undefined}>
                  Показатель
                </th>
              )}
              {daily &&
                data.dates.map((day) => (
                  <th
                    key={day}
                    scope="col"
                    title={shortDate(day)}
                    data-weekend={weekends.has(day) || undefined}
                  >
                    <time dateTime={day}>{multipleMonths ? shortDate(day) : day.slice(8, 10)}</time>
                    {weekends.has(day) && <span className="visually-hidden">, выходной</span>}
                  </th>
                ))}
              <th scope="col" className={daily ? styles.total : undefined}>
                Итог
              </th>
            </tr>
          </thead>
          {Array.from(groups, ([id, rows]) => (
            <tbody key={id}>
              {rows.map((row, index) => {
                const name = row.row_name ?? row.metric;
                return (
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
                    {showMetrics && (
                      <th scope="row">
                        {daily ? <SummaryMetricLabel name={name} accent /> : name}
                      </th>
                    )}
                    {daily &&
                      row.daily.map((cell) => {
                        const percent = showsPercentOnDate(row, cell.date);
                        return (
                          <td
                            key={cell.date}
                            title={shortDate(cell.date) + ': ' + formatCount(cell.value, percent)}
                            data-weekend={weekends.has(cell.date) || undefined}
                            data-empty={cell.value === null || undefined}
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
                );
              })}
            </tbody>
          ))}
        </ResizableTable>
      </div>
      {daily && data.dates.length > 0 && (
        <p className={styles.note}>
          Период с {shortDate(data.dates[0])} по {shortDate(data.dates[data.dates.length - 1])}.
          Прочерки обозначают пропуски или ошибки в источнике.
        </p>
      )}
    </div>
  );
}
