import { useId, useRef, useState } from 'react';
import { DEFAULT_DASHBOARD_SUMMARY } from '../../api/dashboardBlocks';
import type { DashboardSummaryMetric, DashboardSummarySettings } from '../../api/dashboardBlocks';
import { WorkspaceIcon } from '../../workspace/WorkspaceIcon';
import { DashboardSummaryPreview } from '../../workspace/dashboard/DashboardSummary';
import { DashboardSummarySettingsForm } from '../../workspace/dashboard/DashboardSummarySettingsForm';
import { EMPTY_DASHBOARD } from '../../workspace/dashboard/data';
import type { DashboardData } from '../../workspace/dashboard/data';
import styles from './OverviewSummaryLab.module.css';

const demoDate = '2026-12-14';
const range = { from: '2026-12-03', to: demoDate };
const values: Record<DashboardSummaryMetric, number[]> = {
  residents: [408, 411, 416, 415, 420, 429, 426, 424, 432, 434, 431, 428],
  attendance: [381, 385, 391, 389, 394, 392, 375, 369, 389, 386, 379, 387],
  inflow: [7, 9, 6, 8, 12, 16, 5, 6, 10, 9, 13, 11],
  outflow: [3, 5, 5, 7, 4, 8, 6, 4, 7, 11, 5, 6],
  turnover: [2, 1, 3, 5, 2, 4, 2, 3, 4, 4, 2, 5],
  staffing: [0.85, 0.88, 0.9, 0.89, 0.91, 0.92, 0.89, 0.9, 0.93, 0.92, 0.91, 0.94],
};

const demo: DashboardData = {
  ...EMPTY_DASHBOARD,
  reportDate: demoDate,
  snapshotDate: demoDate,
  summaryMetrics: Object.fromEntries(
    Object.entries(values).map(([metric, figures]) => [
      metric,
      {
        value: figures.at(-1) ?? null,
        display_percent: metric === 'staffing',
        daily: figures.map((value, index) => ({
          date: '2026-12-' + String(index + 3).padStart(2, '0'),
          value,
        })),
      },
    ]),
  ),
  dormitories: Array.from({ length: 17 }, (_, index) => ({
    id: String(index + 1),
    name: 'Общежитие ' + (index + 1),
    residents: null,
    attendance: null,
    turnover: null,
    vacancies: null,
    report_readiness: {
      report_date: demoDate,
      is_ready: index < 11,
      confirmed_at: null,
      confirmed_by: null,
    },
  })),
};

const storageKey = 'domovoy-overview-summary-lab-v2';

function initialSettings(): DashboardSummarySettings {
  try {
    const stored = localStorage.getItem(storageKey);
    return stored ? (JSON.parse(stored) as DashboardSummarySettings) : DEFAULT_DASHBOARD_SUMMARY;
  } catch {
    return DEFAULT_DASHBOARD_SUMMARY;
  }
}

export function OverviewSummaryLab(): JSX.Element {
  const [saved, setSaved] = useState(initialSettings);
  const [draft, setDraft] = useState<DashboardSummarySettings | null>(null);
  const [message, setMessage] = useState('');
  const settingsButton = useRef<HTMLButtonElement>(null);
  const formId = useId();

  const close = (): void => {
    setDraft(null);
    settingsButton.current?.focus();
  };

  const save = (): void => {
    if (!draft) return;
    const next = {
      ...draft,
      title: draft.title.trim() || DEFAULT_DASHBOARD_SUMMARY.title,
      movement_title: draft.movement_title.trim() || DEFAULT_DASHBOARD_SUMMARY.movement_title,
    };
    setSaved(next);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
      setMessage('Настройки сохранены в этом браузере');
    } catch {
      setMessage('Настройки применены к предпросмотру');
    }
    close();
  };

  return (
    <main className={styles.page}>
      <div className={styles.brand}>
        <span>
          <WorkspaceIcon name="house" />
        </span>
        Домовой
      </div>
      <header className={styles.header}>
        <div>
          <h1>Сводка «Обзора»</h1>
          <p>Тестовая страница с демонстрационными данными</p>
        </div>
        <button
          className="btn btn--ghost btn--compact"
          type="button"
          ref={settingsButton}
          aria-expanded={draft !== null}
          aria-controls={draft ? formId : undefined}
          onClick={() => {
            setMessage('');
            if (draft) close();
            else setDraft(saved);
          }}
        >
          {draft ? 'Закрыть настройки' : 'Настроить сводку'}
        </button>
      </header>
      <DashboardSummaryPreview
        data={demo}
        range={range}
        snapshot={demoDate}
        loading={false}
        settings={draft ?? saved}
      />
      <p className={styles.status} role="status">
        {message}
      </p>
      {draft && (
        <DashboardSummarySettingsForm
          id={formId}
          draft={draft}
          onChange={setDraft}
          onCancel={close}
          onSave={save}
        />
      )}
    </main>
  );
}
