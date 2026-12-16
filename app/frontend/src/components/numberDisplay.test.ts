import { expect, it } from 'vitest';

import { formatPercent } from './formatPercent';
import { formatWholeNumber } from './formatWholeNumber';

it('округляет отображаемые числа и сохраняет прочерки, пустые ячейки и текст', () => {
  expect(formatWholeNumber('102,35')).toBe('102');
  expect(formatWholeNumber('-12.5')).toBe('-13');
  expect(formatWholeNumber(-0.2)).toBe('0');
  expect(formatWholeNumber('1000,8', false)).toBe('1001');
  expect(formatWholeNumber('1000,8')).toBe('1\u00a0001');
  expect(formatWholeNumber('')).toBe('');
  expect(formatWholeNumber('—')).toBe('—');
  expect(formatWholeNumber('Корпус 2.5')).toBe('Корпус 2.5');
});

it('округляет проценты после перевода доли и поддерживает узкие ячейки', () => {
  expect(formatPercent(1.0235)).toBe('102\u00a0%');
  expect(formatPercent('0,876')).toBe('88\u00a0%');
  expect(formatPercent(-0.002)).toBe('0\u00a0%');
  expect(formatPercent(12.345, false)).toBe('1235\u00a0%');
});
