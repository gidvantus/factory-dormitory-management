import { useContext, useEffect, useRef, useState } from 'react';
import { useUnsavedChanges } from '../../components/useUnsavedChanges';

import { api, ApiError, waitForDormitoryWrites } from '../../api/client';
import type { PaymentField, PaymentKind, PaymentRow } from '../../api/client';
import { Modal } from '../../components/Modal';
import type { DateRange } from '../dashboard/dates';
import styles from './PaymentsTable.module.css';
import { DormitoryTableFrame } from './DormitoryTableFrame';
import { tablePage, useDormitoryPages } from './useDormitoryPages';
import { TableLayoutContext } from './tableLayoutContext';
import { WorkspaceIcon } from '../WorkspaceIcon';
import {
  ColumnsControls,
  ConfiguredCells,
  ConfiguredHeaders,
  ConfiguredTable,
  TableColumnsProvider,
} from './ConfigurableColumns';

function PaymentEntry({
  row,
  kind,
  dormitoryId,
  onDelete,
}: {
  row: PaymentRow;
  kind: PaymentKind;
  dormitoryId: string;
  onDelete: (row: PaymentRow) => void;
}): JSX.Element {
  const [draft, setDraft] = useState(row);
  const [amountText, setAmountText] = useState(row.advance_amount ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const saved = useRef(row);
  useUnsavedChanges(JSON.stringify(draft) !== JSON.stringify(saved.current));

  function change(field: PaymentField, value: string | null): void {
    setDraft((current) => ({ ...current, [field]: value }));
    setError('');
  }

  async function save(field: PaymentField, value: string | null): Promise<void> {
    if (value === saved.current[field]) return;
    setSaving(true);
    setError('');
    try {
      const updated = await api.updatePaymentRow(dormitoryId, kind, row.id, field, value);
      saved.current = { ...saved.current, [field]: updated[field] };
      setDraft((current) => ({ ...current, [field]: updated[field] }));
      if (field === 'advance_amount') setAmountText(updated.advance_amount ?? '');
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось сохранить строку.');
    } finally {
      setSaving(false);
    }
  }

  function textField(field: 'personnel_number' | 'full_name', label: string): JSX.Element {
    return (
      <input
        type="text"
        aria-label={`${label}, строка ${row.id}`}
        value={draft[field] ?? ''}
        maxLength={field === 'personnel_number' ? 40 : 255}
        onChange={(event) => change(field, event.target.value)}
        onBlur={() => void save(field, draft[field]?.trim() || null)}
      />
    );
  }

  return (
    <tr data-testid={`${kind}-row-${row.id}`}>
      <ConfiguredCells
        row={row}
        emptyRowDraft={{ ...draft, advance_amount: amountText }}
        emptyRowDisabled={saving}
        fields={[
          'personnel_number',
          'full_name',
          kind === 'advance' ? 'advance_amount' : 'settlement_date',
          'action_delete',
        ]}
      >
        <td>{textField('personnel_number', 'Т/н')}</td>
        <td>{textField('full_name', 'ФИО')}</td>
        <td>
          {kind === 'advance' ? (
            <input
              type="text"
              inputMode="decimal"
              aria-label={`Сумма аванса, строка ${row.id}`}
              value={amountText}
              onChange={(event) => {
                if (/^\d{0,10}(?:[.,]\d{0,2})?$/.test(event.target.value)) {
                  setAmountText(event.target.value);
                  setError('');
                }
              }}
              onBlur={() => {
                if (amountText !== '' && !/^\d{1,10}(?:[.,]\d{1,2})?$/.test(amountText)) {
                  setError('Укажите сумму в рублях и копейках.');
                  return;
                }
                void save(
                  'advance_amount',
                  amountText === '' ? null : amountText.replace(',', '.'),
                );
              }}
            />
          ) : (
            <input
              type="date"
              aria-label={`Дата расчёта, строка ${row.id}`}
              value={draft.settlement_date ?? ''}
              onChange={(event) => {
                const value = event.target.value || null;
                change('settlement_date', value);
                void save('settlement_date', value);
              }}
            />
          )}
        </td>
        <td className={styles.actionCell}>
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            aria-busy={saving}
            disabled={saving}
            onClick={() => onDelete(draft)}
          >
            Удалить
          </button>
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

function PaymentsContent({
  dormitoryId,
  kind,
  range,
}: {
  dormitoryId: string;
  kind: PaymentKind;
  range?: DateRange;
}): JSX.Element {
  const { clearList = true } = useContext(TableLayoutContext);
  const [rows, setRows] = useState<PaymentRow[]>([]);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<PaymentRow | null>(null);
  const [removing, setRemoving] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const from = range?.from ?? '';
  const to = range?.to ?? '';
  const title = kind === 'advance' ? 'На аванс' : 'На расчёт';
  const [hasLoaded, setHasLoaded] = useState(false);
  const pager = useDormitoryPages(
    dormitoryId,
    `${kind}:${from}:${to}`,
    () => setAttempt((n) => n + 1),
    setError,
  );
  const { options: pagingOptions, setInfo } = pager;

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    void api
      .payments(dormitoryId, kind, from, to, controller.signal, pagingOptions)
      .then((result) => {
        if (!controller.signal.aborted) {
          const page = tablePage(result);
          setRows(page.rows);
          setInfo({ page: page.page, total: page.total });
          setHasLoaded(true);
          setStatus('ready');
          setError('');
        }
      })
      .catch((caught) => {
        if (!controller.signal.aborted) {
          setError(caught instanceof ApiError ? caught.message : 'Не удалось загрузить выплаты.');
          setStatus('error');
        }
      });
    return () => controller.abort();
  }, [dormitoryId, kind, from, to, attempt, pagingOptions, setInfo]);

  async function add(): Promise<void> {
    setAdding(true);
    setError('');
    try {
      const row = await api.createPaymentRow(dormitoryId, kind);
      if (pager.info.total >= 100 || pager.search || pager.options.sort) {
        if (!pager.search && !pager.options.sort)
          pager.changePage(Math.ceil((pager.info.total + 1) / 100));
        setAttempt((n) => n + 1);
      } else {
        setRows((current) => [...current, row]);
        setInfo({ page: 1, total: pager.info.total + 1 });
      }
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось добавить строку.');
    } finally {
      setAdding(false);
    }
  }

  async function remove(): Promise<void> {
    if (!deleting) return;
    setRemoving(true);
    setError('');
    try {
      await api.deletePaymentRow(dormitoryId, kind, deleting.id);
      setRows((current) => current.filter((row) => row.id !== deleting.id));
      if (pager.info.total > 100) setAttempt((n) => n + 1);
      else setInfo({ page: 1, total: Math.max(0, pager.info.total - 1) });
      setDeleting(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось удалить строку.');
    } finally {
      setRemoving(false);
    }
  }

  async function clear(): Promise<void> {
    setClearing(true);
    setError('');
    try {
      await waitForDormitoryWrites(dormitoryId);
      await api.clearPaymentRows(dormitoryId, kind);
      setRows([]);
      setInfo({ page: 1, total: 0 });
      pager.changePage(1);
      setConfirmClear(false);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось очистить список.');
    } finally {
      setClearing(false);
    }
  }

  return (
    <DormitoryTableFrame
      className={styles.page}
      data-testid={`dormitory-payments-${kind}`}
      heading={<h2>{title}</h2>}
      paging={hasLoaded && { pager, loading: status === 'loading' }}
      secondary={
        <>
          <ColumnsControls />
          {clearList && (
            <button
              type="button"
              className="btn btn--danger-text btn--compact"
              aria-busy={clearing}
              disabled={adding || removing || clearing || status !== 'ready'}
              onClick={() => {
                setError('');
                setConfirmClear(true);
              }}
            >
              <WorkspaceIcon name="trash" />
              {clearing ? 'Очищаем…' : 'Очистить список'}
            </button>
          )}
        </>
      }
      addRow={
        <button
          type="button"
          className="btn btn--primary btn--compact"
          aria-busy={adding}
          disabled={adding || clearing || status !== 'ready'}
          onClick={() => void add()}
        >
          {adding ? 'Добавляем…' : '+ Добавить строку'}
        </button>
      }
    >
      {status === 'loading' && <p role="status">Загружаем список…</p>}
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
      {hasLoaded && (
        <div className={styles.tableScroll}>
          <ConfiguredTable
            className={styles.table}
            {...pager.tableProps}
            onEmptyRowDeleted={(id) => {
              setRows((current) => current.filter((item) => item.id !== id));
              setAttempt((value) => value + 1);
            }}
          >
            <thead>
              <tr>
                <ConfiguredHeaders />
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <PaymentEntry
                  key={row.id}
                  row={row}
                  kind={kind}
                  dormitoryId={dormitoryId}
                  onDelete={setDeleting}
                />
              ))}
            </tbody>
          </ConfiguredTable>
          {rows.length === 0 && <p className={styles.empty}>В списке пока нет записей.</p>}
        </div>
      )}
      {confirmClear && (
        <Modal
          title={`Очистить список «${title}»?`}
          testId="clear-payments-modal"
          onClose={() => setConfirmClear(false)}
          closeDisabled={clearing}
        >
          <p>
            Все строки списка «{title}» в текущем общежитии будут удалены, включая записи вне
            выбранного периода. Восстановить удалённые строки будет невозможно.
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
              disabled={clearing}
              onClick={() => setConfirmClear(false)}
            >
              Отмена
            </button>
            <button
              type="button"
              className="btn btn--danger btn--compact"
              aria-busy={clearing}
              disabled={clearing}
              onClick={() => void clear()}
            >
              Удалить все строки
            </button>
          </div>
        </Modal>
      )}
      {deleting && (
        <Modal
          title="Удалить строку выплаты?"
          testId="delete-payment-modal"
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

export function PaymentsTable(props: {
  dormitoryId: string;
  kind: PaymentKind;
  range?: DateRange;
}): JSX.Element {
  return (
    <TableColumnsProvider
      key={`${props.dormitoryId}:${props.kind}`}
      dormitoryId={props.dormitoryId}
      table={props.kind}
    >
      <PaymentsContent {...props} />
    </TableColumnsProvider>
  );
}
