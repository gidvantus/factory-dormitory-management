const percentOptions = { style: 'percent', maximumFractionDigits: 0 } as const;
const percent = new Intl.NumberFormat('ru-RU', percentOptions);
const ungrouped = new Intl.NumberFormat('ru-RU', { ...percentOptions, useGrouping: false });

export function formatPercent(value: string | number, grouped = true): string {
  if (typeof value === 'string' && !value.trim()) return value;
  const number = typeof value === 'number' ? value : Number(value.replace(',', '.'));
  if (!Number.isFinite(number)) return String(value);
  return (grouped ? percent : ungrouped).format(Math.abs(number) < 0.005 ? 0 : number);
}
