import { useEffect, useState } from 'react';

/** Период фонового обновления ревизии страницы и рамки поверхности. */
export const FRAME_REFRESH_MS = 60_000;

/** Период фонового обновления дашборда: тяжёлый запрос, раз в 5 минут (#393). */
export const DASHBOARD_REFRESH_MS = 5 * 60_000;

/**
 * Окно дедупликации возврата на вкладку: `focus` и `visibilitychange` приходят
 * парой на один возврат, и второй вызов не должен слать ещё один запрос (#393).
 */
const FOCUS_DEDUPE_MS = 5_000;

export type PageRefreshOptions = {
  /**
   * Обновляться по таймеру, а не только по действию. По умолчанию включено:
   * остальные экраны (дашборд, статистика, история, готовность отчёта) ждут тика.
   * Персонал выключает его и тикает отдельной ревизией рамки (#251).
   */
  timer?: boolean;
  /** Период тика; по умолчанию общий FRAME_REFRESH_MS (60 с). */
  intervalMs?: number;
};

/**
 * Обновление по действию: возврат на вкладку и фокус окна, плюс таймер по умолчанию.
 *
 * Персонал отключает таймер (`{ timer: false }`): раньше эта же ревизия каждую минуту
 * перезапрашивала страницу сотрудников вместе с рамкой, и открытая вкладка без действий
 * стоила полной сборки карточек — шесть запросов там, где клиент сделал три. У него
 * тикает только `useFrameRefresh`.
 */
export function usePageRefresh({
  timer = true,
  intervalMs = FRAME_REFRESH_MS,
}: PageRefreshOptions = {}): number {
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let lastEvent: 'focus' | 'visibilitychange' | 'timer' | null = null;
    let lastTime = -Infinity;
    const refresh = (source: 'focus' | 'visibilitychange' | 'timer'): void => {
      if (document.visibilityState !== 'visible') return;
      const now = Date.now();
      // Возврат на вкладку приходит парой focus + visibilitychange: второй вызов
      // той же пары в пределах окна не должен слать ещё один запрос (#393).
      const duplicatePair =
        source !== 'timer' &&
        lastEvent !== null &&
        lastEvent !== 'timer' &&
        lastEvent !== source &&
        now - lastTime < FOCUS_DEDUPE_MS;
      if (duplicatePair) return;
      lastEvent = source;
      lastTime = now;
      setRevision((value) => value + 1);
    };
    const onFocus = (): void => refresh('focus');
    const onVisibilityChange = (): void => refresh('visibilitychange');
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisibilityChange);
    const interval = timer ? window.setInterval(() => refresh('timer'), intervalMs) : undefined;
    return () => {
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisibilityChange);
      if (interval !== undefined) window.clearInterval(interval);
    };
  }, [timer, intervalMs]);
  return revision;
}

/**
 * Обновление поверхности по таймеру — только рамка, без карточек списка (#251).
 *
 * Рамка запрашивается как `GET /api/personnel?employees=none`: в ней общежития,
 * настройки, сводка `counts` и превью блоков, но нет массива сотрудников. Страница
 * сотрудников и её счётчики на этот тик не перезапрашиваются — они обновляются по
 * фокусу и после сохранений.
 */
export function useFrameRefresh(intervalMs = FRAME_REFRESH_MS): number {
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') setRevision((value) => value + 1);
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return revision;
}
