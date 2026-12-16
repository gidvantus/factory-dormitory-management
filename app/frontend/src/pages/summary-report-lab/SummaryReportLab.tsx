import { useEffect, useState } from 'react';
import type { CSSProperties } from 'react';
import { WorkspaceIcon } from '../../workspace/WorkspaceIcon';
import { DailyView, RollupView } from './FocusedViews';
import { formatValue, reportClients, reportDay, reportDays, reportMetrics } from './data';
import type { MetricId, ReportClient } from './data';
import styles from './SummaryReportLab.module.css';

const variants = [
  {
    id: 'calendar',
    label: 'Календарная таблица',
    description: 'Три показателя рядом. Клиент остаётся виден при прокрутке.',
  },
  {
    id: 'clients',
    label: 'Карточки клиентов',
    description: 'У каждого клиента своя таблица и средние значения в заголовке.',
  },
  {
    id: 'metric',
    label: 'По показателю',
    description: 'Один показатель на экране, чтобы сравнивать клиентов по дням.',
  },
  {
    id: 'rollup',
    label: 'Сводка с раскрытием',
    description: 'Средние по всем клиентам. Нажмите на строку, чтобы увидеть значения по дням.',
  },
  {
    id: 'day',
    label: 'Срез по дате',
    description: 'Выход, заявка и укомплектованность всех клиентов за выбранный день.',
  },
] as const;

const ranges = [
  { label: '1–10 декабря', from: 1, to: reportDay },
  { label: 'Весь месяц', from: 1, to: 31 },
  { label: '1–7 декабря', from: 1, to: 7 },
  { label: '8–14 декабря', from: 8, to: 14 },
  { label: '15–21 декабря', from: 15, to: 21 },
  { label: '22–28 декабря', from: 22, to: 28 },
  { label: '29–31 декабря', from: 29, to: 31 },
] as const;

const dayNumber = (day: number): string => String(day).padStart(2, '0');
const dayCount = (days: readonly number[]) => ({ '--shown-days': days.length }) as CSSProperties;

function currentVariant(): (typeof variants)[number] {
  return variants.find(({ id }) => window.location.hash === `#${id}`) ?? variants[0];
}

function DateHeadings({ days }: { days: readonly number[] }): JSX.Element {
  return (
    <>
      {days.map((day) => (
        <th
          key={day}
          scope="col"
          data-current={day === reportDay}
          data-week={day > 1 && day % 7 === 0}
        >
          <time dateTime={`2026-12-${dayNumber(day)}`} title={`${day} декабря`}>
            {dayNumber(day)}
          </time>
        </th>
      ))}
    </>
  );
}

function DailyCells({
  client,
  metric,
  days,
}: {
  client: ReportClient;
  metric: MetricId;
  days: readonly number[];
}): JSX.Element {
  return (
    <>
      {days.map((day) => {
        const value = client.values[metric][day - 1];
        return (
          <td
            key={day}
            data-empty={value === null}
            data-zero={value === 0}
            data-current={day === reportDay}
            data-week={day > 1 && day % 7 === 0}
          >
            {formatValue(metric, value)}
          </td>
        );
      })}
    </>
  );
}

function MetricLabel({
  metric,
  short = false,
}: {
  metric: (typeof reportMetrics)[number];
  short?: boolean;
}): JSX.Element {
  return (
    <span className={styles.metricLabel} data-metric={metric.id} title={metric.label}>
      {short ? (
        metric.shortLabel
      ) : (
        <>
          <span className={styles.fullLabel}>{metric.label}</span>
          <span className={styles.shortLabel}>{metric.shortLabel}</span>
        </>
      )}
    </span>
  );
}

function CalendarView({ days }: { days: readonly number[] }): JSX.Element {
  return (
    <div
      className={styles.scroller}
      role="region"
      aria-label="Календарная таблица по клиентам"
      tabIndex={0}
    >
      <table className={`${styles.grid} ${styles.calendar}`} style={dayCount(days)}>
        <colgroup>
          <col className={styles.clientCol} />
          <col className={styles.metricCol} />
          {days.map((day) => (
            <col key={day} />
          ))}
          <col className={styles.averageCol} />
        </colgroup>
        <thead>
          <tr>
            <th className={styles.clientCell} scope="col">
              Клиент
            </th>
            <th className={styles.metricCell} scope="col">
              Показатель
            </th>
            <DateHeadings days={days} />
            <th className={styles.averageCell} scope="col" title="Среднее за 1–10 декабря">
              Среднее
            </th>
          </tr>
        </thead>
        {reportClients.map((client) => (
          <tbody key={client.id} className={styles.clientGroup}>
            {reportMetrics.map((metric, index) => (
              <tr key={metric.id}>
                {index === 0 && (
                  <th className={styles.clientCell} scope="rowgroup" rowSpan={reportMetrics.length}>
                    {client.name}
                  </th>
                )}
                <th className={styles.metricCell} scope="row">
                  <MetricLabel metric={metric} />
                </th>
                <DailyCells client={client} metric={metric.id} days={days} />
                <td className={styles.averageCell} data-empty={client.totals[metric.id] === null}>
                  {formatValue(metric.id, client.totals[metric.id])}
                </td>
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    </div>
  );
}

function ClientCards({ days }: { days: readonly number[] }): JSX.Element {
  return (
    <div className={styles.clientCards}>
      {reportClients.map((client) => (
        <section key={client.id} className={styles.clientCard} aria-label={client.name}>
          <header className={styles.clientHeader}>
            <h3>{client.name}</h3>
            <dl className={styles.clientAverages}>
              {reportMetrics.map((metric) => (
                <div key={metric.id} data-metric={metric.id}>
                  <dt>{metric.shortLabel}</dt>
                  <dd>{formatValue(metric.id, client.totals[metric.id])}</dd>
                </div>
              ))}
            </dl>
          </header>
          <div
            className={styles.cardScroll}
            role="region"
            aria-label={`Значения по дням для ${client.name}`}
            tabIndex={0}
          >
            <table className={`${styles.grid} ${styles.cardTable}`} style={dayCount(days)}>
              <colgroup>
                <col className={styles.metricCol} />
                {days.map((day) => (
                  <col key={day} />
                ))}
              </colgroup>
              <thead>
                <tr>
                  <th className={styles.metricCell} scope="col">
                    Декабрь
                  </th>
                  <DateHeadings days={days} />
                </tr>
              </thead>
              <tbody>
                {reportMetrics.map((metric) => (
                  <tr key={metric.id}>
                    <th className={styles.metricCell} scope="row">
                      <MetricLabel metric={metric} short />
                    </th>
                    <DailyCells client={client} metric={metric.id} days={days} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ))}
    </div>
  );
}

function MetricView({ days }: { days: readonly number[] }): JSX.Element {
  const [active, setActive] = useState<MetricId>('attendance');
  const metric = reportMetrics.find(({ id }) => id === active) ?? reportMetrics[0];
  return (
    <>
      <div className={styles.metrics} role="group" aria-label="Показатель">
        {reportMetrics.map((item) => (
          <button
            type="button"
            data-metric={item.id}
            aria-pressed={item.id === active}
            key={item.id}
            onClick={() => setActive(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>
      <div
        className={styles.scroller}
        role="region"
        aria-label={`Таблица «${metric.label}»`}
        tabIndex={0}
      >
        <table
          className={`${styles.grid} ${styles.singleMetric}`}
          style={dayCount(days)}
          data-metric={active}
        >
          <colgroup>
            <col className={styles.clientCol} />
            {days.map((day) => (
              <col key={day} />
            ))}
            <col className={styles.averageCol} />
          </colgroup>
          <thead>
            <tr>
              <th className={styles.clientCell} scope="col">
                Клиент
              </th>
              <DateHeadings days={days} />
              <th className={styles.averageCell} scope="col" title="Среднее за 1–10 декабря">
                Среднее
              </th>
            </tr>
          </thead>
          <tbody>
            {reportClients.map((client) => (
              <tr key={client.id}>
                <th className={styles.clientCell} scope="row">
                  {client.name}
                </th>
                <DailyCells client={client} metric={active} days={days} />
                <td className={styles.averageCell} data-empty={client.totals[active] === null}>
                  {formatValue(active, client.totals[active])}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

export function SummaryReportLab(): JSX.Element {
  const [variant, setVariant] = useState(currentVariant);
  const [range, setRange] = useState(0);
  const picked = ranges[range];
  const days = reportDays.filter((day) => day >= picked.from && day <= picked.to);

  useEffect(() => {
    const update = () => setVariant(currentVariant());
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);

  return (
    <main className={styles.page}>
      <header className={styles.header}>
        <div className={styles.brandLine}>
          <div className={styles.brand}>
            <span>
              <WorkspaceIcon name="house" />
            </span>
            Домовой
          </div>
          <span className={styles.section}>Обзор</span>
          <span className={styles.demo}>Тестовые данные</span>
        </div>
        <div className={styles.title}>
          <h1>Общий отчёт по выходу</h1>
          <p>Декабрь 2026</p>
        </div>
      </header>

      <nav className={styles.variants} aria-label="Варианты таблицы">
        {variants.map((item) => (
          <a
            key={item.id}
            href={`#${item.id}`}
            aria-current={item.id === variant.id ? 'page' : undefined}
          >
            {item.label}
          </a>
        ))}
      </nav>

      <section className={styles.panel} aria-labelledby="variant-title">
        <div className={styles.toolbar}>
          <div>
            <h2 id="variant-title">{variant.label}</h2>
            <p>{variant.description}</p>
          </div>
          {variant.id !== 'day' && (
            <label className={styles.range}>
              <span>Дни в таблице</span>
              <select value={range} onChange={(event) => setRange(Number(event.target.value))}>
                {ranges.map((item, index) => (
                  <option value={index} key={item.label}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>

        <div className={styles.content}>
          {variant.id === 'calendar' && <CalendarView days={days} />}
          {variant.id === 'clients' && <ClientCards days={days} />}
          {variant.id === 'metric' && <MetricView days={days} />}
          {variant.id === 'rollup' && <RollupView days={days} />}
          {variant.id === 'day' && <DailyView />}
        </div>

        <div className={styles.note}>
          <span>
            <strong>—</strong> Нет данных
          </span>
          {variant.id !== 'day' && <span>Средние рассчитаны за 1–10 декабря.</span>}
        </div>
      </section>
    </main>
  );
}
