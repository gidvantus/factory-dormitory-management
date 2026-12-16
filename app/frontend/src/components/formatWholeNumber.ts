const whole = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });
const ungrouped = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0, useGrouping: false });
const decimal = /^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:e[+-]?\d+)?$/i;

export function formatWholeNumber(value: string | number, grouped = true): string {
  if (typeof value === 'string' && !decimal.test(value.trim())) return value;
  const number = typeof value === 'number' ? value : Number(value.replace(',', '.'));
  if (!Number.isFinite(number)) return String(value);
  return (grouped ? whole : ungrouped).format(Math.abs(number) < 0.5 ? 0 : number);
}
