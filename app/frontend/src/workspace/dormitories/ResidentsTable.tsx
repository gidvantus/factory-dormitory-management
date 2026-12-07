import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import { api, ApiError, waitForDormitoryWrites } from '../../api/client';
import type {
  PaymentKind,
  PaymentColumnsRequired,
  Resident,
  ResidentField,
  ResidentsResponse,
  TableColumn,
} from '../../api/client';
import { Modal } from '../../components/Modal';
import { currentMonth } from '../dashboard/dates';
import type { DateRange } from '../dashboard/dates';
import styles from './ResidentsTable.module.css';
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
import { useColumns, useTableSaves } from './tableColumnsContext';
import { TransferResidentDialog } from './TransferResidentDialog';
import { OutflowResidentDialog } from './OutflowResidentDialog';
import { TransferColumnFields } from './TransferColumnFields';
import transferStyles from './TransferResidentDialog.module.css';
import { IdentityDialog } from '../personnel/IdentityDialog';
import { EmployeeNameCell } from './EmployeeNameCell';
import { useUnsavedChanges } from '../../components/useUnsavedChanges';
import { matchesResident } from './residentSearch';

type FieldValue = string | number | null;

function phoneValue(value: string): string {
  const digits = value.replace(/\D/g, '');
  const russian =
    digits.length === 10
      ? digits
      : /^[78]/.test(digits) && digits.length === 11
        ? digits.slice(1)
        : '';
  if (russian)
    return `+7 (${russian.slice(0, 3)}) ${russian.slice(3, 6)}-${russian.slice(6, 8)}-${russian.slice(8)}`;
  return value.trim();
}

function ResidentRow({
  resident,
  index,
  hostels,
  genderColumn,
  dormitoryId,
  month,
  onDelete,
  onTransfer,
  onOutflow,
  onSaved,
  hidden = false,
}: {
  resident: Resident;
  index: number;
  hostels: ResidentsResponse['hostels'];
  genderColumn?: TableColumn;
  dormitoryId: string;
  month: string;
  onDelete: (resident: Resident) => void;
  onTransfer: (resident: Resident, trigger: HTMLButtonElement) => void;
  onOutflow: (resident: Resident, trigger: HTMLButtonElement) => void;
  onSaved: (resident: Resident) => void;
  hidden?: boolean;
}): JSX.Element {
  const [draft, setDraft] = useState(resident);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const saved = useRef(resident);
  useUnsavedChanges(JSON.stringify(draft) !== JSON.stringify(saved.current));
  const rowLabel = `строка ${index + 1}`;
  const { trackSave, waitForRowSaves } = useTableSaves();
  const registrationInFlight = useRef(false);
  const [registering, setRegistering] = useState<PaymentKind | null>(null);
  const [paymentColumns, setPaymentColumns] = useState<
    (PaymentColumnsRequired & { kind: PaymentKind }) | null
  >(null);
  const [mappingBusy, setMappingBusy] = useState(false);
  const [preparingTransfer, setPreparingTransfer] = useState(false);
  const [transferError, setTransferError] = useState('');
  const [outflowAction, setOutflowAction] = useState(false);
  const [paymentNotice, setPaymentNotice] = useState<{
    kind: PaymentKind;
    message: string;
    error: boolean;
  } | null>(null);

  useEffect(() => {
    if (!paymentNotice) return;
    const timeout = window.setTimeout(() => setPaymentNotice(null), 5000);
    return () => window.clearTimeout(timeout);
  }, [paymentNotice]);

  function change(field: ResidentField, value: FieldValue): void {
    setDraft((current) => ({ ...current, [field]: value }));
    setError('');
  }

  async function save(field: ResidentField, value: FieldValue): Promise<boolean> {
    const key = `${resident.id}:builtin:${field}`;
    if (value === saved.current[field]) {
      await trackSave(key, Promise.resolve());
      return true;
    }
    setSaving(true);
    setError('');
    try {
      const updated = await trackSave(
        key,
        (async () => {
          if (field === 'phone' && value && !/^\+?[0-9 ()-]+$/.test(String(value))) {
            throw new ApiError(
              422,
              'Номер телефона может содержать только цифры, +, пробелы, скобки и дефисы.',
            );
          }
          return api.updateResident(dormitoryId, resident.id, month, field, value);
        })(),
      );
      saved.current = {
        ...saved.current,
        employee_id: updated.employee_id,
        [field]: updated[field],
        hostel_name: updated.hostel_name,
      };
      setDraft((current) => ({
        ...current,
        employee_id: updated.employee_id,
        [field]: updated[field],
        hostel_name: updated.hostel_name,
      }));
      onSaved(updated);
      return true;
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось сохранить строку.');
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function registerPayment(
    kind: PaymentKind,
    mode: 'check' | 'preview' | 'confirm' = 'check',
  ): Promise<void> {
    if (registrationInFlight.current) return;
    registrationInFlight.current = true;
    setRegistering(kind);
    setPaymentNotice(null);
    try {
      await waitForRowSaves(resident.id);
      const result = await (mode === 'preview'
        ? api.registerResidentPayment(dormitoryId, resident.id, kind, true, true)
        : mode === 'confirm'
          ? api.registerResidentPayment(dormitoryId, resident.id, kind, false)
          : api.registerResidentPayment(dormitoryId, resident.id, kind));
      if ('column_choices' in result) {
        setPaymentColumns({ kind, ...result });
        return;
      }
      setPaymentColumns(null);
      const destination = kind === 'advance' ? 'аванс' : 'расчёт';
      let message = result.created
        ? `Записан на ${destination}.`
        : `Уже записан на ${destination}.`;
      if (result.skipped_columns.length) {
        message += ` Не перенесены несовместимые значения: ${result.skipped_columns.join(', ')}.`;
      }
      setPaymentNotice({ kind, message, error: false });
    } catch (caught) {
      setPaymentNotice({
        kind,
        message: caught instanceof ApiError ? caught.message : 'Не удалось записать на выплату.',
        error: true,
      });
    } finally {
      registrationInFlight.current = false;
      setRegistering(null);
    }
  }

  async function openTransfer(trigger: HTMLButtonElement, outflow = false): Promise<void> {
    if (registrationInFlight.current) return;
    registrationInFlight.current = true;
    setPreparingTransfer(true);
    setOutflowAction(outflow);
    setTransferError('');
    try {
      await waitForRowSaves(resident.id);
      (outflow ? onOutflow : onTransfer)(saved.current, trigger);
    } catch (caught) {
      setTransferError(
        caught instanceof ApiError ? caught.message : 'Не удалось подготовить перенос.',
      );
    } finally {
      registrationInFlight.current = false;
      setPreparingTransfer(false);
    }
  }

  function paymentButton(kind: PaymentKind): JSX.Element {
    return (
      <>
        <button
          type="button"
          className="btn btn--ghost btn--compact"
          aria-label={`Записать на ${kind === 'advance' ? 'аванс' : 'расчёт'}, ${rowLabel}`}
          aria-busy={registering === kind}
          disabled={registering !== null || preparingTransfer}
          onClick={() => void registerPayment(kind)}
        >
          {registering === kind ? 'Записываем…' : 'Записать'}
        </button>
        {paymentNotice?.kind === kind && paymentColumns?.kind !== kind && (
          <span role={paymentNotice.error ? 'alert' : 'status'} className={styles.paymentNotice}>
            {paymentNotice.message}
          </span>
        )}
        {paymentColumns?.kind === kind &&
          createPortal(
            <Modal
              title={kind === 'advance' ? 'Записать на аванс' : 'Записать на расчёт'}
              testId="resident-payment-columns-modal"
              onClose={() => setPaymentColumns(null)}
              closeDisabled={mappingBusy || registering !== null}
            >
              <div className={transferStyles.summary}>
                {!!paymentColumns.column_choices.length && (
                  <TransferColumnFields
                    dormitoryId={dormitoryId}
                    route={{ source: 'residents', target: kind }}
                    choices={paymentColumns.column_choices}
                    disabled={registering !== null}
                    onBusy={setMappingBusy}
                    onSaved={() => void registerPayment(kind, 'preview')}
                  />
                )}
                {paymentNotice?.error && <p role="alert">{paymentNotice.message}</p>}
                <div className={transferStyles.actions}>
                  <button
                    type="button"
                    className="btn btn--outline btn--compact"
                    disabled={mappingBusy || registering !== null}
                    onClick={() => setPaymentColumns(null)}
                  >
                    Отмена
                  </button>
                  <button
                    type="button"
                    className="btn btn--primary btn--compact"
                    disabled={mappingBusy || registering !== null || !paymentColumns.can_continue}
                    onClick={() =>
                      void registerPayment(
                        kind,
                        paymentColumns.column_choices.length ? 'confirm' : 'check',
                      )
                    }
                  >
                    {paymentColumns.column_choices.length
                      ? 'Записать без остальных полей'
                      : 'Записать'}
                  </button>
                </div>
              </div>
            </Modal>,
            document.body,
          )}
      </>
    );
  }

  function textField(
    field: 'personnel_number' | 'full_name' | 'notes',
    label: string,
  ): JSX.Element {
    return (
      <input
        aria-label={`${label}, ${rowLabel}`}
        type="text"
        value={draft[field] ?? ''}
        maxLength={field === 'notes' ? 5000 : field === 'full_name' ? 255 : 40}
        onChange={(event) => change(field, event.target.value)}
        onBlur={() => void save(field, draft[field] || null)}
      />
    );
  }

  function dateField(field: 'shift_start' | 'shift_end', label: string): JSX.Element {
    return (
      <input
        aria-label={`${label}, ${rowLabel}`}
        type="date"
        value={draft[field] ?? ''}
        onChange={(event) => {
          const value = event.target.value || null;
          change(field, value);
          void save(field, value);
        }}
      />
    );
  }

  return (
    <tr data-testid={`resident-${resident.id}`} hidden={hidden}>
      <ConfiguredCells
        row={resident}
        emptyRowDraft={draft}
        emptyRowDisabled={saving}
        fields={[
          'row_number',
          'gender',
          'personnel_number',
          'full_name',
          'hostel_id',
          'shift_start',
          'shift_count',
          'shift_end',
          'phone',
          'medical_book',
          'notes',
          'action_advance',
          'action_settlement',
          'action_transfer',
          'action_outflow',
          'action_delete',
        ]}
      >
        <th scope="row">
          {index + 1}
          {(error || saving) && (
            <span
              className={styles.rowStatus}
              role={error ? 'alert' : 'status'}
              title={error || 'Сохраняем…'}
            >
              {error ? '!' : '…'}
            </span>
          )}
        </th>
        <td>
          <select
            aria-label={`Пол, ${rowLabel}`}
            value={draft.gender ?? ''}
            onChange={(event) => {
              const value = event.target.value || null;
              change('gender', value);
              void save('gender', value);
            }}
          >
            <option value="">—</option>
            {(genderColumn?.kind === 'select'
              ? genderColumn.options
              : [
                  { id: 'М', label: 'М', archived: false },
                  { id: 'Ж', label: 'Ж', archived: false },
                ]
            )
              .filter((option) => !option.archived || option.id === draft.gender)
              .map((option) => (
                <option key={option.id} value={option.id ?? ''}>
                  {option.label}
                </option>
              ))}
          </select>
        </td>
        <td>{textField('personnel_number', 'Т/н')}</td>
        <td>
          <EmployeeNameCell
            dormitoryId={dormitoryId}
            tableKey="residents"
            rowId={resident.id}
            employeeId={draft.employee_id}
            fields={draft}
            rowLabel={rowLabel}
            onChange={(name) => change('full_name', name)}
            onSave={(name) => save('full_name', name || null)}
            beforeOpen={() => waitForRowSaves(resident.id)}
            onLinked={(id) => {
              saved.current = { ...saved.current, employee_id: id };
              setDraft((current) => ({ ...current, employee_id: id }));
            }}
          />
        </td>
        <td>
          <select
            aria-label={`Место проживания, ${rowLabel}`}
            value={draft.hostel_id ?? ''}
            onChange={(event) => {
              const value = event.target.value ? Number(event.target.value) : null;
              change('hostel_id', value);
              void save('hostel_id', value);
            }}
          >
            <option value="">Не выбрано</option>
            {draft.hostel_id && !hostels.some((hostel) => hostel.id === draft.hostel_id) && (
              <option value={draft.hostel_id}>
                {draft.hostel_name ?? 'Хостел'} (уже не действует)
              </option>
            )}
            {hostels.map((hostel) => (
              <option key={hostel.id} value={hostel.id}>
                {hostel.name}
              </option>
            ))}
          </select>
        </td>
        <td>{dateField('shift_start', 'Начало вахты')}</td>
        <td>
          <input
            aria-label={`Кол-во смен, ${rowLabel}`}
            type="number"
            min="0"
            max="1000000"
            step="1"
            value={draft.shift_count ?? ''}
            onChange={(event) =>
              change('shift_count', event.target.value === '' ? null : Number(event.target.value))
            }
            onBlur={() => void save('shift_count', draft.shift_count)}
          />
        </td>
        <td>{dateField('shift_end', 'Конец вахты')}</td>
        <td>
          <input
            aria-label={`Номер телефона, ${rowLabel}`}
            type="tel"
            inputMode="tel"
            placeholder="+7 (999) 999-99-99"
            value={draft.phone ?? ''}
            maxLength={30}
            onChange={(event) => change('phone', event.target.value)}
            onBlur={() => {
              const value = phoneValue(draft.phone ?? '') || null;
              change('phone', value);
              void save('phone', value);
            }}
          />
        </td>
        <td>
          <select
            aria-label={`ЛМК, ${rowLabel}`}
            value={draft.medical_book ?? ''}
            onChange={(event) => {
              const value = event.target.value || null;
              change('medical_book', value);
              void save('medical_book', value);
            }}
          >
            <option value="">—</option>
            <option value="Есть">Есть</option>
            <option value="Нет">Нет</option>
            <option value="Делается">Делается</option>
          </select>
        </td>
        <td>{textField('notes', 'Доп. информация')}</td>
        <td>{paymentButton('advance')}</td>
        <td>{paymentButton('settlement')}</td>
        <td>
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            aria-busy={preparingTransfer && !outflowAction}
            disabled={registering !== null || preparingTransfer}
            onClick={(event) => void openTransfer(event.currentTarget)}
          >
            {preparingTransfer && !outflowAction ? 'Подготавливаем…' : 'Перевести'}
          </button>
          {transferError && !outflowAction && (
            <span role="alert" className={styles.paymentNotice}>
              {transferError}
            </span>
          )}
        </td>
        <td>
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            aria-busy={preparingTransfer && outflowAction}
            disabled={registering !== null || preparingTransfer}
            onClick={(event) => void openTransfer(event.currentTarget, true)}
          >
            {preparingTransfer && outflowAction ? 'Подготавливаем…' : 'Отток'}
          </button>
          {transferError && outflowAction && (
            <span role="alert" className={styles.paymentNotice}>
              {transferError}
            </span>
          )}
        </td>
        <td>
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            disabled={registering !== null || preparingTransfer}
            onClick={() => onDelete(draft)}
          >
            Удалить
          </button>
        </td>
      </ConfiguredCells>
    </tr>
  );
}

function ResidentsContent({
  dormitoryId,
  range,
}: {
  dormitoryId: string;
  range?: DateRange;
}): JSX.Element {
  const { reload: reloadColumns, columns, personnelFields, values } = useColumns();
  const month = currentMonth().from.slice(0, 7);
  const [data, setData] = useState<ResidentsResponse & { page?: number }>({
    residents: [],
    hostels: [],
  });
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<Resident | null>(null);
  const [removing, setRemoving] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [hasLoaded, setHasLoaded] = useState(false);
  const pager = useDormitoryPages(
    dormitoryId,
    `${month}:${range?.from ?? ''}:${range?.to ?? ''}`,
    () => setAttempt((n) => n + 1),
    setError,
  );
  const { options: pagingOptions, setInfo, setSearch } = pager;
  const serverPaging = data.page !== undefined;
  const [transferring, setTransferring] = useState<{
    resident: Resident;
    trigger: HTMLButtonElement;
  } | null>(null);
  const [transferNotice, setTransferNotice] = useState('');
  const [outflowing, setOutflowing] = useState<{
    resident: Resident;
    trigger: HTMLButtonElement;
  } | null>(null);

  useEffect(() => {
    if (!transferNotice) return;
    const timeout = window.setTimeout(() => setTransferNotice(''), 5000);
    return () => window.clearTimeout(timeout);
  }, [transferNotice]);

  useEffect(() => {
    if (!serverPaging || query.trim() === pagingOptions.search) return;
    let cancelled = false;
    const timeout = window.setTimeout(() => {
      void waitForDormitoryWrites(dormitoryId)
        .then(() => {
          if (!cancelled) setSearch(query);
        })
        .catch((caught: unknown) => {
          if (!cancelled && caught instanceof ApiError) setError(caught.message);
        });
    }, 200);
    return () => {
      cancelled = true;
      window.clearTimeout(timeout);
    };
  }, [dormitoryId, query, serverPaging, setSearch, pagingOptions.search]);

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    void api
      .residents(dormitoryId, month, controller.signal, pagingOptions, range)
      .then((result) => {
        if (!controller.signal.aborted) {
          setData(result);
          setInfo({ page: result.page ?? 1, total: result.total ?? result.residents.length });
          setHasLoaded(true);
          setStatus('ready');
          setError('');
        }
      })
      .catch((caught) => {
        if (!controller.signal.aborted) {
          setError(
            caught instanceof ApiError ? caught.message : 'Не удалось загрузить проживающих.',
          );
          setStatus('error');
        }
      });
    return () => controller.abort();
  }, [dormitoryId, month, range, attempt, pagingOptions, setInfo]);

  function add(): void {
    setAdding(true);
  }

  async function remove(): Promise<void> {
    if (!deleting) return;
    setRemoving(true);
    setError('');
    try {
      await api.deleteResident(dormitoryId, deleting.id);
      setData((current) => ({
        ...current,
        residents: current.residents.filter((row) => row.id !== deleting.id),
      }));
      setDeleting(null);
      if (serverPaging) setAttempt((n) => n + 1);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось удалить строку.');
    } finally {
      setRemoving(false);
    }
  }

  const visible = serverPaging
    ? data.residents
    : data.residents.filter((resident) => {
        const current = { ...resident };
        for (const role of ['full_name', 'phone'] as const) {
          const columnId = personnelFields?.[role];
          if (
            columnId === undefined ||
            columns.find((column) => column.id === columnId)?.builtin_key
          )
            continue;
          const key = `${resident.id}:${columnId}`;
          const value = key in values ? values[key] : resident.custom_values?.[columnId];
          if (value !== undefined) current[role] = value === null ? null : String(value);
        }
        return matchesResident(current, query);
      });
  const visibleIds = new Set(visible.map((resident) => resident.id));
  return (
    <DormitoryTableFrame
      className={styles.page}
      data-testid="dormitory-residents"
      heading={
        <div className={styles.heading}>
          <h2>Проживающие</h2>
          <p>Место проживания выбирается из хостелов, действующих в текущем месяце.</p>
        </div>
      }
      secondary={
        <>
          <ColumnsControls />
          <ClearStandardListButton
            dormitoryId={dormitoryId}
            section="residents"
            title="Проживающие"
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
      paging={
        hasLoaded && {
          pager,
          loading: status === 'loading',
          search: (
            <div className={styles.searchBar}>
              <label>
                Поиск по проживающим
                <input
                  type="search"
                  value={query}
                  maxLength={255}
                  placeholder="ФИО, телефон или табельный номер"
                  onChange={(event) => setQuery(event.target.value)}
                />
              </label>
              {query && (
                <button
                  type="button"
                  className="btn btn--ghost btn--compact"
                  onClick={() => setQuery('')}
                >
                  Сбросить поиск
                </button>
              )}
              <span aria-live="polite">
                {serverPaging
                  ? `Найдено: ${pager.info.total}`
                  : `Найдено ${visible.length} из ${data.residents.length}`}
              </span>
            </div>
          ),
        }
      }
    >
      {status === 'loading' && <p role="status">Загружаем проживающих…</p>}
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
      {transferNotice && <p role="status">{transferNotice}</p>}
      {adding && (
        <IdentityDialog
          dormitoryId={dormitoryId}
          tableKey="residents"
          onEntryColumnsSaved={() => {
            reloadColumns();
            setAttempt((value) => value + 1);
          }}
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            pager.changePage(1);
            setAttempt((n) => n + 1);
          }}
        />
      )}
      {hasLoaded && (
        <div className={styles.tableScroll}>
          <ConfiguredTable
            className={styles.table}
            {...pager.tableProps}
            onEmptyRowDeleted={(id) => {
              setData((current) => ({
                ...current,
                residents: current.residents.filter((item) => item.id !== id),
              }));
              setAttempt((value) => value + 1);
            }}
          >
            <thead>
              <tr>
                <ConfiguredHeaders />
              </tr>
            </thead>
            <tbody>
              {data.residents.map((resident, index) => (
                <ResidentRow
                  key={resident.id}
                  resident={resident}
                  index={index + (pager.info.page - 1) * 100}
                  hidden={!visibleIds.has(resident.id)}
                  hostels={data.hostels}
                  genderColumn={columns.find((column) => column.builtin_key === 'gender')}
                  dormitoryId={dormitoryId}
                  month={month}
                  onDelete={setDeleting}
                  onSaved={(updated) =>
                    setData((current) => ({
                      ...current,
                      residents: current.residents.map((row) =>
                        row.id === updated.id ? updated : row,
                      ),
                    }))
                  }
                  onTransfer={(row, trigger) => setTransferring({ resident: row, trigger })}
                  onOutflow={(row, trigger) => setOutflowing({ resident: row, trigger })}
                />
              ))}
            </tbody>
          </ConfiguredTable>
          {data.residents.length === 0 && !(serverPaging && pager.search) && (
            <p className={styles.empty}>Здесь пока нет проживающих.</p>
          )}
          {(data.residents.length > 0 || (serverPaging && pager.search)) && !visible.length && (
            <p className={styles.empty}>По вашему запросу проживающие не найдены.</p>
          )}
        </div>
      )}
      {transferring && (
        <TransferResidentDialog
          dormitoryId={dormitoryId}
          resident={transferring.resident}
          trigger={transferring.trigger}
          month={month}
          onClose={() => setTransferring(null)}
          onTransferred={(residentId, destination) => {
            setData((current) => ({
              ...current,
              residents: current.residents.filter((row) => row.id !== residentId),
            }));
            setTransferring(null);
            if (serverPaging) setAttempt((n) => n + 1);
            setTransferNotice(`Проживающий переведён в общежитие «${destination.name}».`);
          }}
        />
      )}
      {outflowing && (
        <OutflowResidentDialog
          dormitoryId={dormitoryId}
          resident={outflowing.resident}
          trigger={outflowing.trigger}
          onClose={() => setOutflowing(null)}
          onMoved={(residentId) => {
            setData((current) => ({
              ...current,
              residents: current.residents.filter((row) => row.id !== residentId),
            }));
            setOutflowing(null);
            if (serverPaging) setAttempt((n) => n + 1);
            setTransferNotice(
              'Проживающий перенесён в «Отток». Его записи на аванс и расчёт удалены.',
            );
          }}
        />
      )}
      {deleting && (
        <Modal
          title="Удалить проживающего?"
          testId="delete-resident-modal"
          onClose={() => setDeleting(null)}
          closeDisabled={removing}
        >
          <p>
            Строка{' '}
            {deleting.full_name
              ? `«${deleting.full_name}»`
              : `№ ${data.residents.findIndex((row) => row.id === deleting.id) + 1}`}{' '}
            будет удалена без возможности восстановления.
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

export function ResidentsTable(props: { dormitoryId: string; range?: DateRange }): JSX.Element {
  return (
    <TableColumnsProvider key={props.dormitoryId} dormitoryId={props.dormitoryId} table="residents">
      <ResidentsContent {...props} />
    </TableColumnsProvider>
  );
}
