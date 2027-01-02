import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { api, type CrmDirectoryEmployee } from '../../api/client';
import { normal } from './model';
import s from './Cards.module.css';

export type ResponsibleValue = { userId: number | null; name: string | null };

const LOAD_ERROR = 'Не удалось загрузить сотрудников. Попробуйте ещё раз.';

export function ResponsiblePicker({
  roleId,
  value,
  onChange,
  disabled = false,
  edit = false,
}: {
  roleId: number | null;
  value: ResponsibleValue;
  onChange: (next: ResponsibleValue) => void;
  disabled?: boolean;
  edit?: boolean;
}) {
  const prefix = edit ? 'crm-edit-' : 'crm-';
  const inputId = useId();
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [employees, setEmployees] = useState<CrmDirectoryEmployee[]>();
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);

  useEffect(() => {
    setEmployees(undefined);
    setLoadError('');
    setOpen(false);
    setQuery('');
    if (roleId === null) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    void api.crmDirectoryEmployees(roleId, signal).then(
      (rows) => {
        if (signal.aborted) return;
        setEmployees(rows);
        setLoading(false);
      },
      () => {
        if (signal.aborted) return;
        setLoading(false);
        setLoadError(LOAD_ERROR);
      },
    );
    return () => controller.abort();
  }, [roleId, attempt]);

  const filtered = useMemo(() => {
    const needle = normal(query);
    const rows = employees ?? [];
    if (!needle) return rows;
    return rows.filter(
      (employee) =>
        normal(employee.full_name).includes(needle) ||
        employee.email.toLocaleLowerCase('ru').includes(needle),
    );
  }, [employees, query]);

  const inactive = disabled || roleId === null;
  const hasValue = value.userId !== null || !!value.name;

  function select(employee: CrmDirectoryEmployee) {
    onChange({ userId: employee.id, name: employee.full_name });
    setOpen(false);
    setQuery('');
    inputRef.current?.focus();
  }

  function clear() {
    onChange({ userId: null, name: null });
    setOpen(false);
    setQuery('');
    inputRef.current?.focus();
  }

  return (
    <div className={s.inputField} data-wide="true">
      <label htmlFor={inputId}>Ответственный</label>
      <div className={s.responsibleControl}>
        <div className={s.responsibleInputRow}>
          <input
            ref={inputRef}
            id={inputId}
            type="text"
            role="combobox"
            autoComplete="off"
            aria-expanded={open}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-label="Ответственный"
            placeholder="Поиск по ФИО или email"
            data-testid={`${prefix}responsible-search`}
            disabled={inactive}
            value={open ? query : (value.name ?? '')}
            onFocus={() => {
              if (inactive) return;
              setOpen(true);
              setQuery('');
              setActive(0);
            }}
            onClick={() => {
              if (inactive || open) return;
              setOpen(true);
              setQuery('');
              setActive(0);
            }}
            onChange={(event) => {
              setOpen(true);
              setQuery(event.target.value);
              setActive(0);
            }}
            onBlur={() => {
              setOpen(false);
              setQuery('');
            }}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                if (!open) return;
                event.preventDefault();
                event.stopPropagation();
                setOpen(false);
                setQuery('');
                inputRef.current?.focus();
                return;
              }
              if (event.key === 'ArrowDown') {
                if (!open) return;
                event.preventDefault();
                setActive((index) => Math.min(index + 1, Math.max(filtered.length - 1, 0)));
                return;
              }
              if (event.key === 'ArrowUp') {
                if (!open) return;
                event.preventDefault();
                setActive((index) => Math.max(index - 1, 0));
                return;
              }
              if (event.key === 'Enter' && open && filtered.length > 0) {
                event.preventDefault();
                select(filtered[Math.min(active, filtered.length - 1)]);
              }
            }}
          />
          {hasValue && (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              data-testid={`${prefix}responsible-clear`}
              disabled={inactive}
              onMouseDown={(event) => event.preventDefault()}
              onClick={clear}
            >
              Очистить
            </button>
          )}
        </div>
        {roleId === null ? (
          <p className={s.responsibleHint} data-testid="crm-responsible-hint">
            Выберите роль ответственных в настройках
          </p>
        ) : loading ? (
          <p role="status" className={s.responsibleState} data-testid="crm-responsible-loading">
            Загружаем сотрудников…
          </p>
        ) : loadError ? (
          <div role="alert" className={s.responsibleError}>
            <p data-testid="crm-responsible-error">{loadError}</p>
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              data-testid="crm-responsible-retry"
              onClick={() => setAttempt((value) => value + 1)}
            >
              Повторить
            </button>
          </div>
        ) : open ? (
          filtered.length === 0 ? (
            <p className={s.responsibleState} data-testid="crm-responsible-empty">
              Сотрудники не найдены
            </p>
          ) : (
            <ul className={s.responsibleList} id={listId} role="listbox" aria-label="Сотрудники">
              {filtered.map((employee, index) => (
                <li
                  key={employee.id}
                  role="option"
                  aria-selected={value.userId === employee.id}
                  data-testid={`crm-responsible-option-${employee.id}`}
                  className={s.responsibleOption}
                  data-active={index === active || undefined}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => select(employee)}
                >
                  <strong>{employee.full_name}</strong>
                  <small>{employee.email}</small>
                </li>
              ))}
            </ul>
          )
        ) : null}
      </div>
    </div>
  );
}
