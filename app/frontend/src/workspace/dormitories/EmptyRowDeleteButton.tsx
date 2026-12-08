import { useRef, useState } from 'react';
import { api, ApiError, waitForDormitoryWrites } from '../../api/client';
import type { CellFillRow, CellValue } from '../../api/client';
import { WorkspaceIcon } from '../WorkspaceIcon';
import { useColumns } from './tableColumnsContext';
import styles from './ConfigurableColumns.module.css';

type EmptyRowCandidate = CellFillRow & {
  custom_values?: Record<string, CellValue>;
  calendar_values?: Record<string, string>;
};

const metadata = new Set([
  'id',
  'dormitory_id',
  'tab_id',
  'created_at',
  'updated_at',
  'history_started_on',
  'kind',
  'custom_values',
  'calendar_values',
  'fill_selections',
  'fill_values',
  'fill_errors',
]);

function hasValue(value: unknown): boolean {
  return value != null && (typeof value !== 'string' || value.trim() !== '');
}

function hasRowData(row: object): boolean {
  return Object.entries(row).some(([field, value]) => !metadata.has(field) && hasValue(value));
}

function isEmpty(
  row: EmptyRowCandidate,
  values: Record<string, CellValue>,
  resolved: CellFillRow,
  draft?: object,
): boolean {
  if (
    hasRowData(row) ||
    (draft && hasRowData(draft)) ||
    Object.keys(resolved.fill_selections ?? {}).length ||
    Object.values(resolved.fill_values ?? {}).some(hasValue) ||
    Object.values(resolved.fill_errors ?? {}).some(hasValue)
  )
    return false;
  const cells: Record<string, CellValue> = { ...row.custom_values };
  for (const [day, value] of Object.entries(row.calendar_values ?? {})) cells[`day:${day}`] = value;
  const prefix = `${row.id}:`;
  for (const [key, value] of Object.entries(values)) {
    if (key.startsWith(prefix)) cells[key.slice(prefix.length)] = value;
  }
  return !Object.values(cells).some(hasValue);
}

export function EmptyRowDeleteButton({
  row,
  draft,
  disabled,
  onDeleted,
}: {
  row: EmptyRowCandidate;
  draft?: object;
  disabled: boolean;
  onDeleted: (id: number) => void;
}): JSX.Element | null {
  const { dormitoryId, table, values, fillRows, dirtyCells, waitForRowSaves } = useColumns();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const deleting = useRef(false);
  const hasDraft = [...(dirtyCells ?? [])].some((key) => key.startsWith(`${row.id}:`));
  const allowed = !hasDraft && isEmpty(row, values, fillRows?.[row.id] ?? row, draft);

  async function remove(): Promise<void> {
    if (!allowed || disabled || deleting.current) return;
    deleting.current = true;
    setBusy(true);
    setError('');
    try {
      await waitForRowSaves(row.id);
      await waitForDormitoryWrites(dormitoryId);
      await api.deleteEmptyRow(dormitoryId, table, row.id);
      onDeleted(row.id);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось удалить пустую строку.');
    } finally {
      deleting.current = false;
      setBusy(false);
    }
  }

  if (!allowed && !error) return null;
  return (
    <>
      {allowed && (
        <button
          type="button"
          className="btn btn--danger-text btn--compact"
          aria-label={`Удалить пустую строку ${row.id}`}
          title="Удалить пустую строку"
          aria-busy={busy}
          disabled={busy || disabled}
          onClick={() => void remove()}
        >
          <WorkspaceIcon name="trash" />
        </button>
      )}
      {error && (
        <small role="alert" className={styles.error}>
          {error}
        </small>
      )}
    </>
  );
}
