import { useState } from 'react';
import { currentMonth, dateNumber, formatDate, todayDate } from '../../workspace/dashboard/dates';
import type { DateRange } from '../../workspace/dashboard/dates';
import { DormitoryPeriod } from '../../workspace/dormitories/DormitoryPeriod';
import { WorkspaceIcon } from '../../workspace/WorkspaceIcon';
import styles from './ResidentsDateLab.module.css';

const today = todayDate();

function daysAgo(days: number): string {
  const date = new Date(dateNumber(today));
  date.setUTCDate(date.getUTCDate() - days);
  return date.toISOString().slice(0, 10);
}

const yesterday = daysAgo(1);
const historyStart = daysAgo(5);
const dateLabel = new Intl.DateTimeFormat('ru-RU', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
});

const residents = [
  { name: 'Алексей Волков', hostel: 'Корпус А', arrived: historyStart },
  { name: 'Анна Смирнова', hostel: 'Корпус Б', arrived: historyStart },
  { name: 'Виктор Орлов', hostel: 'Корпус А', arrived: historyStart },
  { name: 'Елена Кузнецова', hostel: 'Корпус Б', arrived: daysAgo(4) },
  { name: 'Иван Соколов', hostel: 'Корпус А', arrived: daysAgo(4) },
  { name: 'Ирина Белова', hostel: 'Корпус Б', arrived: daysAgo(3) },
  { name: 'Максим Лебедев', hostel: 'Корпус А', arrived: daysAgo(3) },
  { name: 'Наталья Морозова', hostel: 'Корпус Б', arrived: daysAgo(2) },
  { name: 'Олег Павлов', hostel: 'Корпус А', arrived: daysAgo(2) },
  { name: 'Светлана Попова', hostel: 'Корпус Б', arrived: yesterday },
  { name: 'Дмитрий Егоров', hostel: 'Корпус А', arrived: today },
]
  .map((person, index) => ({ ...person, number: String(index + 124).padStart(4, '0') }))
  .reverse();

export function ResidentsDateLab(): JSX.Element {
  const [range, setRange] = useState<DateRange>(currentMonth);
  const singleDay = range.from === range.to;
  const historical = singleDay && range.from < today;
  const unavailable = singleDay && (range.from < historyStart || range.from > today);
  const rows = unavailable
    ? []
    : residents.filter(({ arrived }) =>
        singleDay ? arrived <= range.from : arrived >= range.from && arrived <= range.to,
      );
  const heading = singleDay
    ? `Состав на ${dateLabel.format(new Date(dateNumber(range.from)))}`
    : 'Записи за период';
  const emptyMessage = unavailable
    ? range.from < historyStart
      ? `Поимённая история ведётся с ${formatDate(historyStart)}.`
      : 'Состав за будущий день недоступен.'
    : singleDay
      ? 'На эту дату проживающих нет.'
      : 'За выбранный период заселений нет.';

  return (
    <main className={styles.page}>
      <header className={styles.header}>
        <div className={styles.breadcrumb}>
          <WorkspaceIcon name="house" />
          Общежитие «Северное»
          <span className={styles.demo}>Тестовая страница</span>
        </div>
        <h1>Проживающие</h1>
      </header>

      <section className={styles.panel} aria-labelledby="residents-heading">
        <div className={styles.filters}>
          <h2>Фильтр по датам</h2>
          <DormitoryPeriod
            mode="range"
            range={range}
            onChange={setRange}
            caption={singleDay ? undefined : 'По столбцу «Дата заселения»'}
          />
          <p className={styles.filterHint}>
            Укажите одну дату в обоих полях, чтобы увидеть состав за день.
          </p>
        </div>

        <div className={styles.tableHeading}>
          <div className={styles.result} aria-live="polite">
            <h2 id="residents-heading">{heading}</h2>
            {!unavailable && <span className={styles.count}>{rows.length} чел.</span>}
          </div>
          {historical && !unavailable && <span className={styles.readOnly}>Только просмотр</span>}
        </div>

        <div className={styles.tableFrame}>
          <table className={styles.table} aria-labelledby="residents-heading">
            <thead>
              <tr>
                <th scope="col">ФИО</th>
                <th scope="col" className={styles.number}>
                  Таб. №
                </th>
                <th scope="col">Место проживания</th>
                <th scope="col">Дата заселения</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ name, number, hostel, arrived }) => (
                <tr key={number} data-arrived-today={arrived === today || undefined}>
                  <th scope="row">{name}</th>
                  <td className={styles.number}>{number}</td>
                  <td>{hostel}</td>
                  <td>
                    <time dateTime={arrived}>{formatDate(arrived)}</time>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && <p className={styles.empty}>{emptyMessage}</p>}
        </div>
      </section>
    </main>
  );
}
