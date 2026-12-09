import Snowfall from 'react-snowfall';

import type { SnowConfig } from './snowConfig';

/**
 * Сам снег — отдельный чанк.
 *
 * `react-snowfall` грузится лениво: сборка с `VITE_NEW_YEAR_SNOW=off` не тянет
 * его вовсе, а включённое оформление получает его после первого рендера
 * кабинета. Компонент держит только конфиг — решения «рисовать или нет»
 * принимает `NewYearSnow`.
 */
export function SnowfallLayer({ config }: { config: SnowConfig }): JSX.Element {
  return (
    <Snowfall
      snowflakeCount={config.flakeCount}
      color={config.color}
      radius={config.radius}
      speed={config.speed}
      wind={config.wind}
      opacity={config.opacity}
    />
  );
}
