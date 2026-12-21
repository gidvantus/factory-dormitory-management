import { useEffect, useState } from 'react';
import { api, ApiError } from '../../api/client';
import type { ArrivalInflowMap } from '../../api/client';
import styles from './TransferResidentDialog.module.css';
import s from './DormitoryArrivals.module.css';

const kinds: Record<string, string> = {
  text: 'текст',
  select: 'список',
  checkbox: 'флажок',
  date: 'дата',
  number: 'число',
};

export function ArrivalInflowSettings({
  dormitoryId,
  tabId,
  onBusy,
  onSaved,
}: {
  dormitoryId: string;
  tabId: number;
  onBusy?: (busy: boolean) => void;
  onSaved?: () => void;
}): JSX.Element {
  const [schema, setSchema] = useState<ArrivalInflowMap | null>(null);
  const [selected, setSelected] = useState<Record<string, number | null>>({});
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setSchema(null);
    setError('');
    void api
      .arrivalInflowMap(dormitoryId, tabId, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setSchema(result);
        setSelected(Object.fromEntries(result.fields.map((field) => [field.id, field.target_id])));
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted)
          setError(
            caught instanceof ApiError ? caught.message : 'Не удалось получить соответствия.',
          );
      });
    return () => controller.abort();
  }, [dormitoryId, tabId, refresh]);

  async function save(): Promise<void> {
    if (!schema || saving) return;
    setSaving(true);
    onBusy?.(true);
    setError('');
    setNotice('');
    try {
      await api.saveArrivalInflowMap(dormitoryId, tabId, schema.revision, selected);
      if (onSaved) onSaved();
      else {
        setNotice('Соответствия сохранены для следующих приездов.');
        setRefresh((n) => n + 1);
      }
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось сохранить соответствия.');
    } finally {
      setSaving(false);
      onBusy?.(false);
    }
  }

  return (
    <fieldset className={styles.columnMappings} disabled={saving}>
      <legend>План заездов → Приток</legend>
      <small>
        Выберите, куда записывать данные после нажатия «Приехал». Настройка действует для всего
        общежития.
      </small>
      {!schema && !error && <p role="status">Загружаем столбцы…</p>}
      {schema && (
        <>
          <div className={s.mapping}>
            {schema.fields.map((field) => (
              <label key={field.id} className={styles.field}>
                <span>
                  {field.label}
                  {field.system && <small className={s.system}>Из карточки → {field.system}</small>}
                </span>
                <select
                  aria-label={`Столбец Притока для «${field.label}»`}
                  value={selected[field.id] ?? ''}
                  onChange={(event) => {
                    const value = event.target.value;
                    setSelected((current) => ({
                      ...current,
                      [field.id]: value ? Number(value) : null,
                    }));
                    setNotice('');
                  }}
                >
                  <option value="">
                    {field.system ? 'Только системный столбец' : 'Не переносить'}
                  </option>
                  {field.targets.map((target) => (
                    <option
                      key={target.id}
                      value={target.id}
                      disabled={Object.entries(selected).some(
                        ([key, value]) => key !== field.id && value === target.id,
                      )}
                    >
                      {field.system ? 'Также в ' : ''}
                      {target.name} · {kinds[target.kind] ?? target.kind}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          <button
            type="button"
            className="btn btn--primary btn--compact"
            onClick={() => void save()}
          >
            {saving
              ? 'Сохраняем…'
              : onSaved
                ? 'Сохранить и добавить в Приток'
                : 'Сохранить соответствия'}
          </button>
        </>
      )}
      {notice && <p role="status">{notice}</p>}
      {error && (
        <>
          <p role="alert" className={styles.error}>
            {error}
          </p>
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            onClick={() => setRefresh((n) => n + 1)}
          >
            Обновить столбцы
          </button>
        </>
      )}
    </fieldset>
  );
}
