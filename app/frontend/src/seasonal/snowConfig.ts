/**
 * Конфиг новогоднего оформления кабинета (#330).
 *
 * Оформление — декоративный слой: у него нет ни ручки API, ни настройки
 * организации, только сборный выключатель `VITE_NEW_YEAR_SNOW`. Поэтому весь
 * конфиг живёт одним объектом, а `NewYearSnow` читает его поля без пересчёта.
 *
 * Сезон повторяется каждый год: 1 декабря — 14 января включительно. Границы
 * хранятся месяцами и днями, а не датами: год в них не нужен и только путал бы
 * проверку «сейчас в сезоне или нет».
 */
export interface SnowSeasonBoundary {
  /** Месяц от 1 (январь) до 12 (декабрь). */
  month: number;
  /** День месяца от 1 до 31. */
  day: number;
}

export interface SnowSeason {
  /** Начало сезона включительно. */
  start: SnowSeasonBoundary;
  /** Конец сезона включительно; может быть в следующем году. */
  end: SnowSeasonBoundary;
}

export interface SnowConfig {
  /** Выключатель из сборки: `VITE_NEW_YEAR_SNOW=off` гасит снег и шапки. */
  enabled: boolean;
  season: SnowSeason;
  flakeCount: number;
  color: string;
  radius: [number, number];
  speed: [number, number];
  wind: [number, number];
  opacity: [number, number];
}

/**
 * Включатель снега из переменной сборки.
 *
 * `off` выключает всегда, `on` включает даже в тестах, а без значения всё
 * решает окружение: в продукте снег идёт, в `test` — нет. Тестовый режим выключен
 * по умолчанию, чтобы jsdom не поднимал canvas и `requestAnimationFrame`
 * в чужих тестах кабинета.
 */
function resolveEnabled(raw: string | undefined): boolean {
  if (raw === 'off') return false;
  if (raw === 'on') return true;
  return import.meta.env.MODE !== 'test';
}

export const SNOW_CONFIG: SnowConfig = {
  enabled: resolveEnabled(import.meta.env.VITE_NEW_YEAR_SNOW),
  season: {
    start: { month: 12, day: 1 },
    end: { month: 1, day: 14 },
  },
  flakeCount: 240,
  color: '#b7d3e8',
  radius: [0.35, 1.7],
  speed: [0.15, 0.65],
  wind: [-0.3, 0.5],
  opacity: [0.3, 0.7],
};

/** Месяц и день одной строкой `ММДД` — так их сравнивает сезон. */
function monthDay(boundary: SnowSeasonBoundary): number {
  return boundary.month * 100 + boundary.day;
}

/**
 * Дата внутри сезона? Сезон переходит через Новый год, поэтому сравнение идёт
 * по двум лучам: до 14 января или с 1 декабря.
 */
export function isSnowSeason(now: Date, season: SnowSeason = SNOW_CONFIG.season): boolean {
  const today = (now.getMonth() + 1) * 100 + now.getDate();
  const start = monthDay(season.start);
  const end = monthDay(season.end);
  return start <= end ? today >= start && today <= end : today >= start || today <= end;
}

/** Оформление включено, если сборка его не выключила **и** сейчас сезон. */
export function isSnowEnabled(
  now: Date = new Date(),
  enabled: boolean = SNOW_CONFIG.enabled,
): boolean {
  return enabled && isSnowSeason(now);
}
