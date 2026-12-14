import { useEffect, useRef } from 'react';
import { DASHBOARD_SUMMARY_METRICS, DEFAULT_DASHBOARD_SUMMARY } from '../../api/dashboardBlocks';
import type {
  DashboardSummaryMetric,
  DashboardSummaryReportSource,
  DashboardSummarySettings,
  DashboardSummarySource,
} from '../../api/dashboardBlocks';
import { selectedSummaryReportSources, summarySourceKey } from './summaryModel';
import styles from './DashboardSummarySettingsForm.module.css';

function MetricSelect({
  label,
  value,
  unavailable,
  reportOptions,
  onChange,
}: {
  label: string;
  value: DashboardSummarySource;
  unavailable?: DashboardSummarySource;
  reportOptions: ReadonlyMap<string, DashboardSummaryReportSource>;
  onChange: (metric: DashboardSummarySource) => void;
}): JSX.Element {
  const unavailableKey = unavailable === undefined ? undefined : summarySourceKey(unavailable);
  return (
    <label className={styles.field}>
      {label}
      <select
        value={summarySourceKey(value)}
        onChange={(event) => {
          const key = event.target.value;
          const source = reportOptions.get(key);
          if (source) onChange(source);
          else if (Object.hasOwn(DASHBOARD_SUMMARY_METRICS, key))
            onChange(key as DashboardSummaryMetric);
        }}
      >
        <optgroup label="Основные показатели">
          {Object.entries(DASHBOARD_SUMMARY_METRICS).map(([key, name]) => (
            <option key={key} value={key} disabled={key === unavailableKey}>
              {name}
            </option>
          ))}
        </optgroup>
        {reportOptions.size > 0 && (
          <optgroup label="Общий отчёт">
            {[...reportOptions].map(([key, source]) => (
              <option key={key} value={key} disabled={key === unavailableKey}>
                {source.name}
              </option>
            ))}
          </optgroup>
        )}
      </select>
    </label>
  );
}

export function DashboardSummarySettingsForm({
  id,
  draft,
  saving = false,
  error,
  reportRows = [],
  reportStatus,
  onRetryReports,
  onChange,
  onCancel,
  onSave,
}: {
  id: string;
  draft: DashboardSummarySettings;
  saving?: boolean;
  error?: string;
  reportRows?: DashboardSummaryReportSource[];
  reportStatus?: { text: string; error?: boolean };
  onRetryReports?: () => void;
  onChange: (settings: DashboardSummarySettings) => void;
  onCancel: () => void;
  onSave: () => void;
}): JSX.Element {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), []);
  const reportOptions = new Map(
    [...reportRows]
      .sort((a, b) => a.name.localeCompare(b.name, 'ru'))
      .map((source) => [summarySourceKey(source), source]),
  );
  for (const source of selectedSummaryReportSources(draft)) {
    reportOptions.set(summarySourceKey(source), source);
  }

  return (
    <form
      className={styles.settings}
      id={id}
      aria-labelledby={`${id}-title`}
      onSubmit={(event) => {
        event.preventDefault();
        onSave();
      }}
    >
      <div className={styles.settingsHeader}>
        <h2 id={`${id}-title`} ref={heading} tabIndex={-1}>
          Настройки сводки
        </h2>
        <p>Изменения сразу видны в блоке выше.</p>
      </div>
      {reportStatus && (
        <p
          className={reportStatus.error ? styles.error : styles.reportStatus}
          role={reportStatus.error ? 'alert' : 'status'}
        >
          {reportStatus.text}{' '}
          {reportStatus.error && onRetryReports && (
            <button type="button" className="link-button" onClick={onRetryReports}>
              Повторить
            </button>
          )}
        </p>
      )}
      <div className={styles.fieldGroups}>
        <fieldset disabled={saving}>
          <legend>Верхняя сводка</legend>
          <label className={styles.field}>
            Заголовок
            <input
              value={draft.title}
              maxLength={70}
              onChange={(event) => onChange({ ...draft, title: event.target.value })}
            />
          </label>
          <MetricSelect
            label="Главный показатель"
            value={draft.primary}
            reportOptions={reportOptions}
            onChange={(primary) => onChange({ ...draft, primary })}
          />
          <MetricSelect
            label="Показатель рядом с текучкой"
            value={draft.chart}
            reportOptions={reportOptions}
            onChange={(chart) => onChange({ ...draft, chart })}
          />
        </fieldset>
        <fieldset disabled={saving}>
          <legend>Два показателя в карточке</legend>
          <label className={styles.field}>
            Название карточки
            <input
              value={draft.movement_title}
              maxLength={50}
              onChange={(event) => onChange({ ...draft, movement_title: event.target.value })}
            />
          </label>
          <MetricSelect
            label="Первый показатель"
            value={draft.movement[0]}
            unavailable={draft.movement[1]}
            reportOptions={reportOptions}
            onChange={(first) => onChange({ ...draft, movement: [first, draft.movement[1]] })}
          />
          <MetricSelect
            label="Второй показатель"
            value={draft.movement[1]}
            unavailable={draft.movement[0]}
            reportOptions={reportOptions}
            onChange={(second) => onChange({ ...draft, movement: [draft.movement[0], second] })}
          />
        </fieldset>
      </div>
      <div className={styles.visibility}>
        <label>
          <input
            type="checkbox"
            checked={draft.show_charts}
            disabled={saving}
            onChange={(event) => onChange({ ...draft, show_charts: event.target.checked })}
          />{' '}
          Показывать мини-графики
        </label>
        <label>
          <input
            type="checkbox"
            checked={draft.show_reports}
            disabled={saving}
            onChange={(event) => onChange({ ...draft, show_reports: event.target.checked })}
          />{' '}
          Показывать «Отчёты сегодня»
        </label>
      </div>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <div className={styles.actions}>
        <button
          type="button"
          className={styles.resetButton}
          disabled={saving}
          onClick={() => onChange(DEFAULT_DASHBOARD_SUMMARY)}
        >
          Вернуть исходный вид
        </button>
        <button
          type="button"
          className="btn btn--ghost btn--compact"
          onClick={onCancel}
          disabled={saving}
        >
          Отмена
        </button>
        <button type="submit" className="btn btn--primary btn--compact" disabled={saving}>
          {saving ? 'Сохраняем…' : 'Сохранить настройки'}
        </button>
      </div>
    </form>
  );
}
