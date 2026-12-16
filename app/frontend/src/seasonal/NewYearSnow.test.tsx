import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Снег рисуется на canvas через `requestAnimationFrame`; в jsdom его нет, а
// проверяем мы решение компонента — монтировать слой или нет.
vi.mock('react-snowfall', () => ({ default: () => null }));

const IN_SEASON = new Date(2026, 11, 5, 12, 0, 0);
const OUT_OF_SEASON = new Date(2027, 6, 15, 12, 0, 0);

type NewYearSnowComponent = typeof import('./NewYearSnow').NewYearSnow;

/**
 * Компонент читает конфиг на импорте модуля, поэтому переменные сборки
 * выставляются до загрузки свежей копии модуля.
 */
async function loadSnow(): Promise<NewYearSnowComponent> {
  vi.resetModules();
  const module = await import('./NewYearSnow');
  return module.NewYearSnow;
}

/** Подменяет системную настройку «уменьшить движение». */
function stubReducedMotion(reduced: boolean): void {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: reduced,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  }));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(IN_SEASON);
  vi.stubEnv('VITE_NEW_YEAR_SNOW', 'on');
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe('NewYearSnow', () => {
  it('в сезоне и при включённом конфиге рендерит слой снега', async () => {
    const NewYearSnow = await loadSnow();
    render(<NewYearSnow />);

    expect(screen.getByTestId('new-year-snow')).toBeInTheDocument();
  });

  it('вне сезона не рендерит ничего', async () => {
    vi.setSystemTime(OUT_OF_SEASON);
    const NewYearSnow = await loadSnow();
    render(<NewYearSnow />);

    expect(screen.queryByTestId('new-year-snow')).not.toBeInTheDocument();
  });

  it('при выключателе off не рендерит ничего', async () => {
    vi.stubEnv('VITE_NEW_YEAR_SNOW', 'off');
    const NewYearSnow = await loadSnow();
    render(<NewYearSnow />);

    expect(screen.queryByTestId('new-year-snow')).not.toBeInTheDocument();
  });

  it('при prefers-reduced-motion: reduce не рендерит ничего', async () => {
    stubReducedMotion(true);
    const NewYearSnow = await loadSnow();
    render(<NewYearSnow />);

    expect(screen.queryByTestId('new-year-snow')).not.toBeInTheDocument();
  });

  it('без явного включения в тестовом режиме не рендерит ничего', async () => {
    vi.stubEnv('VITE_NEW_YEAR_SNOW', '');
    const NewYearSnow = await loadSnow();
    render(<NewYearSnow />);

    expect(screen.queryByTestId('new-year-snow')).not.toBeInTheDocument();
  });
});
