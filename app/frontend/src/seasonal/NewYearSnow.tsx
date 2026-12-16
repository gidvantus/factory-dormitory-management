import { Suspense, lazy } from 'react';

import { SNOW_CONFIG, isSnowEnabled } from './snowConfig';
import { usePrefersReducedMotion } from './usePrefersReducedMotion';

/**
 * Выключатель известен уже на сборке: при `off` ленивый импорт снега
 * недостижим, и `react-snowfall` в бандл не попадает.
 */
const SNOW_DISABLED_AT_BUILD = import.meta.env.VITE_NEW_YEAR_SNOW === 'off';

const SnowfallLayer = SNOW_DISABLED_AT_BUILD
  ? null
  : lazy(async () => {
      const module = await import('./SnowfallLayer');
      return { default: module.SnowfallLayer };
    });

/**
 * Снегопад на весь экран кабинета (#330).
 *
 * Слой декоративный и необязательный: при выключенном конфиге, вне сезона и при
 * `prefers-reduced-motion: reduce` компонент не рендерит ничего — canvas и
 * `requestAnimationFrame` не поднимаются вовсе. Слой лежит в `z-index` ниже
 * бокового меню и модальных окон и не ловит клики (`pointer-events: none`),
 * поэтому снег виден на фоне, но не мешает работе с интерфейсом.
 *
 * Положение и прозрачность слоя задаёт `snow.css`: он глобальный, потому что
 * монтируется в оболочку кабинета рядом с модульными стилями.
 */
export function NewYearSnow(): JSX.Element | null {
  const prefersReducedMotion = usePrefersReducedMotion();

  if (prefersReducedMotion || !isSnowEnabled(new Date()) || SnowfallLayer === null) return null;

  return (
    <div className="new-year-snow" aria-hidden="true" data-testid="new-year-snow">
      <Suspense fallback={null}>
        <SnowfallLayer config={SNOW_CONFIG} />
      </Suspense>
    </div>
  );
}
