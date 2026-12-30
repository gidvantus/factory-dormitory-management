import { WorkingTable } from '../../components/WorkingTable';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useUnsavedChanges } from '../../components/useUnsavedChanges';
import { formatPercent } from '../../components/formatPercent';
import { formatWholeNumber } from '../../components/formatWholeNumber';
import type { FormEvent } from 'react';

import { api, ApiError } from '../../api/client';
import { canEdit, useExchangePermissions } from '../../auth/exchangePermissions';
import type { HostelPlaces } from '../../api/client';
import { Modal, ModalCancelButton } from '../../components/Modal';
import { formatDate, isCalendarDate } from '../dashboard/dates';
import { ImportPlacesDialog } from './ImportPlacesDialog';
import { DormitoryTableFrame } from './DormitoryTableFrame';
import { useDormitoryPages } from './useDormitoryPages';
import styles from './HostelPlaces.module.css';
import { HostelRuleMark, HostelStartMonthField } from './HostelSettings';
import { useSettingsNavigation } from './settingsContext';

interface Props {
  dormitoryId: string;
  month: string;
  onMonthChange: (month: string) => void;
  legacyImport?: boolean;
}

const rows: { field: string; label: string; editable: boolean; formula?: string }[] = [
  { field: 'residents_m', label: 'Проживает М', editable: true },
  { field: 'residents_f', label: 'Проживает Ж', editable: true },
  { field: 'residents_total', label: 'Итого М+Ж', editable: false },
  {
    field: 'free_m',
    label: 'Свободных мест М',
    editable: false,
    formula: 'Оплачено мест М − Проживает М',
  },
  {
    field: 'free_f',
    label: 'Свободных мест Ж',
    editable: false,
    formula: 'Оплачено мест Ж − Проживает Ж',
  },
  { field: 'free_total', label: 'Итого М+Ж', editable: false },
  { field: 'paid_m', label: 'Оплачено мест М', editable: true },
  { field: 'paid_f', label: 'Оплачено мест Ж', editable: true },
  { field: 'paid_total', label: 'Итого М+Ж', editable: false },
];

function monthTitle(month: string): string {
  return new Intl.DateTimeFormat('ru-RU', {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(`${month}T00:00:00Z`));
}

function shiftMonth(month: string, offset: number): string {
  const [year, number] = month.split('-').map(Number);
  return new Date(Date.UTC(year, number - 1 + offset, 1)).toISOString().slice(0, 7);
}

function monthDates(month: string): { from: string; to: string } {
  const [year, number] = month.split('-').map(Number);
  const lastDay = new Date(Date.UTC(year, number, 0)).getUTCDate();
  return { from: `${month}-01`, to: `${month}-${String(lastDay).padStart(2, '0')}` };
}

function PlaceCell({
  label,
  date,
  value,
  onSave,
}: {
  label: string;
  date: string;
  value: number | undefined;
  onSave: (value: number | null) => Promise<void>;
}): JSX.Element {
  const initial = value === undefined ? '' : String(value);
  const [draft, setDraft] = useState(initial);
  const [state, setState] = useState<'idle' | 'saving' | 'error'>('idle');
  const latest = useRef(initial);
  const saved = useRef(initial);
  useUnsavedChanges(draft !== saved.current);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inFlight = useRef(false);
  const pending = useRef(false);
  const disposed = useRef(false);
  const saveRef = useRef(onSave);
  saveRef.current = onSave;

  const flush = useCallback(async function save(): Promise<void> {
    if (inFlight.current) {
      pending.current = true;
      return;
    }
    const next = latest.current;
    if (next === saved.current) return;
    if (next !== '' && (!/^\d+$/.test(next) || Number(next) > 1_000_000_000)) {
      if (!disposed.current) setState('error');
      return;
    }
    inFlight.current = true;
    if (!disposed.current) setState('saving');
    try {
      await saveRef.current(next === '' ? null : Number(next));
      saved.current = next;
      if (!disposed.current) setState('idle');
    } catch {
      if (!disposed.current) setState('error');
    } finally {
      inFlight.current = false;
      if (pending.current && latest.current !== saved.current) {
        pending.current = false;
        void save();
      }
    }
  }, []);

  useEffect(() => {
    if (latest.current === saved.current) {
      latest.current = initial;
      saved.current = initial;
      setDraft(initial);
    }
  }, [initial]);

  useEffect(() => {
    disposed.current = false;
    return () => {
      disposed.current = true;
      if (timer.current) {
        clearTimeout(timer.current);
        void flush();
      }
    };
  }, [flush]);

  function change(next: string): void {
    latest.current = next;
    setDraft(next);
    setState('idle');
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      void flush();
    }, 650);
  }

  function blur(): void {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    void flush();
  }

  return (
    <div className={styles.cell} data-save-state={state}>
      <input
        type="text"
        inputMode="numeric"
        aria-label={`${label}, ${formatDate(date)}`}
        value={draft}
        onChange={(event) => change(event.target.value)}
        onBlur={blur}
        title={
          state === 'error' ? 'Введите целое неотрицательное число и повторите ввод' : undefined
        }
      />
      {state === 'error' && <span title="Не удалось сохранить ячейку">!</span>}
    </div>
  );
}

function AddHostelDialog({
  dormitoryId,
  month,
  onClose,
  onCreated,
}: {
  dormitoryId: string;
  month: string;
  onClose: () => void;
  onCreated: (startsOn: string) => void;
}): JSX.Element {
  const [name, setName] = useState('');
  const [startMonth, setStartMonth] = useState(month.slice(0, 7));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const normalized = name.trim();
    if (!normalized) {
      setError('Укажите название хостела.');
      return;
    }
    const startsOn = `${startMonth}-01`;
    if (!isCalendarDate(startsOn)) {
      setError('Укажите месяц и год начала.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      await api.createHostel(dormitoryId, normalized, startsOn);
      onCreated(startsOn);
      onClose();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось добавить хостел.');
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title="Добавить хостел"
      testId="add-hostel-modal"
      onClose={onClose}
      closeDisabled={saving}
    >
      <form className={styles.dialogForm} onSubmit={(event) => void submit(event)} noValidate>
        <label>
          Название хостела
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
            disabled={saving}
          />
        </label>
        <HostelStartMonthField value={startMonth} onChange={setStartMonth} disabled={saving} />
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        <div className="dialog-actions">
          <ModalCancelButton
            onClick={onClose}
            type="button"
            className="btn btn--ghost btn--compact"

            disabled={saving}
          >
            Отмена
          </ModalCancelButton>
          <button
            type="submit"
            className="btn btn--primary btn--compact"
            aria-busy={saving}
            disabled={saving}
          >
            Добавить хостел
          </button>
        </div>
      </form>
    </Modal>
  );
}

function RemoveHostelDialog({
  dormitoryId,
  hostel,
  month,
  onClose,
  onRemoved,
}: {
  dormitoryId: string;
  hostel: { id: number; name: string };
  month: string;
  onClose: () => void;
  onRemoved: () => void;
}): JSX.Element {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function remove(): Promise<void> {
    setSaving(true);
    setError('');
    try {
      await api.removeHostel(dormitoryId, hostel.id, month);
      onRemoved();
      onClose();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось убрать хостел.');
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={`Убрать «${hostel.name}»`}
      testId="remove-hostel-modal"
      onClose={onClose}
      closeDisabled={saving}
    >
      <p>
        Хостел перестанет отображаться в месяце «{monthTitle(month)}» и следующих. Данные прошлых
        месяцев сохранятся.
      </p>
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      <div className="dialog-actions">
        <ModalCancelButton
          onClick={onClose}
          type="button"
          className="btn btn--ghost btn--compact"

          disabled={saving}
        >
          Отмена
        </ModalCancelButton>
        <button
          type="button"
          className="btn btn--danger btn--compact"
          onClick={() => void remove()}
          aria-busy={saving}
          disabled={saving}
        >
          Убрать хостел
        </button>
      </div>
    </Modal>
  );
}

export function HostelPlaces({
  dormitoryId,
  month,
  onMonthChange,
  legacyImport = true,
}: Props): JSX.Element {
  const permissions = useExchangePermissions();
  const canManageHostels = canEdit(permissions, 'hostels');
  const canImport = canEdit(permissions, 'import');
  const settings = useSettingsNavigation();
  const revision = settings?.revision ?? 0;
  const [data, setData] = useState<HostelPlaces>({ months: [] });
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [createNotice, setCreateNotice] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [addingMonth, setAddingMonth] = useState<string | null>(null);
  const [importingMonth, setImportingMonth] = useState<string | null>(null);
  const [removing, setRemoving] = useState<{
    hostel: { id: number; name: string };
    month: string;
  } | null>(null);
  const loadedRange = useRef('');
  const range = monthDates(month);
  const rangeKey = `${dormitoryId}:${range.from}:${range.to}`;
  const refresh = useCallback(() => setAttempt((value) => value + 1), []);
  const [loadingPage, setLoadingPage] = useState(true);
  const pager = useDormitoryPages(dormitoryId, rangeKey, refresh, setError);
  const { options: pagingOptions, setInfo } = pager;

  useEffect(() => {
    const controller = new AbortController();
    const background = loadedRange.current === rangeKey;
    setLoadingPage(true);
    if (!background) setStatus('loading');
    void api
      .hostelPlaces(dormitoryId, range.from, range.to, controller.signal, pagingOptions)
      .then((result) => {
        if (!controller.signal.aborted) {
          setData(result);
          setInfo({
            page: result.page ?? 1,
            total: result.total ?? result.months[0]?.hostels.length ?? 0,
            size: result.page_size,
          });
          loadedRange.current = rangeKey;
          setStatus('ready');
          setError('');
          setSaveError('');
        }
      })
      .catch((caught) => {
        if (!controller.signal.aborted) {
          const message =
            caught instanceof ApiError
              ? caught.message
              : 'Не удалось загрузить размещение персонала.';
          if (background) setSaveError(message);
          else {
            setError(message);
            setStatus('error');
          }
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingPage(false);
      });
    return () => controller.abort();
  }, [dormitoryId, range.from, range.to, rangeKey, attempt, pagingOptions, setInfo, revision]);

  return (
    <DormitoryTableFrame
      paging={
        status === 'ready' && {
          pager,
          loading: loadingPage,
          label: 'Поиск по хостелам',
          unit: 'хостелов',
        }
      }
      className={styles.page}
      data-testid="dormitory-places"
      heading={
        <div>
          <h2>Размещение персонала</h2>
          <p data-testid="places-month-applied">Все дни месяца · {monthTitle(month)}</p>
        </div>
      }
      primary={
        canManageHostels ? (
          <button
            type="button"
            className="btn btn--primary btn--compact"
            data-testid="add-hostel-button"
            disabled={status !== 'ready' || loadedRange.current !== rangeKey || settings?.readOnly}
            onClick={() => {
              setCreateNotice('');
              if (settings) settings.open('places', 'structure', true);
              else setAddingMonth(range.from);
            }}
          >
            + Добавить хостел
          </button>
        ) : undefined
      }
      filters={
        <div className={styles.monthFilter} role="group" aria-label="Выбор месяца и года">
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            onClick={() => onMonthChange(shiftMonth(month, -1))}
            aria-label="Предыдущий месяц"
          >
            ←
          </button>
          <label>
            Месяц и год
            <input
              type="month"
              value={month}
              onChange={(event) => {
                if (/^\d{4}-(0[1-9]|1[0-2])$/.test(event.target.value))
                  onMonthChange(event.target.value);
              }}
            />
          </label>
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            onClick={() => onMonthChange(shiftMonth(month, 1))}
            aria-label="Следующий месяц"
          >
            →
          </button>
        </div>
      }
    >
      {status === 'loading' && <p role="status">Загружаем размещение персонала…</p>}
      {createNotice && <p role="status">{createNotice}</p>}
      {status === 'error' && (
        <p role="alert">
          {error}{' '}
          <button className="link-button" type="button" onClick={refresh}>
            Повторить
          </button>
        </p>
      )}
      {saveError && (
        <p role="alert" className={styles.error}>
          {saveError}
        </p>
      )}
      {status === 'ready' &&
        data.months.map((month) => (
          <section className={styles.month} key={month.month} aria-label={monthTitle(month.month)}>
            <div className={styles.monthHeading}>
              <div>
                <h3>{monthTitle(month.month)}</h3>
                <p>{pager.info.total} хостелов</p>
              </div>
            </div>
            {month.hostels.length === 0 && (
              <p className={styles.empty}>
                {pager.search
                  ? 'По запросу хостелы не найдены.'
                  : 'В этом месяце хостелов пока нет.'}
              </p>
            )}
            {month.hostels.map((hostel) => (
              <article
                className={styles.hostel}
                key={hostel.id}
                data-testid={`hostel-${hostel.id}-${month.month}`}
              >
                <div className={styles.hostelHeading}>
                  <h4>{hostel.name}</h4>
                  <div className={styles.hostelActions}>
                    {/* Импорт открывается из строки хостела: шаблон и разбор
                        остаются месячными, но кнопка стоит там, где хостел. */}
                    {legacyImport && canImport && (
                      <button
                        type="button"
                        className="btn btn--ghost btn--compact"
                        data-testid={`places-import-open-${hostel.id}`}
                        onClick={() => setImportingMonth(month.month)}
                        aria-label={`Импорт из Excel: ${hostel.name}, ${monthTitle(month.month)}`}
                      >
                        Импорт из Excel
                      </button>
                    )}
                    {canManageHostels && (
                      <button
                        type="button"
                        className="btn btn--ghost btn--compact"
                        data-testid={`hostel-remove-${hostel.id}`}
                        disabled={settings?.readOnly}
                        onClick={() => setRemoving({ hostel, month: month.month })}
                        aria-label={`Убрать хостел ${hostel.name} с ${monthTitle(month.month)}`}
                      >
                        Убрать
                      </button>
                    )}
                  </div>
                </div>
                <div className={styles.tableScroll}>
                  <WorkingTable
                    className={styles.table}
                    pasteCells
                    stickyHeader
                    viewKey={
                      location.pathname.startsWith('/preview/')
                        ? undefined
                        : `dormitories/${dormitoryId}/table-views/places`
                    }
                    zoomKey={
                      location.pathname.startsWith('/preview/')
                        ? undefined
                        : `dormitories/${dormitoryId}/table-views/places-${hostel.id}-${month.month}`
                    }
                    resizeKey={
                      location.pathname.startsWith('/preview/')
                        ? undefined
                        : `dormitories/${dormitoryId}/places/${hostel.id}`
                    }
                    columns={[
                      { id: 'name', label: 'Наименование' },
                      ...month.days.map((day) => ({
                        id: day,
                        label: formatDate(day, false),
                        compact: true,
                      })),
                    ]}
                  >
                    <thead>
                      <tr>
                        <th scope="col">Наименование</th>
                        {month.days.map((day) => (
                          <th scope="col" key={day}>
                            {formatDate(day, false)}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {(hostel.rows
                        ? hostel.rows
                            .filter((row) => !row.archived)
                            .map((row) => ({
                              field: row.key,
                              label: row.name,
                              editable: !row.formula && !row.link,
                              formula: row.formula,
                              displayPercent:
                                hostel.percent_rows?.includes(row.key) ?? row.display_percent,
                              link: row.link,
                            }))
                        : rows.map((row) => ({
                            ...row,
                            formula: row.formula ?? null,
                            displayPercent: false,
                            link: null,
                          }))
                      ).map((row) => (
                        <tr key={row.field} className={row.editable ? undefined : styles.totalRow}>
                          <th scope="row">
                            {row.label}
                            <HostelRuleMark row={row} />
                          </th>
                          {month.days.map((day) => {
                            const value = hostel.values[row.field]?.[day];
                            const error = hostel.errors?.[row.field]?.[day];
                            const editable = row.editable && !settings?.readOnly;
                            return (
                              <td
                                key={day}
                                data-sort-value={editable ? undefined : error ? '' : value}
                              >
                                {editable ? (
                                  <PlaceCell
                                    key={`${hostel.id}-${row.field}-${day}`}
                                    label={`${hostel.name}, ${row.label}`}
                                    date={day}
                                    value={value == null ? undefined : Number(value)}
                                    onSave={async (value) => {
                                      await api.saveHostelCell(
                                        dormitoryId,
                                        hostel.id,
                                        day,
                                        row.field,
                                        value,
                                      );
                                      setSaveError('');
                                      refresh();
                                    }}
                                  />
                                ) : (
                                  <output
                                    className={error ? styles.error : undefined}
                                    title={
                                      error ??
                                      row.formula ??
                                      (row.link ? 'Значение из другой таблицы' : undefined)
                                    }
                                  >
                                    {error || value == null
                                      ? '—'
                                      : row.displayPercent
                                        ? formatPercent(value)
                                        : formatWholeNumber(value, false)}
                                  </output>
                                )}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </WorkingTable>
                </div>
              </article>
            ))}
          </section>
        ))}
      {addingMonth && (
        <AddHostelDialog
          dormitoryId={dormitoryId}
          month={addingMonth}
          onClose={() => setAddingMonth(null)}
          onCreated={(startsOn) => {
            setCreateNotice(`Хостел добавлен с ${formatDate(startsOn)}.`);
            refresh();
          }}
        />
      )}
      {removing && (
        <RemoveHostelDialog
          dormitoryId={dormitoryId}
          hostel={removing.hostel}
          month={removing.month}
          onClose={() => setRemoving(null)}
          onRemoved={refresh}
        />
      )}
      {importingMonth && canImport && (
        <ImportPlacesDialog
          dormitoryId={dormitoryId}
          month={importingMonth.slice(0, 7)}
          onClose={() => setImportingMonth(null)}
          onImported={refresh}
        />
      )}
    </DormitoryTableFrame>
  );
}
