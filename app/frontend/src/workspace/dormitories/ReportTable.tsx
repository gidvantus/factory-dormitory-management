import { AutoGrowTextarea } from '../../components/AutoGrowTextarea';
import { FormulaResultFormat } from '../../components/FormulaResultFormat';
import { formatPercent } from '../../components/formatPercent';
import { formatWholeNumber } from '../../components/formatWholeNumber';
import { WorkingTable } from '../../components/WorkingTable';
import { ungroupClipboardNumber } from '../../components/tablePaste';
import type { TablePasteCell } from '../../components/tablePaste';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useUnsavedChanges } from '../../components/useUnsavedChanges';
import type { FormEvent } from 'react';

import { api, ApiError } from '../../api/client';
import type { ReportLink, ReportRow } from '../../api/client';
import { BUILTIN_BLOCK_NAMES } from '../../api/dashboardBlocks';
import type { BuiltinMetric } from '../../api/dashboardBlocks';
import { useExchangePermissions } from '../../auth/exchangePermissions';
import { Modal, ModalCancelButton } from '../../components/Modal';
import { useEditorPreview } from '../../components/EditorSurface';
import { EditorSection } from '../../components/EditorSection';
import { useOrganizedEditor } from '../../components/useOrganizedEditor';
import { dateNumber, formatDate } from '../dashboard/dates';
import type { DateRange } from '../dashboard/dates';
import styles from './ReportTable.module.css';
import { ReportLinkEditor } from './ReportLinkEditor';
import { useSettingsNavigation } from './settingsContext';
import { DormitoryTableFrame } from './DormitoryTableFrame';
import { useDormitoryPages } from './useDormitoryPages';
import { WholeNumberInput } from './WholeNumberInput';

interface Props {
  dormitoryId: string;
  range: DateRange;
}

const legacyMetrics: Record<string, BuiltinMetric> = {
  'Выход Итого': 'attendance',
  'Проживает Итого': 'residents',
  'Текучка Итого': 'turnover',
};

function reportBlockName(row: ReportRow): string | null {
  const metric = row.metric_key === undefined ? legacyMetrics[row.name] : row.metric_key;
  return metric ? (row.metric_block_name ?? BUILTIN_BLOCK_NAMES[metric]) : null;
}

function ReportFormulaMark({ row }: { row: ReportRow }): JSX.Element | null {
  if (!row.formula) return null;
  const blockName = reportBlockName(row);
  return (
    <sup
      className={`table-rule-mark ${blockName ? styles.mainFormula : ''}`}
      title={blockName ? `Основная строка · «${blockName}» в Обзоре\n${row.formula}` : row.formula}
      aria-label={blockName ? `Основная строка для блока «${blockName}»` : 'Формула'}
    >
      {blockName ? 'ƒ·' : 'ƒ'}
    </sup>
  );
}

function daysInRange(range: DateRange): string[] {
  const start = dateNumber(range.from);
  const end = dateNumber(range.to);
  const day = 86_400_000;
  return Array.from({ length: Math.round((end - start) / day) + 1 }, (_, index) =>
    new Date(start + index * day).toISOString().slice(0, 10),
  );
}

type ReportEditors = Map<HTMLInputElement, () => Promise<boolean>>;

function ReportCellInput({
  row,
  date,
  value,
  onSave,
  onError,
  editors,
  disabled,
}: {
  row: ReportRow;
  date: string;
  value: string;
  onSave: (value: string) => Promise<void>;
  onError: () => void;
  editors: ReportEditors;
  disabled: boolean;
}): JSX.Element {
  const [draft, setDraft] = useState(value);
  const [state, setState] = useState<'idle' | 'saving' | 'error'>('idle');
  const latest = useRef(value);
  const saved = useRef(value);
  useUnsavedChanges(draft !== saved.current);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const inFlight = useRef<Promise<boolean> | null>(null);
  const disposed = useRef(false);
  const saveRef = useRef(onSave);
  const errorRef = useRef(onError);
  saveRef.current = onSave;
  errorRef.current = onError;

  const flush = useCallback(async function save(): Promise<boolean> {
    if (inFlight.current) {
      await inFlight.current;
      return save();
    }
    const next = latest.current;
    if (next === saved.current) return true;
    if (!disposed.current) setState('saving');
    const operation = saveRef
      .current(next)
      .then(
        () => {
          saved.current = next;
          if (!disposed.current) setState('idle');
          return true;
        },
        () => {
          if (!disposed.current) {
            setState('error');
            errorRef.current();
          }
          return false;
        },
      )
      .finally(() => {
        inFlight.current = null;
      });
    inFlight.current = operation;
    return operation;
  }, []);

  const commit = useCallback((): Promise<boolean> => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    return flush();
  }, [flush]);

  useEffect(() => {
    if (latest.current === saved.current) {
      latest.current = value;
      saved.current = value;
      setDraft(value);
    }
  }, [value]);

  useEffect(() => {
    disposed.current = false;
    const element = input.current;
    if (element) editors.set(element, commit);
    return () => {
      if (element) editors.delete(element);
      disposed.current = true;
      if (timer.current) void commit();
    };
  }, [commit, editors]);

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

  return (
    <td data-report-date={date} data-sort-value={draft}>
      <div className={styles.cellEditor} data-save-state={state}>
        <WholeNumberInput
          inferDecimal
          ref={input}
          aria-label={`${row.name}, ${formatDate(date)}`}
          data-testid={`report-cell-${row.id}-${date}`}
          value={draft}
          onChange={(event) => change(event.target.value)}
          onBlur={() => void commit()}
          disabled={disabled}
          maxLength={200}
          title={
            state === 'error'
              ? 'Не удалось сохранить — измените значение или выйдите из ячейки'
              : undefined
          }
        />
        {state === 'error' && (
          <span className={styles.cellState} title="Ошибка сохранения">
            !
          </span>
        )}
      </div>
    </td>
  );
}

export function RowDialog({
  dormitoryId,
  row,
  rows,
  onClose,
  onChanged,
  inline = false,
  onBusyChange,
  initialLink = null,
}: {
  dormitoryId: string;
  row: ReportRow | null;
  rows: ReportRow[];
  onClose: () => void;
  onChanged: () => void;
  inline?: boolean;
  onBusyChange?: (busy: boolean) => void;
  initialLink?: ReportLink | null;
}): JSX.Element {
  const organized = useOrganizedEditor();
  const blockName = row && reportBlockName(row);
  const required = !!blockName;
  const formulaRef = useRef<HTMLTextAreaElement | null>(null);
  const [referenceQuery, setReferenceQuery] = useState('');
  const [name, setName] = useState(row?.name ?? '');
  const [mode, setMode] = useState<'manual' | 'formula' | 'link'>(
    required || row?.formula ? 'formula' : row?.link || initialLink ? 'link' : 'manual',
  );
  const [link, setLink] = useState<ReportLink | null>(row?.link ?? initialLink);
  const [formula, setFormula] = useState(row?.formula ?? (required ? '=0' : '='));
  const [displayPercent, setDisplayPercent] = useState(row?.display_percent ?? false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  useEffect(() => {
    onBusyChange?.(saving || deleting);
    return () => onBusyChange?.(false);
  }, [saving, deleting, onBusyChange]);
  const [error, setError] = useState('');
  useEditorPreview('report-row', {
    rowId: row?.id ?? null,
    name,
    mode,
    formula,
    link,
    displayPercent,
  });

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (saving || deleting) return;
    if (organized && !name.trim()) {
      setError('Укажите название строки.');
      return;
    }
    if (mode === 'link' && !link) {
      setError('Выберите таблицу, столбец и настройте условие подсчёта.');
      return;
    }
    setSaving(true);
    setError('');
    const percent = mode === 'formula' && displayPercent;
    try {
      if (row) {
        await api.updateReportRow(
          dormitoryId,
          row.id,
          name,
          mode === 'formula' ? formula : null,
          mode === 'link' ? link : row.link ? null : undefined,
          percent !== (row.display_percent ?? false) ? percent : undefined,
        );
      } else {
        await api.createReportRow(
          dormitoryId,
          name,
          mode === 'formula' ? formula : null,
          mode === 'link' ? link : undefined,
          percent || undefined,
        );
      }
      onChanged();
      onClose();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось сохранить строку.');
    } finally {
      setSaving(false);
    }
  }

  async function remove(): Promise<void> {
    if (!row || deleting) return;
    setDeleting(true);
    setError('');
    try {
      await api.deleteReportRow(dormitoryId, row.id);
      onChanged();
      onClose();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось удалить строку.');
      setConfirmDelete(false);
    } finally {
      setDeleting(false);
    }
  }

  function insertFormula(text: string): void {
    if (!organized) {
      setFormula((current) => `${current}${text}`);
      return;
    }
    const element = formulaRef.current;
    const start = element?.selectionStart ?? formula.length,
      end = element?.selectionEnd ?? start;
    setFormula((current) => current.slice(0, start) + text + current.slice(end));
    setTimeout(() => {
      element?.focus();
      element?.setSelectionRange(start + text.length, start + text.length);
    }, 0);
  }
  const deleteControls =
    row &&
    !required &&
    (confirmDelete ? (
      <button
        type="button"
        className={`btn btn--danger ${styles.dialogDelete}`}
        onClick={() => void remove()}
        disabled={saving || deleting}
      >
        Подтвердить удаление
      </button>
    ) : (
      <button
        type="button"
        className={`btn btn--ghost ${styles.dialogDelete}`}
        onClick={() => setConfirmDelete(true)}
        disabled={saving || deleting}
      >
        Удалить строку
      </button>
    ));
  const content = (
    <form className={styles.rowForm} noValidate onSubmit={(event) => void submit(event)}>
      <EditorSection
        title="Название строки"
        description="Так строка будет называться в отчёте и в ссылках из других формул."
      >
        <label className={styles.field} htmlFor="report-row-name">
          Название строки
          <input
            id="report-row-name"
            data-testid="report-row-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
            required
            disabled={saving || deleting}
            placeholder="Например, Проживающие"
          />
        </label>
        {required && (
          <p className={styles.formulaHelp}>
            Основная строка отчёта. Её формула определяет значения блока «{blockName}» в «Обзоре».
            Связь сохраняется при переименовании.
          </p>
        )}
      </EditorSection>
      <EditorSection
        title="Способ заполнения"
        description="Выбор определяет, какие настройки нужны ниже."
      >
        <fieldset className={styles.modeGroup} disabled={saving || deleting}>
          <legend>Как заполняется строка</legend>
          <label>
            <input
              type="radio"
              name="report-row-mode"
              checked={mode === 'manual'}
              disabled={required}
              onChange={() => setMode('manual')}
            />{' '}
            {organized ? (
              <span>
                <strong>Вручную по дням</strong>
                <small>Значения вводятся в ячейки отчёта.</small>
              </span>
            ) : (
              'Вручную по дням'
            )}
          </label>
          <label>
            <input
              type="radio"
              name="report-row-mode"
              checked={mode === 'formula'}
              onChange={() => setMode('formula')}
            />{' '}
            {organized ? (
              <span>
                <strong>Формулой для всех дней</strong>
                <small>Выражение рассчитывает каждую дату.</small>
              </span>
            ) : (
              'Формулой для всех дней'
            )}
          </label>
          <label>
            <input
              type="radio"
              name="report-row-mode"
              checked={mode === 'link'}
              disabled={required}
              onChange={() => setMode('link')}
            />{' '}
            {organized ? (
              <span>
                <strong>Связь с таблицей</strong>
                <small>Количество берётся из выбранного источника.</small>
              </span>
            ) : (
              'Связь с таблицей'
            )}
          </label>
        </fieldset>
        {organized && mode === 'manual' && (
          <p className={styles.formulaHelp}>
            После сохранения значения этой строки можно вводить по дням непосредственно в отчёте.
          </p>
        )}
      </EditorSection>
      {mode === 'link' && (
        <EditorSection
          title="Источник и правило подсчёта"
          description="Сначала выберите таблицу, затем столбец, условие и дату распределения."
        >
          <ReportLinkEditor
            dormitoryId={dormitoryId}
            initial={link}
            onChange={setLink}
            disabled={saving || deleting}
          />
        </EditorSection>
      )}
      {mode === 'link' && row && !row.formula && !row.link && (
        <p className={styles.warning}>
          При переходе на связь введённые значения этой строки будут удалены и заменены
          автоматическим подсчётом.
        </p>
      )}
      {mode === 'formula' && (
        <>
          <EditorSection
            title="Выражение"
            description="Можно сочетать несколько действий и скобки. Формула применяется к каждой дате отдельно."
          >
            <label className={styles.field} htmlFor="report-row-formula">
              Формула
              <AutoGrowTextarea
                ref={formulaRef}
                id="report-row-formula"
                data-testid="report-row-formula"
                value={formula}
                onChange={(event) => setFormula(event.target.value)}
                maxLength={1000}
                required
                disabled={saving || deleting}
                rows={3}
                spellCheck={false}
                placeholder="=([Проживает М]+[Проживает Ж])+[Прибыло]-[Выбыло]"
              />
            </label>
            <FormulaResultFormat
              className={styles.field}
              percent={displayPercent}
              onChange={setDisplayPercent}
              disabled={saving || deleting}
            />
            {organized && (
              <div className={styles.references} aria-label="Действия формулы">
                {['+', '-', '*', '/', '(', ')'].map((operator) => (
                  <button
                    key={operator}
                    type="button"
                    disabled={saving || deleting}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => insertFormula(operator)}
                  >
                    {operator}
                  </button>
                ))}
              </div>
            )}
            <p className={styles.formulaHelp}>
              Используйте названия других строк в квадратных скобках и знаки + − * /. Формула
              считает каждую дату отдельно. Пустая ячейка считается нулём.
            </p>
          </EditorSection>
          {rows.filter((item) => item.id !== row?.id).length > 0 && (
            <EditorSection
              title="Строки для формулы"
              description="Нажмите название: ссылка вставится в позицию курсора в выражении."
            >
              {organized && (
                <label className={styles.field}>
                  Найти строку отчёта
                  <input
                    value={referenceQuery}
                    onChange={(event) => setReferenceQuery(event.target.value)}
                    placeholder="Например, проживает"
                  />
                </label>
              )}
              <div className={styles.references}>
                <span>Вставить строку:</span>
                {rows
                  .filter(
                    (item) =>
                      item.id !== row?.id &&
                      (!organized ||
                        item.name
                          .toLocaleLowerCase('ru')
                          .includes(referenceQuery.toLocaleLowerCase('ru'))),
                  )
                  .map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      disabled={saving || deleting}
                      onMouseDown={(event) => {
                        if (organized) event.preventDefault();
                      }}
                      onClick={() => insertFormula(`[${item.name}]`)}
                    >
                      {item.name}
                    </button>
                  ))}
              </div>
            </EditorSection>
          )}
          {row && !required && !row.formula && (
            <p className={styles.warning}>
              При переходе на формулу введённые значения этой строки будут удалены.
            </p>
          )}
        </>
      )}
      {error && (
        <p className={styles.formError} role="alert">
          {error}
        </p>
      )}
      {organized && row && !required && (
        <EditorSection
          title="Удаление строки"
          tone="danger"
          description="Удаление — отдельное действие. Зависимые формулы проверяются перед удалением."
        >
          {deleteControls}
        </EditorSection>
      )}
      <div className="dialog-actions">
        {!organized && deleteControls}
        <ModalCancelButton
          onClick={onClose}
          type="button"
          className="btn btn--ghost btn--compact"

          disabled={saving || deleting}
        >
          Отмена
        </ModalCancelButton>
        <button
          type="submit"
          className="btn btn--primary"
          aria-busy={saving}
          disabled={saving || deleting}
        >
          Сохранить
        </button>
      </div>
    </form>
  );
  return inline ? (
    <div>
      <h3>{row ? 'Настроить строку' : 'Добавить строку'}</h3>
      {content}
    </div>
  ) : (
    <Modal
      title={row ? 'Настроить строку' : 'Добавить строку'}
      testId="report-row-modal"
      onClose={onClose}
      closeDisabled={saving || deleting}
    >
      {content}
    </Modal>
  );
}

function SaveTemplateDialog({
  dormitoryId,
  rowCount,
  onClose,
  onSaved,
}: {
  dormitoryId: string;
  rowCount: number;
  onClose: () => void;
  onSaved: (name: string) => void;
}): JSX.Element {
  const [name, setName] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (saving) return;
    const normalized = name.trim().replace(/\s+/g, ' ');
    if (!normalized) {
      setError('Укажите название шаблона.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const template = await api.saveReportTemplate(dormitoryId, normalized);
      onSaved(template.name);
      onClose();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось сохранить шаблон.');
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title="Сохранить шаблон отчёта"
      testId="save-report-template-modal"
      onClose={onClose}
      closeDisabled={saving}
    >
      <form className={styles.rowForm} noValidate onSubmit={(event) => void submit(event)}>
        <p className={styles.formulaHelp}>
          Шаблон сохранит {rowCount} строк вместе с формулами, связями и цветами строк и столбцов.
          Значения ячеек в шаблон не попадут.
        </p>
        <label className={styles.field} htmlFor="report-template-name">
          Название шаблона
          <input
            id="report-template-name"
            data-testid="report-template-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
            disabled={saving}
            placeholder="Например, Стандартный отчёт"
          />
        </label>
        {error && (
          <p className={styles.formError} role="alert">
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
          <button type="submit" className="btn btn--primary" aria-busy={saving} disabled={saving}>
            Сохранить шаблон
          </button>
        </div>
      </form>
    </Modal>
  );
}

export function ReportTable({ dormitoryId, range }: Props): JSX.Element {
  const permissions = useExchangePermissions();
  const canEditTableSettings = permissions.table_settings_enabled !== false;
  const canEditStructure = permissions.report_structure_enabled !== false;
  const settings = useSettingsNavigation();
  const settingsRevision = settings?.revision;
  const [rows, setRows] = useState<ReportRow[]>([]);
  const [outline, setOutline] = useState<ReportRow[]>([]);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [moveError, setMoveError] = useState('');
  const [movingRow, setMovingRow] = useState<number | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [editing, setEditing] = useState<ReportRow | null | 'new'>(null);
  const [templateDialogOpen, setTemplateDialogOpen] = useState(false);
  const [templateNotice, setTemplateNotice] = useState('');
  const [pasting, setPasting] = useState(false);
  const editors = useRef<ReportEditors>(new Map()).current;
  const loadedRange = useRef('');
  const rangeKey = `${dormitoryId}:${range.from}:${range.to}`;
  const [loadingPage, setLoadingPage] = useState(true);
  const refresh = useCallback(() => setAttempt((current) => current + 1), []);
  const pager = useDormitoryPages(dormitoryId, rangeKey, refresh, setError);
  const { options: pagingOptions, setInfo } = pager;

  useEffect(() => {
    const controller = new AbortController();
    const background = loadedRange.current === rangeKey;
    setLoadingPage(true);
    if (!background) setStatus('loading');
    void api
      .report(dormitoryId, range.from, range.to, controller.signal, pagingOptions)
      .then((report) => {
        if (!controller.signal.aborted) {
          setRows(report.rows);
          setOutline(report.outline ?? report.rows);
          setInfo({ page: report.page ?? 1, total: report.total ?? report.rows.length });
          loadedRange.current = rangeKey;
          setError('');
          setStatus('ready');
        }
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) {
          setError(caught instanceof ApiError ? caught.message : 'Не удалось загрузить отчёт.');
          if (!background) setStatus('error');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingPage(false);
      });
    return () => controller.abort();
  }, [
    dormitoryId,
    range.from,
    range.to,
    rangeKey,
    attempt,
    settingsRevision,
    pagingOptions,
    setInfo,
  ]);

  const days = daysInRange(range);

  async function pasteReportCells(cells: TablePasteCell[]): Promise<void> {
    const changes = cells.map(({ cell, value }) => ({
      row_id: Number(cell.parentElement?.dataset.reportRow),
      report_date: cell.dataset.reportDate ?? '',
      value: ungroupClipboardNumber(value),
    }));
    if (changes.some(({ value }) => value.length > 200 || /[\n\0]/.test(value)))
      throw new Error('В ячейку отчёта можно вставить одну строку длиной до 200 символов.');
    setPasting(true);
    try {
      const pending = cells.flatMap(({ cell }) => {
        const input = cell.querySelector('input');
        const commit = input && editors.get(input);
        return commit ? [commit()] : [];
      });
      if ((await Promise.all(pending)).includes(false))
        throw new Error('Сначала исправьте ошибки сохранения в выбранных ячейках.');
      await api.saveReportCells(dormitoryId, changes);
      setSaveError('');
      refresh();
    } finally {
      setPasting(false);
    }
  }

  async function moveRow(rowId: number, direction: 'up' | 'down'): Promise<void> {
    if (movingRow !== null) return;
    setMovingRow(rowId);
    setMoveError('');
    try {
      await api.moveReportRow(dormitoryId, rowId, direction);
      refresh();
    } catch (caught) {
      setMoveError(
        caught instanceof ApiError ? caught.message : 'Не удалось изменить порядок строк.',
      );
    } finally {
      setMovingRow(null);
    }
  }

  return (
    <DormitoryTableFrame
      paging={
        status === 'ready' && { pager, loading: loadingPage, label: 'Поиск по названию строки' }
      }
      className={styles.report}
      aria-labelledby="report-title"
      data-testid="dormitory-report"
      heading={
        <div className={styles.reportHeading}>
          <h2 id="report-title">Общий отчёт</h2>
          <p data-testid="dormitory-period-applied">
            Период: {formatDate(range.from)} — {formatDate(range.to)}
          </p>
          <p>
            Строки настраиваются отдельно для каждого общежития. Обычные ячейки сохраняются
            автоматически.
          </p>
        </div>
      }
      secondary={
        canEditTableSettings && (
          <button
            className="btn btn--ghost btn--compact"
            type="button"
            onClick={() => setTemplateDialogOpen(true)}
            disabled={status !== 'ready' || outline.length === 0}
            data-testid="report-save-template"
          >
            Сохранить как шаблон
          </button>
        )
      }
      addRow={
        canEditStructure ? (
          <button
            className="btn btn--primary btn--compact"
            type="button"
            onClick={() => setEditing('new')}
            data-testid="report-add-row"
          >
            + Добавить строку
          </button>
        ) : undefined
      }
    >
      {templateNotice && (
        <p className={styles.templateNotice} role="status">
          Шаблон «{templateNotice}» сохранён. Его можно выбрать при создании общежития.
        </p>
      )}
      {saveError && (
        <p className={styles.saveError} role="alert">
          {saveError} Проверьте соединение и повторите ввод.
        </p>
      )}
      {moveError && (
        <p className={styles.saveError} role="alert">
          {moveError}
        </p>
      )}
      {status === 'ready' && error && (
        <p className={styles.saveError} role="alert">
          {error}{' '}
          <button className="link-button" type="button" onClick={refresh}>
            Повторить
          </button>
        </p>
      )}
      {status === 'loading' && (
        <p className={styles.status} role="status">
          Загружаем отчёт…
        </p>
      )}
      {status === 'error' && (
        <div className={styles.loadError} role="alert">
          <p>{error}</p>
          <button type="button" className="link-button" onClick={refresh}>
            Повторить
          </button>
        </div>
      )}
      {status === 'ready' && rows.length === 0 && pager.search && (
        <p>По запросу строки не найдены.</p>
      )}
      {status === 'ready' && rows.length === 0 && !pager.search && (
        <div className={styles.empty}>
          <strong>Пока нет строк отчёта</strong>
        </div>
      )}
      {status === 'ready' && rows.length > 0 && (
        <div className={styles.tableFrame}>
          <div className={styles.tableScroll}>
            <WorkingTable
              className={styles.table}
              stickyHeader
              {...pager.tableProps}
              pasteCells={pasteReportCells}
              readOnly={settings?.readOnly}
              revisionKey={outline.map((row) => `${row.id}:${row.position}`).join('|')}
              viewKey={
                location.pathname.startsWith('/preview/')
                  ? undefined
                  : `dormitories/${dormitoryId}/table-views/report`
              }
              columns={[
                { id: 'name', label: 'Наименование' },
                ...days.map((day) => ({ id: day, label: formatDate(day, false), compact: true })),
              ]}
            >
              <thead>
                <tr>
                  <th scope="col">Наименование</th>
                  {days.map((day) => (
                    <th scope="col" key={day}>
                      {formatDate(day, false)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id} data-report-row={row.id}>
                    <th scope="row">
                      <div className={styles.rowName}>
                        {canEditStructure ? (
                          <button
                            type="button"
                            onClick={() => setEditing(row)}
                            aria-label={`Настроить строку ${row.name}`}
                            data-testid={`report-edit-row-${row.id}`}
                          >
                            {row.name}
                            <ReportFormulaMark row={row} />
                            {row.link && (
                              <sup
                                className="table-rule-mark"
                                title="Количество записей из другой таблицы"
                                aria-label="Связь с таблицей"
                              >
                                ↗
                              </sup>
                            )}
                          </button>
                        ) : (
                          <span>
                            {row.name}
                            <ReportFormulaMark row={row} />
                          </span>
                        )}
                        {canEditStructure && (
                          <span className={styles.rowMove} data-table-fixed-controls>
                            <button
                              type="button"
                              aria-label={`Переместить строку ${row.name} вверх`}
                              title="Переместить вверх"
                              disabled={row.id === outline[0]?.id || movingRow !== null}
                              onClick={() => void moveRow(row.id, 'up')}
                            >
                              ↑
                            </button>
                            <button
                              type="button"
                              aria-label={`Переместить строку ${row.name} вниз`}
                              title="Переместить вниз"
                              disabled={row.id === outline.at(-1)?.id || movingRow !== null}
                              onClick={() => void moveRow(row.id, 'down')}
                            >
                              ↓
                            </button>
                          </span>
                        )}
                      </div>
                    </th>
                    {days.map((day) => {
                      const value = row.values[day];
                      const error = row.errors[day];
                      return row.formula || row.link ? (
                        <td key={day} data-report-date={day} data-sort-value={error ? '' : value}>
                          <output
                            className={error ? styles.formulaError : styles.formulaValue}
                            title={error || row.formula || 'Количество подходящих записей'}
                          >
                            {error || value == null
                              ? '—'
                              : row.display_percent || row.percent_dates?.includes(day)
                                ? formatPercent(value)
                                : formatWholeNumber(value, false)}
                          </output>
                        </td>
                      ) : (
                        <ReportCellInput
                          key={day}
                          row={row}
                          date={day}
                          value={value ?? ''}
                          editors={editors}
                          disabled={pasting || !!settings?.readOnly}
                          onSave={async (value) => {
                            await api.saveReportCell(dormitoryId, row.id, day, value);
                            setSaveError('');
                            refresh();
                          }}
                          onError={() => setSaveError('Не удалось сохранить ячейку.')}
                        />
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </WorkingTable>
          </div>
          <div className={styles.tableFooter}>
            <span>
              {rows.length} строк · {days.length} дат
            </span>
            <span>Формула автоматически рассчитывается для каждой даты</span>
          </div>
        </div>
      )}
      {canEditStructure && editing && (
        <RowDialog
          dormitoryId={dormitoryId}
          row={editing === 'new' ? null : editing}
          rows={outline}
          onClose={() => setEditing(null)}
          onChanged={refresh}
        />
      )}
      {templateDialogOpen && (
        <SaveTemplateDialog
          dormitoryId={dormitoryId}
          rowCount={rows.length}
          onClose={() => setTemplateDialogOpen(false)}
          onSaved={setTemplateNotice}
        />
      )}
    </DormitoryTableFrame>
  );
}
