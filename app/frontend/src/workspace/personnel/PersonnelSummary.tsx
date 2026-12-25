import type { PersonnelSummaryData } from '../../api/personnel';
import s from './PersonnelSummary.module.css';

type Metric = {
  label: string;
  value: number | null;
  series: number[];
  hint?: string;
};

function Trend({ series }: { series: number[] }) {
  const low = Math.min(...series);
  const height = Math.max(...series) - low;
  const points = series.map((n, i) => [
    series.length === 1 ? 50 : 2 + (i * 96) / (series.length - 1),
    height ? 24 - ((n - low) * 20) / height : 14,
  ]);
  const [x, y] = points[points.length - 1];
  return (
    <svg className={s.line} viewBox="0 0 100 28" aria-hidden="true">
      <polyline
        points={points.map((pt) => pt.join(',')).join(' ')}
        fill="none"
        stroke="currentColor"
        strokeLinejoin="round"
        strokeLinecap="round"
        strokeWidth="1.8"
      />
      <circle cx={x} cy={y} r="2" fill="currentColor" />
    </svg>
  );
}

export function SummaryTiles({ metrics }: { metrics: Metric[] }) {
  return (
    <div className={s.summary} role="group" aria-label="Сводка персонала">
      {metrics.map(({ label, value, series, hint }) => (
        <div className={s.tile} key={label} title={hint}>
          <span>{label}</span>
          <strong>{value ?? '—'}</strong>
          {series.length > 0 && <Trend series={series} />}
        </div>
      ))}
    </div>
  );
}

export function PersonnelSummary({
  summary,
  current,
  blocks,
}: {
  summary?: PersonnelSummaryData;
  current: number | null;
  blocks: number;
}) {
  const empty = { value: null, series: [] };
  return (
    <>
      <SummaryTiles
        metrics={[
          {
            label: 'Всего проживает',
            ...(summary?.residents ?? { value: current, series: [] }),
          },
          {
            label: 'Всего направлено за период',
            ...(summary?.directed ?? empty),
            hint: 'По датам плана заездов без отмен и неявок',
          },
          {
            label: 'Направлено на сегодня',
            ...(summary?.directed_today ?? empty),
            hint: 'По плану заездов на сегодня без отмен и неявок',
          },
          {
            label: 'Заселено за период',
            ...(summary?.settled ?? empty),
            hint: 'Подтверждённые заселения из «Притока» по дате заселения',
          },
          {
            label: 'Заканчивается вахта за сегодня',
            ...(summary?.ending_today ?? empty),
          },
        ]}
      />
      <div className={s.caption}>
        <span>Графики за выбранный период и за последние 7 дней для текущих показателей</span>
        <span>{blocks} / 20 блоков</span>
      </div>
    </>
  );
}
