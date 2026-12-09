import { describe, expect, it } from 'vitest';

import { SNOW_CONFIG, isSnowEnabled, isSnowSeason } from './snowConfig';

/** Полдень даты: границу сезона проверяем по календарю, а не по часам. */
function at(year: number, month: number, day: number): Date {
  return new Date(year, month - 1, day, 12, 0, 0);
}

describe('isSnowSeason', () => {
  it('30 ноября — ещё не сезон', () => {
    expect(isSnowSeason(at(2026, 11, 30))).toBe(false);
  });

  it('1 декабря — сезон начался', () => {
    expect(isSnowSeason(at(2026, 12, 1))).toBe(true);
  });

  it('14 января — сезон ещё идёт', () => {
    expect(isSnowSeason(at(2027, 1, 14))).toBe(true);
  });

  it('15 января — сезон закончился', () => {
    expect(isSnowSeason(at(2027, 1, 15))).toBe(false);
  });

  it('июль — не сезон', () => {
    expect(isSnowSeason(at(2027, 7, 15))).toBe(false);
  });
});

describe('isSnowEnabled', () => {
  it('выключенный конфиг гасит оформление в любую дату', () => {
    for (const now of [at(2026, 12, 5), at(2027, 1, 1), at(2027, 7, 15)]) {
      expect(isSnowEnabled(now, false)).toBe(false);
    }
  });

  it('включённый конфиг работает по сезону', () => {
    expect(isSnowEnabled(at(2026, 12, 5), true)).toBe(true);
    expect(isSnowEnabled(at(2027, 7, 15), true)).toBe(false);
  });
});

describe('SNOW_CONFIG', () => {
  it('держит параметры оформления из постановки', () => {
    expect(SNOW_CONFIG).toMatchObject({
      flakeCount: 240,
      color: '#b7d3e8',
      radius: [0.35, 1.7],
      speed: [0.15, 0.65],
      wind: [-0.3, 0.5],
      opacity: [0.3, 0.7],
      season: {
        start: { month: 12, day: 1 },
        end: { month: 1, day: 14 },
      },
    });
  });

  it('в тестах выключен по умолчанию', () => {
    expect(SNOW_CONFIG.enabled).toBe(false);
  });
});
