import { useEffect, useRef, useState } from 'react';
import { useUnsavedChanges } from '../../components/useUnsavedChanges';

import { api, ApiError } from '../../api/client';
import type { InflowAction, InflowField, InflowRow } from '../../api/client';
import { Modal } from '../../components/Modal';
import type { DateRange } from '../dashboard/dates';
import { InflowEntryDialog } from './InflowEntryDialog';
import { EmployeeNameCell } from './EmployeeNameCell';
import { InflowActionDialog } from './InflowActionDialog';
import { CancelSettlementDialog } from './CancelSettlementDialog';
import { useTableSaves } from './tableColumnsContext';
import styles from './InflowTable.module.css';
import { DormitoryTableFrame } from './DormitoryTableFrame';
import { useDormitoryPages } from './useDormitoryPages';
import { ClearStandardListButton } from './ClearStandardListButton';
import {
  ColumnsControls,
  ConfiguredCells,
  ConfiguredHeaders,
  ConfiguredTable,
  TableColumnsProvider,
} from './ConfigurableColumns';

type FieldValue = string | number | null;
type RowAction = InflowAction | 'cancel';
const statusColumn = { id: 'inflow-status', label: 'Статус', sortable: false };

function InflowEntry({
  row,
  dormitoryId,
  onDelete,
  onAction,
}: {
  row: InflowRow;
  dormitoryId: string;
  onDelete: (row: InflowRow) => void;
  onAction: (row: InflowRow, action: RowAction) => void;
}): JSX.Element {
  const [draft, setDraft] = useState(row);
  const [shiftCountText, setShiftCountText] = useState(row.shift_count?.toString() ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const saved = useRef(row);
  useUnsavedChanges(JSON.stringify(draft) !== JSON.stringify(saved.current));
  const { trackSave, waitForRowSaves } = useTableSaves();
  const [preparing, setPreparing] = useState(false);
  const preparingRef = useRef(false);

  async function prepare(action: RowAction): Promise<void> {
    if (
      preparingRef.current ||
      (action === 'cancel' ? row.processed_as !== 'residents' : row.processed_as)
    )
      return;
    preparingRef.current = true;
    setPreparing(true);
    setError('');
    try {
      await waitForRowSaves(row.id);
      onAction(draft, action);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Сначала сохраните изменения строки.');
    } finally {
      preparingRef.current = false;
      setPreparing(false);
    }
  }

  function change(field: InflowField, value: FieldValue): void {
    setDraft((current) => ({ ...current, [field]: value }));
    setError('');
  }

  async function save(field: InflowField, value: FieldValue): Promise<boolean> {
    const key = `${row.id}:builtin:${field}`;
    if (value === saved.current[field]) {
      await trackSave(key, Promise.resolve());
      return true;
    }
    setSaving(true);
    setError('');
    try {
      const updated = await trackSave(key, api.updateInflowRow(dormitoryId, row.id, field, value));
      saved.current = {
        ...saved.current,
        [field]: updated[field],
        employee_id: updated.employee_id,
      };
      setDraft((current) => ({
        ...current,
        [field]: updated[field],
        employee_id: updated.employee_id,
      }));
      if (field === 'shift_count') setShiftCountText(updated.shift_count?.toString() ?? '');
      return true;
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось сохранить строку.');
      return false;
    } finally {
      setSaving(false);
    }
  }

  function textField(
    field: 'personnel_number' | 'citizenship' | 'notes',
    label: string,
  ): JSX.Element {
    const maxLength = { personnel_number: 40, citizenship: 120, notes: 5000 }[field];
    return (
      <input
        type="text"
        aria-label={`${label}, строка ${row.id}`}
        value={draft[field] ?? ''}
        maxLength={maxLength}
        onChange={(event) => change(field, event.target.value)}
        onBlur={() => void save(field, draft[field]?.trim() || null)}
      />
    );
  }

  return (
    <tr data-testid={`inflow-row-${row.id}`}>
      <ConfiguredCells
        row={row}
        emptyRowDraft={{ ...draft, shift_count: shiftCountText }}
        emptyRowDisabled={saving || preparing}
        extra={[
          {
            id: statusColumn.id,
            node: (
              <td>
                {row.processed_as === 'residents'
                  ? 'Заселён'
                  : row.processed_as === 'outflow'
                    ? 'В оттоке'
                    : 'Ожидает'}
              </td>
            ),
          },
        ]}
        fields={[
          'settlement_date',
          'personnel_number',
          'full_name',
          'citizenship',
          'notes',
          'shift_count',
          'action_check_in',
          'action_outflow',
          'action_cancel_settlement',
          'action_delete',
        ]}
      >
        <td>
          <input
            type="date"
            aria-label={`Дата заселения, строка ${row.id}`}
            value={draft.settlement_date ?? ''}
            onChange={(event) => {
              const value = event.target.value || null;
              change('settlement_date', value);
              void save('settlement_date', value);
            }}
          />
        </td>
        <td>{textField('personnel_number', 'Т/н')}</td>
        <td>
          <EmployeeNameCell
            dormitoryId={dormitoryId}
            tableKey="inflow"
            rowId={row.id}
            employeeId={draft.employee_id}
            fields={draft}
            onChange={(name) => change('full_name', name)}
            onSave={(name) => save('full_name', name.trim() || null)}
            beforeOpen={() => waitForRowSaves(row.id)}
            onLinked={(id) => {
              saved.current = { ...saved.current, employee_id: id };
              setDraft((current) => ({ ...current, employee_id: id }));
            }}
          />
        </td>
        <td>{textField('citizenship', 'Гражданство')}</td>
        <td>{textField('notes', 'Примечание')}</td>
        <td>
          <input
            type="text"
            inputMode="numeric"
            pattern="[0-9]*"
            className={styles.numeric}
            aria-label={`Кол-во смен, строка ${row.id}`}
            value={shiftCountText}
            onChange={(event) => {
              if (/^\d*$/.test(event.target.value)) {
                setShiftCountText(event.target.value);
                setError('');
              }
            }}
            onBlur={() => {
              if (shiftCountText !== '' && Number(shiftCountText) > 1_000_000) {
                setError('Количество смен должно быть не больше 1 000 000.');
                return;
              }
              void save('shift_count', shiftCountText === '' ? null : Number(shiftCountText));
            }}
          />
        </td>
        <td className={styles.actionCell}>
          {!row.processed_as && (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              disabled={saving || preparing}
              onClick={() => void prepare('settle')}
            >
              Заселить
            </button>
          )}
        </td>
        <td className={styles.actionCell}>
          {!row.processed_as && (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              disabled={saving || preparing}
              onClick={() => void prepare('outflow')}
            >
              В отток
            </button>
          )}
        </td>
        <td className={styles.actionCell}>
          {row.processed_as === 'residents' && (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              disabled={saving || preparing}
              onClick={() => void prepare('cancel')}
            >
              Отменить заселение
            </button>
          )}
        </td>
        <td className={styles.actionCell}>
          {!row.processed_as && (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              aria-busy={saving}
              disabled={saving}
              onClick={() => onDelete(draft)}
            >
              Удалить
            </button>
          )}
          {(saving || error) && (
            <span role={error ? 'alert' : 'status'} className={error ? styles.error : undefined}>
              {error || 'Сохраняем…'}
            </span>
          )}
        </td>
      </ConfiguredCells>
    </tr>
  );
}

function InflowContent({
  dormitoryId,
  range,
}: {
  dormitoryId: string;
  range: DateRange;
}): JSX.Element {
  const [rows, setRows] = useState<InflowRow[]>([]);
  const [hasData, setHasData] = useState(false);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<InflowRow | null>(null);
  const [removing, setRemoving] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const pager = useDormitoryPages(
    dormitoryId,
    `${range.from}:${range.to}`,
    () => setAttempt((n) => n + 1),
    setError,
  );
  const { options: pagingOptions, setInfo } = pager;
  const [processing, setProcessing] = useState<{ row: InflowRow; action: RowAction } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    void api
      .inflow(dormitoryId, range.from, range.to, pagingOptions, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) {
          setRows(result.rows);
          setInfo({ page: result.page, total: result.total });
          setHasData(true);
          setStatus('ready');
          setError('');
        }
      })
      .catch((caught) => {
        if (!controller.signal.aborted) {
          setError(caught instanceof ApiError ? caught.message : 'Не удалось загрузить приток.');
          setStatus('error');
        }
      });
    return () => controller.abort();
  }, [dormitoryId, range.from, range.to, attempt, pagingOptions, setInfo]);

  function add(): void {
    setAdding(true);
  }

  async function remove(): Promise<void> {
    if (!deleting) return;
    setRemoving(true);
    setError('');
    try {
      await api.deleteInflowRow(dormitoryId, deleting.id);
      setRows((current) => current.filter((row) => row.id !== deleting.id));
      setAttempt((value) => value + 1);
      setDeleting(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось удалить строку.');
    } finally {
      setRemoving(false);
    }
  }

  function applyRow(updated: InflowRow): void {
    setRows((current) => current.map((row) => (row.id === updated.id ? updated : row)));
    setProcessing(null);
  }

  return (
    <DormitoryTableFrame
      className={styles.page}
      data-testid="dormitory-inflow"
      heading={<h2>Приток</h2>}
      paging={hasData && { pager, loading: status === 'loading', label: 'ФИО или табельный номер' }}
      secondary={
        <>
          <ColumnsControls />
          <ClearStandardListButton
            dormitoryId={dormitoryId}
            section="inflow"
            title="Приток"
            disabled={status !== 'ready' || adding || removing}
            onCleared={() => {
              setStatus('loading');
              setAttempt((value) => value + 1);
            }}
          />
        </>
      }
      addRow={
        <button
          type="button"
          className="btn btn--primary btn--compact"
          aria-busy={adding}
          disabled={adding || status !== 'ready'}
          onClick={() => void add()}
        >
          {adding ? 'Добавляем…' : '+ Добавить строку'}
        </button>
      }
    >
      {processing?.action === 'cancel' ? (
        <CancelSettlementDialog
          dormitoryId={dormitoryId}
          row={processing.row}
          onClose={() => setProcessing(null)}
          onCancelled={applyRow}
        />
      ) : (
        processing && (
          <InflowActionDialog
            dormitoryId={dormitoryId}
            row={processing.row}
            action={processing.action}
            onClose={() => setProcessing(null)}
            onProcessed={applyRow}
          />
        )
      )}
      {adding && (
        <InflowEntryDialog
          dormitoryId={dormitoryId}
          month={`${range.from.slice(0, 7)}-01`}
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            pager.changePage(1);
            setAttempt((n) => n + 1);
          }}
        />
      )}
      {status === 'loading' && <p role="status">Загружаем приток…</p>}
      {status === 'error' && (
        <p role="alert">
          {error}{' '}
          <button
            className="link-button"
            type="button"
            onClick={() => {
              setStatus('loading');
              setAttempt((value) => value + 1);
            }}
          >
            Повторить
          </button>
        </p>
      )}
      {error && status === 'ready' && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      {hasData && (
        <div className={styles.tableScroll}>
          <ConfiguredTable
            className={styles.table}
            trailing={[statusColumn]}
            {...pager.tableProps}
            onEmptyRowDeleted={(id) => {
              setRows((current) => current.filter((item) => item.id !== id));
              setAttempt((value) => value + 1);
            }}
          >
            <thead>
              <tr>
                <ConfiguredHeaders
                  extra={[{ id: statusColumn.id, node: <th scope="col">{statusColumn.label}</th> }]}
                />
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <InflowEntry
                  key={`${row.id}:${row.processed_as ?? ''}`}
                  row={row}
                  dormitoryId={dormitoryId}
                  onDelete={setDeleting}
                  onAction={(row, action) => setProcessing({ row, action })}
                />
              ))}
            </tbody>
          </ConfiguredTable>
          {rows.length === 0 && (
            <p className={styles.empty}>За выбранный период записей пока нет.</p>
          )}
        </div>
      )}
      {deleting && (
        <Modal
          title="Удалить строку притока?"
          testId="delete-inflow-modal"
          onClose={() => setDeleting(null)}
          closeDisabled={removing}
        >
          <p>
            {deleting.full_name ? `Запись «${deleting.full_name}»` : 'Эта строка'} будет удалена без
            возможности восстановления.
          </p>
          {error && (
            <p role="alert" className={styles.error}>
              {error}
            </p>
          )}
          <div className="dialog-actions">
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              disabled={removing}
              onClick={() => setDeleting(null)}
            >
              Отмена
            </button>
            <button
              type="button"
              className="btn btn--danger btn--compact"
              aria-busy={removing}
              disabled={removing}
              onClick={() => void remove()}
            >
              Удалить строку
            </button>
          </div>
        </Modal>
      )}
    </DormitoryTableFrame>
  );
}

export function InflowTable(props: { dormitoryId: string; range: DateRange }): JSX.Element {
  return (
    <TableColumnsProvider key={props.dormitoryId} dormitoryId={props.dormitoryId} table="inflow">
      <InflowContent {...props} />
    </TableColumnsProvider>
  );
}
