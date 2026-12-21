import { expect, it } from 'vitest';
import { counts, initialWorkflow, TODAY, validDate } from './model';

it('считает результаты, полученные из общежитий', () => {
  const today = initialWorkflow().arrivals.filter((arrival) => arrival.date === TODAY);
  expect(counts(today)).toEqual({ expected: 4, arrived: 1, no_show: 1 });
  expect(counts([])).toEqual({ expected: 0, arrived: 0, no_show: 0 });
});

it('проверяет начало периода', () => {
  expect(validDate(TODAY)).toBe(true);
  expect(validDate('2026-02-30')).toBe(false);
  expect(validDate('')).toBe(false);
});
