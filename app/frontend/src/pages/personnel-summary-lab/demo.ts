import type { DateRange } from '../../workspace/dashboard/dates';

// У макета свой календарь. Для сравнения вариантов значения не меняются при перезагрузке.
export const month = { from: '2026-12-01', to: '2026-12-31' };
export const today = '2026-12-25';
export const dorms = ['Коледино', 'Владимир', 'Сходня (Мил-Бокс)', 'Фрязино'];
const residents = [116, 94, 103, 72];
const endings = [3, 1, 2, 1];
const directed = [5, 3, 2, 2];
const week = [
  3, 1, 2, 4, 1, 3, 2, 0, 1, 2, 1, 4, 2, 3, 1, 1, 0, 2, 3, 1, 4, 2, 1, 2, 3, 2, 1, 1, 4, 2, 0,
];

export function example(dorm: string, range: DateRange) {
  const selected = dorms.map((_, i) => i).filter((i) => !dorm || dorms[i] === dorm);
  const sum = (values: number[]) => selected.reduce((total, i) => total + values[i], 0);
  const days = week.map((_, i) => {
    const date = '2026-12-' + String(i + 1).padStart(2, '0');
    const sent = date === today ? directed : dorms.map((_, j) => week[(i + 5 * j) % week.length]);
    const settled = sent.map((n, j) =>
      date > today ? 0 : Math.max(0, n - ((i + j) % 3 === 0 ? 1 : 0)),
    );
    return {
      date,
      sent: sum(sent),
      settled: sum(settled),
      residents: sum(
        residents.map((n, j) => (date === today ? n : n + week[(i + j * 2) % week.length] - 3)),
      ),
      ending: sum(date === today ? endings : sent.map((n, j) => (n + j + i) % 4)),
    };
  });
  const period = days.filter((d) => d.date >= range.from && d.date <= range.to);
  const recent = days.filter((d) => d.date <= today).slice(-7);
  const upcoming = days.filter((d) => d.date >= today);
  return {
    residents: sum(residents),
    upcoming,
    metrics: [
      { label: 'Всего проживает', value: sum(residents), series: recent.map((d) => d.residents) },
      {
        label: 'Всего направлено за период',
        value: period.reduce((n, d) => n + d.sent, 0),
        series: period.map((d) => d.sent),
      },
      { label: 'Направлено на сегодня', value: sum(directed), series: recent.map((d) => d.sent) },
      {
        label: 'Заселено за период',
        value: period.reduce((n, d) => n + d.settled, 0),
        series: period.map((d) => d.settled),
      },
      {
        label: 'Заканчивается вахта за сегодня',
        value: sum(endings),
        series: recent.map((d) => d.ending),
      },
    ],
  };
}

export type Example = ReturnType<typeof example>;
