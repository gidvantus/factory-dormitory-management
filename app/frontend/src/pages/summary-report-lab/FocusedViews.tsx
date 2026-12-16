import { useState } from 'react';

import { formatValue, reportClients, reportDay, reportDays, reportMetrics } from './data';
import type { ReportClient } from './data';
import styles from './FocusedViews.module.css';

function MiniTrend({ client, days }: { client: ReportClient; days: readonly number[] }) {
  const values = days.map((day) => client.values.attendance[day - 1]);
  const peak = Math.max(1, ...values.map((value) => value ?? 0));

  return (
    <span className={styles.trend} aria-hidden="true" title="Выход по выбранным дням">
      {days.map((day, index) => {
        const value = values[index];
        return (
          <span
            key={day}
            data-empty={value === null}
            style={{ blockSize: value === null ? 3 : `${Math.max(14, (value / peak) * 100)}%` }}
          />
        );
      })}
    </span>
  );
}

export function RollupView({ days }: { days: readonly number[] }): JSX.Element {
  return (
    <div className={styles.rollup}>
      {reportClients.map((client, index) => (
        <details key={client.id} className={styles.client} open={index === 0 || undefined}>
          <summary className={styles.summary}>
            <strong className={styles.clientName}>{client.name}</strong>
            {reportMetrics.map(({ id, shortLabel }) => (
              <span className={styles.reading} key={id} data-metric={id}>
                <span>{shortLabel}</span>
                <strong>{formatValue(id, client.totals[id])}</strong>
              </span>
            ))}
            <MiniTrend client={client} days={days} />
            <span className={styles.disclosure} aria-hidden="true" />
          </summary>
          <div className={styles.detail}>
            <div
              className={styles.detailScroll}
              role="region"
              aria-label={`Отчёт по дням, ${client.name}`}
              tabIndex={0}
            >
              <table className={styles.detailTable}>
                <thead>
                  <tr>
                    <th scope="col">Показатель</th>
                    {days.map((day) => (
                      <th scope="col" key={day}>
                        {String(day).padStart(2, '0')}.12
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {reportMetrics.map(({ id, label }) => (
                    <tr key={id} data-metric={id}>
                      <th scope="row">{label}</th>
                      {days.map((day) => {
                        const value = client.values[id][day - 1];
                        return (
                          <td key={day} data-empty={value === null}>
                            {formatValue(id, value)}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </details>
      ))}
    </div>
  );
}

const month = '2026-12';
const dateKey = (day: number): string => `${month}-${String(day).padStart(2, '0')}`;
const weekday = new Intl.DateTimeFormat('ru-RU', { weekday: 'long', timeZone: 'UTC' });
const filledClients = reportDays.map(
  (day) =>
    reportClients.filter(
      ({ values }) => values.attendance[day - 1] !== null && values.request[day - 1] !== null,
    ).length,
);

export function DailyView(): JSX.Element {
  const [day, setDay] = useState<number>(reportDay);
  const lastDay = reportDays.length;
  const filled = filledClients[day - 1];
  const date = dateKey(day);

  return (
    <section className={styles.daily} aria-label="Отчёт за один день">
      <div className={styles.dayHeading}>
        <div className={styles.dayTitle} aria-live="polite">
          <h3>
            <time dateTime={date}>{day} декабря</time>
          </h3>
          <span>{weekday.format(new Date(date))}</span>
        </div>
        <p className={styles.completion} data-complete={filled === reportClients.length}>
          Заполнено по {filled} из {reportClients.length} клиентов
        </p>
        <div className={styles.dayActions}>
          <button
            type="button"
            className="btn btn--outline btn--compact"
            aria-label="Предыдущий день"
            disabled={day === 1}
            onClick={() => setDay(day - 1)}
          >
            ←
          </button>
          <input
            className={styles.dateInput}
            aria-label="Выбрать дату отчёта"
            type="date"
            value={date}
            min={dateKey(1)}
            max={dateKey(lastDay)}
            onChange={(event) => {
              const next = event.target.value;
              if (next >= dateKey(1) && next <= dateKey(lastDay)) setDay(Number(next.slice(-2)));
            }}
          />
          <button
            type="button"
            className="btn btn--outline btn--compact"
            aria-label="Следующий день"
            disabled={day === lastDay}
            onClick={() => setDay(day + 1)}
          >
            →
          </button>
        </div>
      </div>
      <div className={styles.dayStrip}>
        <div className={styles.dayRail} role="group" aria-label="Дни декабря">
          {reportDays.map((candidate) => (
            <button
              key={candidate}
              type="button"
              className={`btn btn--quiet btn--compact ${styles.dayButton}`}
              aria-pressed={candidate === day}
              aria-label={`${candidate} декабря`}
              title={`Данные по ${filledClients[candidate - 1]} из ${reportClients.length} клиентов`}
              onClick={() => setDay(candidate)}
            >
              <span>{candidate}</span>
              <span
                className={styles.marker}
                data-filled={filledClients[candidate - 1] > 0}
                aria-hidden="true"
              />
            </button>
          ))}
        </div>
      </div>
      <div className={styles.dayTableFrame}>
        <table className={styles.dayTable}>
          <thead>
            <tr>
              <th scope="col">Клиент</th>
              {reportMetrics.map(({ id, shortLabel, label }) => (
                <th scope="col" key={id} title={label}>
                  {shortLabel}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {reportClients.map((client) => (
              <tr key={client.id}>
                <th scope="row">{client.name}</th>
                {reportMetrics.map(({ id }) => {
                  const value = client.values[id][day - 1];
                  return (
                    <td key={id} data-metric={id} data-empty={value === null}>
                      {formatValue(id, value)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
