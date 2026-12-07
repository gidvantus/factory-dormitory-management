import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { employeeColumnOptions } from './employeeListFilters';
import type { EmployeeListField } from './employeeListFilters';
import { message } from './helpers';
import s from './Personnel.module.css';

export function PersonnelListColumnsSettings({
  fields,
  initial,
  onSave,
  disabled = false,
  onStateChange,
}: {
  fields: EmployeeListField[];
  initial: readonly string[];
  onSave: (ids: string[]) => Promise<void>;
  disabled?: boolean;
  onStateChange?: (state: { dirty: boolean; busy: boolean }) => void;
}): JSX.Element {
  const [saved, setSaved] = useState(initial);
  const [selected, setSelected] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const dirty = saved.length !== selected.length || saved.some((id, i) => id !== selected[i]);

  useEffect(() => {
    onStateChange?.({ dirty, busy });
  }, [dirty, busy, onStateChange]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || disabled) return;
    setBusy(true);
    setError('');
    setConfirmed(false);
    try {
      await onSave([...selected]);
      setSaved(selected);
      setConfirmed(true);
    } catch (caught) {
      setError(message(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className={s.form} onSubmit={(event) => void save(event)}>
      <p>Выберите, какие столбцы показывать рядом с сотрудником.</p>
      <div className={s.formGrid} role="group" aria-label="Видимые столбцы">
        {employeeColumnOptions(fields).map((field) => (
          <label key={field.id} className={s.radio}>
            <input
              type="checkbox"
              checked={selected.includes(field.id)}
              disabled={busy || disabled}
              onChange={(event) => {
                const checked = event.target.checked;
                setSelected((current) =>
                  checked ? [...current, field.id] : current.filter((id) => id !== field.id),
                );
                setConfirmed(false);
              }}
            />
            <span>{field.label}</span>
          </label>
        ))}
      </div>
      {error && (
        <p role="alert" className={s.error}>
          {error}
        </p>
      )}
      {confirmed && <p role="status">Столбцы сохранены.</p>}
      <div className={s.actions}>
        <button className={s.primary} disabled={busy || disabled}>
          {busy ? 'Сохраняем…' : 'Сохранить столбцы'}
        </button>
      </div>
    </form>
  );
}
