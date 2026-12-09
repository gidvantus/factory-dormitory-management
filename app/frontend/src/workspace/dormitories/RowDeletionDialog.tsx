import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { api, ApiError, waitForDormitoryWrites } from '../../api/client';
import type {
  RowDeletionEffect,
  RowDeletionMode,
  RowDeletionPreview,
  TableKey,
} from '../../api/client';
import { Modal, ModalCancelButton } from '../../components/Modal';
import { formatDate } from '../dashboard/dates';
import { useTableSaves } from './tableColumnsContext';
import styles from './TransferResidentDialog.module.css';

const labels: Record<RowDeletionMode, string> = {
  delete: 'Удалить строку',
  delete_inflow_only: 'Удалить только строку притока',
  cancel_departure: 'Отменить выезд',
  delete_stay: 'Удалить проживание целиком',
};

const tableNames = new Map([
  ['residents', 'Проживающие'],
  ['inflow', 'Приток'],
  ['outflow', 'Отток'],
  ['advance', 'На аванс'],
  ['settlement', 'На расчёт'],
  ['archive', 'Архив'],
  ['resident_history', 'История проживания'],
  ['places', 'Размещение персонала'],
  ['report', 'Общий отчёт'],
  ['overview', 'Обзор'],
  ['arrival_plan', 'План заездов'],
  ['cell_links', 'Связи между таблицами'],
]);

const operations = {
  delete: 'Удаление',
  restore: 'Восстановление',
  update: 'Обновление',
};

function dates({ from_date: from, to_date: to }: RowDeletionEffect): string {
  if (from && to) return from === to ? formatDate(from) : `${formatDate(from)} — ${formatDate(to)}`;
  if (from) return `с ${formatDate(from)}`;
  return to ? `по ${formatDate(to)}` : '';
}

export function RowDeletionDialog({
  dormitoryId,
  table,
  rowId,
  title,
  testId,
  onClose,
  onDeleted,
}: {
  dormitoryId: string;
  table: TableKey;
  rowId: number;
  title: string;
  testId: string;
  onClose: () => void;
  onDeleted: (id: number) => void;
}): JSX.Element {
  const { waitForRowSaves } = useTableSaves();
  const [preview, setPreview] = useState<RowDeletionPreview | null>(null);
  const [mode, setMode] = useState<RowDeletionMode | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const submitting = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setPreview(null);
    setMode(null);
    void waitForRowSaves(rowId)
      .then(() => waitForDormitoryWrites(dormitoryId))
      .then(() => {
        if (!controller.signal.aborted)
          return api.previewRowDeletion(dormitoryId, table, rowId, controller.signal);
      })
      .then((result) => {
        if (controller.signal.aborted || !result) return;
        setPreview(result);
        if (result.options.length === 1) setMode(result.options[0].mode);
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted)
          setError(
            caught instanceof ApiError ? caught.message : 'Не удалось проверить связанные записи.',
          );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [dormitoryId, table, rowId, waitForRowSaves, attempt]);

  const selected = preview?.options.find((option) => option.mode === mode);
  const offersInflowOnly =
    table === 'inflow' && preview?.options.some((option) => option.mode === 'delete_inflow_only');
  async function confirm(): Promise<void> {
    if (!selected?.preview_token || selected.blocked_reason || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError('');
    try {
      await waitForRowSaves(rowId);
      await waitForDormitoryWrites(dormitoryId);
      await api.deleteTableRow(dormitoryId, table, rowId, selected.mode, selected.preview_token);
      onDeleted(rowId);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось выполнить действие.');
      if (caught instanceof ApiError && caught.status === 409) {
        setPreview(null);
        setAttempt((value) => value + 1);
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return createPortal(
    <Modal title={title} testId={testId} onClose={onClose} closeDisabled={busy}>
      <div className={styles.summary}>
        {preview?.row_label && <p>{preview.row_label}</p>}
        {loading && <p role="status">Проверяем связанные записи…</p>}
        {preview && preview.options.length > 1 && (
          <fieldset className={styles.columnMappings} disabled={busy}>
            <legend>Выберите действие</legend>
            {preview.options.map((option) => (
              <label key={option.mode}>
                <span className={styles.confirmation}>
                  <input
                    type="radio"
                    name={`${testId}-mode`}
                    checked={mode === option.mode}
                    disabled={!!option.blocked_reason || !option.preview_token}
                    onChange={() => setMode(option.mode)}
                  />
                  {offersInflowOnly && option.mode === 'delete'
                    ? 'Удалить строку и связанное проживание'
                    : labels[option.mode]}
                </span>
                {option.blocked_reason && <small>{option.blocked_reason}</small>}
              </label>
            ))}
          </fieldset>
        )}
        {preview?.options.length === 0 && <p>Для этой строки нет доступных действий.</p>}
        {selected?.blocked_reason && <p role="alert">{selected.blocked_reason}</p>}
        {selected && selected.effects.length > 0 && (
          <div className={styles.warning}>
            <strong>Какие записи затронет действие</strong>
            <ul>
              {selected.effects.map((effect, index) => {
                const period = dates(effect);
                return (
                  <li key={index}>
                    {operations[effect.operation]} · {tableNames.get(effect.table) ?? effect.table}{' '}
                    ({effect.dormitory_name}) · {effect.count}
                    {period && ` · ${period}`}
                  </li>
                );
              })}
            </ul>
          </div>
        )}
        {selected?.warnings?.map((warning) => (
          <p key={warning}>{warning}</p>
        ))}
        {error && <p role="alert">{error}</p>}
        {error && !preview && !loading && (
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setError('');
              setAttempt((value) => value + 1);
            }}
          >
            Повторить проверку
          </button>
        )}
        <div className={styles.actions}>
          <ModalCancelButton className="btn btn--ghost btn--compact" disabled={busy} />
          <button
            type="button"
            className="btn btn--danger btn--compact"
            aria-busy={busy}
            disabled={loading || busy || !selected?.preview_token || !!selected.blocked_reason}
            onClick={() => void confirm()}
          >
            {busy ? 'Выполняем…' : selected ? labels[selected.mode] : 'Подтвердить'}
          </button>
        </div>
      </div>
    </Modal>,
    document.body,
  );
}
