export type MetricId = 'attendance' | 'request' | 'coverage';

export type ReportClient = {
  id: string;
  name: string;
  values: Record<MetricId, (number | null)[]>;
  totals: Record<MetricId, number | null>;
};

export const reportMetrics: readonly { id: MetricId; label: string; shortLabel: string }[] = [
  { id: 'attendance', label: 'Выход на работу', shortLabel: 'Выход' },
  { id: 'request', label: 'Заявка', shortLabel: 'Заявка' },
  { id: 'coverage', label: 'Укомплектованность', shortLabel: 'Укомпл.' },
];

export const reportDays: readonly number[] = Array.from({ length: 31 }, (_, index) => index + 1);
export const reportDay = 10;

type ClientSample = {
  id: string;
  name: string;
  attendance: (number | null)[];
  request: (number | null)[];
};

const samples: readonly ClientSample[] = [
  {
    id: 'granl',
    name: 'Мил-Бокс',
    attendance: [28, 29, 30, 31, 30, 29, 28, 30, 31, 30],
    request: [30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 31, 31, 30, 30, 30, 30, 30, 30],
  },
  {
    id: 'bogorodskie',
    name: 'Гранд',
    attendance: [18, 19, 20, 20, 21, 21, 19, 20, 20, 21],
    request: [20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 20, 21, 21],
  },
  {
    id: 'indiline',
    name: 'Гагаринские Мануфактуры',
    attendance: [7, 8, 8, 8, 7, 6, 8, 8, 9, 8],
    request: [8, 8, 8, 8, 8, 8, 8, 8, 9, 8, 8, 8, 8, 8],
  },
  {
    id: 'stroiservice',
    name: 'Кенгуру',
    attendance: [13, 14, 15, 15, 14, 13, 0, 14, 16, 15],
    request: [15, 15, 15, 15, 15, 15, 15, 15, 16, 16, 16, 16, 16, 16, 16, 16],
  },
  {
    id: 'promresurs',
    name: 'Коломенское поле',
    attendance: [36, 38, 39, 39, 40, 37, 39, 38, 39, 40],
    request: [40, 40, 40, 40, 40, 40, 39, 40, 40, 40, 40, 40, 40, 40, 42, 42, 42, 42],
  },
  {
    id: 'technoprom',
    name: 'АБИ',
    attendance: [89, 73, 88, 83, 84, 86, 68, 74, 75, 78],
    request: [89, 73, 88, 83, 84, 86, 70, 74, 75, 78, 80, 80, 80],
  },
  {
    id: 'vector',
    name: 'Алиус-Фуд',
    attendance: [9, 10, 10, 11, 10, null, 11, 11, 12, 12],
    request: [12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12],
  },
  {
    id: 'meridian',
    name: 'Продмастер (СПБ1)',
    attendance: [22, 23, 24, 23, 24, 22, 21, 23, 24, 24],
    request: [25, 25, 25, 25, null, 24, 24, 24, 24, 24, 25, 25, 25, 25, 25],
  },
  {
    id: 'stroikomplekt',
    name: 'Дарница (СПБ2)',
    attendance: [0, 6, 7, 8, 8, 7, 8, 8, 8, 9],
    request: [0, 8, 8, 8, 8, 8, 9, 9, 9, 9, 9, 9, 0, 0, 9, 9, 9],
  },
];

function average(values: (number | null)[]): number | null {
  const recorded = values.slice(0, reportDay).filter((value) => value !== null);
  return recorded.length
    ? Math.round(recorded.reduce((sum, value) => sum + value, 0) / recorded.length)
    : null;
}

export const reportClients: readonly ReportClient[] = samples.map((sample) => {
  const attendance = reportDays.map((day) => sample.attendance[day - 1] ?? null);
  const request = reportDays.map((day) => sample.request[day - 1] ?? null);
  const coverage = attendance.map((actual, index) => {
    const planned = request[index];
    return actual !== null && planned !== null && planned > 0
      ? Math.round((actual / planned) * 100)
      : null;
  });
  return {
    id: sample.id,
    name: sample.name,
    values: { attendance, request, coverage },
    totals: {
      attendance: average(attendance),
      request: average(request),
      coverage: average(coverage),
    },
  };
});

const integer = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });

export function formatValue(metric: MetricId, value: number | null): string {
  if (value === null) return '—';
  return `${integer.format(value)}${metric === 'coverage' ? '%' : ''}`;
}
