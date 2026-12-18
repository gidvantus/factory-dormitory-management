import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { ApiError, waitForDormitoryWrites } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type { EmployeeLookup, SourceTable } from '../../api/personnel';
import { Modal, ModalCancelButton } from '../../components/Modal';
import s from './Personnel.module.css';

/**
 * Пикер сотрудника для новой строки общежития (#350).
 *
 * Строка ссылается только на существующую карточку: поиск идёт по ФИО,
 * табельному номеру и телефону. Одно совпадение подставляется сразу, несколько
 * показываются списком, при отсутствии создавать карточку здесь нельзя.
 */
export function EmployeePicker({
  dormitoryId,
  tableKey,
  title = 'Добавить строку',
  intro,
  onClose,
  onSaved,
  onSelect,
  renderExtra,
  save,
}: {
  dormitoryId?: string;
  tableKey?: SourceTable;
  title?: string;
  intro?: ReactNode;
  onClose: () => void;
  onSaved: () => void;
  /** Выбрать карточку без создания строки общежития. */
  onSelect?: (employee: EmployeeLookup) => void | Promise<void>;
  renderExtra?: (employee: EmployeeLookup) => ReactNode;
  save?: (employee: EmployeeLookup) => Promise<unknown>;
}): JSX.Element {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<EmployeeLookup[]>([]);
  const [selected, setSelected] = useState<EmployeeLookup | null>(null);
  const [searching, setSearching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const trimmed = query.trim();
  // Занятость проверяется для таблиц общежития и плана заезда (#422).
  const occupancyDormitoryId =
    tableKey === 'residents' || tableKey === 'inflow' || tableKey === 'outflow'
      ? dormitoryId
      : onSelect
        ? dormitoryId
        : undefined;

  useEffect(() => {
    if (!trimmed) {
      setResults([]);
      setSearching(false);
      return;
    }
    const controller = new AbortController();
    setSearching(true);
    const timer = window.setTimeout(() => {
      void personnelApi
        .searchEmployees(trimmed, occupancyDormitoryId, controller.signal)
        .then((page) => {
          if (controller.signal.aborted) return;
          setResults(page.items);
          const only = page.items.length === 1 ? page.items[0] : null;
          setSelected(only && !only.occupied ? only : null);
          setSearching(false);
        })
        .catch((caught) => {
          if (controller.signal.aborted) return;
          setError(caught instanceof ApiError ? caught.message : 'Не удалось найти сотрудника.');
          setSearching(false);
        });
    }, 300);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [trimmed, occupancyDormitoryId]);

  async function submit(): Promise<void> {
    if (!selected || selected.occupied || busy) return;
    setBusy(true);
    setError('');
    try {
      if (onSelect) {
        await onSelect(selected);
      } else {
        if (!dormitoryId || !tableKey) return;
        await waitForDormitoryWrites(dormitoryId);
        if (save) await save(selected);
        else await personnelApi.createRow(Number(dormitoryId), tableKey, selected.id);
      }
      onSaved();
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught.message
          : onSelect
            ? 'Не удалось выбрать сотрудника.'
            : 'Не удалось добавить строку.',
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      title={title}
      testId="employee-picker"
      panelClassName={s.modal}
      onClose={onClose}
      closeDisabled={busy}
    >
      <form
        className={s.form}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <p>
          {intro ?? (
            <>
              Найдите сотрудника по ФИО, табельному номеру или телефону. Карточки создаются в
              разделе «Персонал».
            </>
          )}
        </p>
        <label>
          Сотрудник
          <input
            autoFocus
            data-testid="employee-picker-search"
            type="search"
            value={query}
            maxLength={255}
            placeholder="ФИО, табельный номер или телефон"
            disabled={busy}
            onChange={(event) => {
              setQuery(event.target.value);
              setSelected(null);
              setError('');
            }}
          />
        </label>
        {searching && <p role="status">Ищем сотрудника…</p>}
        {!searching && trimmed && !error && !results.length && (
          <p data-testid="employee-picker-empty">
            Создайте карточку в разделе{' '}
            <a href="/cabinet/personnel?view=list" target="_blank" rel="noreferrer">
              Персонал
            </a>
            .
          </p>
        )}
        {results.length > 0 && (
          <section className={s.softCard} aria-label="Найденные сотрудники">
            {results.map((employee) => (
              <label className={s.candidate} key={employee.id}>
                <input
                  type="radio"
                  name="employee-picker-choice"
                  data-testid={`employee-picker-option-${employee.id}`}
                  disabled={busy || Boolean(employee.occupied)}
                  checked={selected?.id === employee.id}
                  onChange={() => {
                    if (!employee.occupied) setSelected(employee);
                  }}
                />
                <span>
                  <strong>{employee.full_name ?? 'ФИО не указано'}</strong>
                  <small>
                    Т/н {employee.personnel_number ?? '—'} · {employee.phone ?? 'телефон не указан'}
                  </small>
                  {employee.occupied && (
                    <span className={s.busy} data-testid={`employee-picker-busy-${employee.id}`}>
                      {employee.occupied.message}
                    </span>
                  )}
                </span>
              </label>
            ))}
          </section>
        )}
        {selected && renderExtra?.(selected)}
        {error && (
          <p role="alert" data-testid="employee-picker-error" className={s.error}>
            {error}
          </p>
        )}
        <div className={s.actions}>
          <ModalCancelButton
            className="btn btn--ghost btn--compact"
            type="button"
            disabled={busy}
            onClick={onClose}
          >
            Отмена
          </ModalCancelButton>
          <button
            className="btn btn--primary btn--compact"
            data-testid="employee-picker-submit"
            disabled={!selected || Boolean(selected.occupied) || busy}
          >
            {onSelect ? (busy ? 'Выбираем…' : 'Выбрать') : busy ? 'Добавляем…' : 'Добавить строку'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
