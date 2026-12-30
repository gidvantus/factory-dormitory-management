import { useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../../api/client';
import type { ArrivalDecision, CellValue, CustomTab, DormitoryArrivalRow } from '../../api/client';
import { canEdit, useExchangePermissions } from '../../auth/exchangePermissions';
import { Modal } from '../../components/Modal';
import { WorkingTable } from '../../components/WorkingTable';
import { formatWholeNumber } from '../../components/formatWholeNumber';
import { EmployeeCardLink } from '../personnel/EmployeeCardLink';
import type { DateRange } from '../dashboard/dates';
import { formatDate } from '../dashboard/dates';
import { ArrivalInflowSettings } from './ArrivalInflowSettings';
import { useColumns } from './tableColumnsContext';
import { DormitoryTableFrame } from './DormitoryTableFrame';
import { tablePage, useDormitoryPages } from './useDormitoryPages';
import styles from './OutflowTable.module.css';
import s from './DormitoryArrivals.module.css';

function display(value: CellValue | undefined, kind: string): string {
  if (value == null || value === '') return '—';
  if (typeof value === 'boolean') return value ? 'Да' : 'Нет';
  if (kind === 'date' && typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value))
    return formatDate(value);
  return kind === 'number' ? formatWholeNumber(value, false) : String(value);
}

export function DormitoryArrivalTable({
  dormitoryId,
  tab,
  range,
}: {
  dormitoryId: string;
  tab: CustomTab;
  range: DateRange;
}): JSX.Element {
  const {
    columns,
    loading: columnsLoading,
    error: columnsError,
    personnelFields,
    reload,
  } = useColumns();
  const [schema, setSchema] = useState<{
    revision: number;
    columns: Record<string, string>;
  } | null>(null);
  const seenRevision = useRef(tab.options?.arrival_schema_revision);
  const sources =
    schema && schema.revision >= (tab.options?.arrival_schema_revision ?? 0)
      ? schema.columns
      : tab.options?.arrival_columns;
  useEffect(() => {
    if (schema && schema.revision !== seenRevision.current) {
      seenRevision.current = schema.revision;
      reload();
    }
  }, [schema, reload]);
  const visible = columns.filter((column) => !column.archived && column.kind !== 'action');
  const [rows, setRows] = useState<DormitoryArrivalRow[] | null>(null);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [saving, setSaving] = useState(false);
  const [mappingBusy, setMappingBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [notice, setNotice] = useState('');
  const [setup, setSetup] = useState<{ row: DormitoryArrivalRow; message: string } | null>(null);
  const canConfigure = canEdit(useExchangePermissions(), 'table_settings');
  const nameColumn = visible.find((col) => sources?.[String(col.id)] === 'full_name');
  const nameOf = (row: DormitoryArrivalRow) =>
    String(row.custom_values[String(nameColumn?.id)] || 'Сотрудник');

  async function mark(row: DormitoryArrivalRow, status: ArrivalDecision): Promise<void> {
    if (saving) return;
    setSaving(true);
    setNotice('');
    setProblem('');
    try {
      await api.markDormitoryArrival(dormitoryId, tab.id, row, status);
      setNotice(
        status === 'arrived'
          ? `${nameOf(row)} — приезд подтверждён, запись добавлена в «Приток».`
          : `${nameOf(row)} — сохранён статус «Не приехал».`,
      );
      setAttempt((n) => n + 1);
    } catch (caught) {
      const message =
        caught instanceof ApiError ? caught.message : 'Не удалось сохранить статус заезда.';
      if (
        caught instanceof ApiError &&
        caught.detail &&
        typeof caught.detail === 'object' &&
        'code' in caught.detail &&
        caught.detail.code === 'arrival_mapping'
      ) {
        if (canConfigure) setSetup({ row, message });
        else
          setProblem(
            `${message} Обратитесь к сотруднику с правом настройки таблиц. Статус не изменился.`,
          );
      } else {
        setProblem(message);
        if (caught instanceof ApiError && caught.status === 409) setAttempt((n) => n + 1);
      }
    } finally {
      setSaving(false);
    }
  }
  const mapping = JSON.stringify(tab.options?.arrival_columns ?? {});
  const withPeriod = tab.options?.period_mode !== 'none';
  const pager = useDormitoryPages(
    dormitoryId,
    `${tab.id}:${range.from}:${range.to}`,
    () => setAttempt((n) => n + 1),
    setError,
  );
  const { options: pagingOptions, setInfo } = pager;
  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    setError('');
    const refresh = (): void => {
      if (pending || document.visibilityState === 'hidden') return;
      pending = true;
      setRefreshing(true);
      void api
        .dormitoryArrivalRows(
          dormitoryId,
          tab.id,
          controller.signal,
          withPeriod ? { from: range.from, to: range.to } : undefined,
          pagingOptions,
        )
        .then((items) => {
          if (!controller.signal.aborted) {
            const page = tablePage(items);
            if (
              !Array.isArray(items) &&
              items.arrival_schema_revision != null &&
              items.arrival_columns
            ) {
              setSchema({
                revision: items.arrival_schema_revision,
                columns: items.arrival_columns,
              });
            }
            setRows(page.rows);
            setInfo({ page: page.page, total: page.total });
            setError('');
          }
        })
        .catch((caught: unknown) => {
          if (!controller.signal.aborted)
            setError(
              caught instanceof ApiError ? caught.message : 'Не удалось обновить план заездов.',
            );
        })
        .finally(() => {
          pending = false;
          if (!controller.signal.aborted) setRefreshing(false);
        });
    };
    refresh();
    const timer = window.setInterval(refresh, 30_000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [
    dormitoryId,
    tab.id,
    range.from,
    range.to,
    withPeriod,
    mapping,
    attempt,
    pagingOptions,
    setInfo,
  ]);
  return (
    <DormitoryTableFrame
      className={styles.page}
      data-testid="dormitory-arrival-table"
      heading={<h2>{tab.name}</h2>}
      paging={rows !== null && { pager, loading: refreshing }}
      primary={
        <button
          type="button"
          className="btn btn--ghost btn--compact"
          disabled={refreshing}
          onClick={() => setAttempt((value) => value + 1)}
        >
          Обновить
        </button>
      }
    >
      <p className={s.hint}>
        {tab.is_active
          ? '«Приехал» добавит сотрудника в «Приток». Заселение оформляется в «Притоке».'
          : 'План заездов доступен только для просмотра.'}
      </p>
      {problem && (
        <p className={styles.error} role="alert">
          {problem}
        </p>
      )}
      {notice && (
        <p className={s.feedback} role="status">
          {notice}
        </p>
      )}
      {setup && (
        <Modal
          title="Куда перенести данные"
          testId="arrival-inflow-dialog"
          onClose={() => setSetup(null)}
          closeDisabled={mappingBusy}
          protectChanges={false}
        >
          <p className={s.mappingNote}>
            {nameOf(setup.row)} · {formatDate(setup.row.date)}
            <br />
            {setup.message}
          </p>
          <ArrivalInflowSettings
            dormitoryId={dormitoryId}
            tabId={tab.id}
            onBusy={setMappingBusy}
            onSaved={() => {
              setSetup(null);
              void mark(setup.row, 'arrived');
            }}
          />
        </Modal>
      )}
      {columnsError && <p role="alert">{columnsError}</p>}
      {error && (
        <p role="alert">
          {error}
          {rows && ' Показаны ранее загруженные данные.'}
        </p>
      )}
      {(columnsLoading || (rows === null && !error)) && (
        <p role="status">Загружаем план заездов…</p>
      )}
      {!columnsLoading && rows !== null && !columnsError && (
        <div className={styles.tableScroll}>
          <WorkingTable
            className={styles.table}
            {...pager.tableProps}
            stickyHeader
            aria-label={tab.name}
            viewKey={`dormitories/${dormitoryId}/table-views/${tab.table_key}`}
            readOnly={!tab.is_active}
            columns={[
              ...visible.map((column) => ({
                id: String(column.id),
                label: column.name,
                kind: column.kind,
                compact: sources?.[String(column.id)] === 'status',
                minWidth: sources?.[String(column.id)] === 'status' ? 132 : undefined,
              })),
              ...(tab.is_active
                ? [
                    {
                      id: 'arrival-actions',
                      label: 'Действия',
                      kind: 'action',
                      sortable: false,
                      minWidth: 220,
                    },
                  ]
                : []),
            ]}
          >
            <thead>
              <tr>
                {visible.map((column) => (
                  <th scope="col" key={column.id}>
                    {column.name}
                  </th>
                ))}
                {tab.is_active && <th scope="col">Действия</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  {visible.map((column) => {
                    const value = row.custom_values[String(column.id)];
                    const fromCard =
                      row.employee_columns?.includes(String(column.id)) ||
                      personnelFields?.personnel_number === column.id ||
                      personnelFields?.phone === column.id;
                    const text = display(value, fromCard ? 'text' : column.kind);
                    const isFullName = sources?.[String(column.id)] === 'full_name';
                    return (
                      <td key={column.id} data-sort-value={value == null ? '' : String(value)}>
                        {isFullName ? (
                          <EmployeeCardLink
                            employeeId={row.employee_id}
                            name={text}
                            onEmployeeChange={() => setAttempt((value) => value + 1)}
                            linkTestId={`arrival-employee-link-${row.id}`}
                            textTestId={`arrival-name-${row.id}`}
                          />
                        ) : sources?.[String(column.id)] === 'status' ? (
                          <span className={s.status} data-state={row.status}>
                            {text}
                          </span>
                        ) : (
                          text
                        )}
                      </td>
                    );
                  })}
                  {tab.is_active && (
                    <td>
                      {row.status === 'arrived' || row.status === 'cancelled' ? (
                        '—'
                      ) : !row.has_name ? (
                        <span className={s.hint}>Укажите сотрудника в плане</span>
                      ) : (
                        <div
                          className={s.actions}
                          role="group"
                          aria-label={`Действия для ${nameOf(row)}`}
                        >
                          <button
                            type="button"
                            className="btn btn--primary btn--compact"
                            disabled={saving || refreshing || !row.employee_id}
                            title={
                              !row.employee_id
                                ? 'Сначала выберите карточку сотрудника в плане заездов'
                                : undefined
                            }
                            onClick={() => void mark(row, 'arrived')}
                          >
                            Приехал
                          </button>
                          {row.status === 'expected' && (
                            <button
                              type="button"
                              className="btn btn--ghost btn--compact"
                              disabled={saving || refreshing}
                              onClick={() => void mark(row, 'no_show')}
                            >
                              Не приехал
                            </button>
                          )}
                          {!row.employee_id && <small>Выберите карточку в плане заездов</small>}
                        </div>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </WorkingTable>
          {!rows.length && <p>За выбранный период заездов нет.</p>}
        </div>
      )}
    </DormitoryTableFrame>
  );
}
