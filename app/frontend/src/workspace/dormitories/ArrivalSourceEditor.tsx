import { useEffect, useState } from 'react';
import { api, ApiError } from '../../api/client';
import type { CustomTabOptions } from '../../api/client';
import { EditorSection } from '../../components/EditorSection';
import styles from './CustomTabOptionsEditor.module.css';

export function SourceChoice({
  value,
  onChange,
}: {
  value: CustomTabOptions;
  onChange: (value: CustomTabOptions) => void;
}): JSX.Element {
  return (
    <EditorSection title="Источник строк">
      <div className={styles.selects}>
        <label>
          Источник данных
          <select
            aria-label="Источник данных"
            value={value.data_source ?? 'manual'}
            onChange={(event) => {
              if (event.target.value === 'manual')
                onChange({
                  ...value,
                  data_source: 'manual',
                  arrival_columns: {},
                  add_row: true,
                  row_actions: true,
                  import_enabled: true,
                });
              else
                onChange({
                  ...value,
                  data_source: 'arrival_plan',
                  table_format: 'list',
                  period_mode: 'month',
                  date_column_id: null,
                  arrival_columns: {},
                  add_row: false,
                  clear_list: false,
                  row_actions: false,
                  show_dates: true,
                  import_enabled: false,
                });
            }}
          >
            <option value="manual">Ручное заполнение</option>
            <option value="arrival_plan">Персонал → План заездов</option>
          </select>
        </label>
      </div>
    </EditorSection>
  );
}

export function ArrivalSourceEditor({
  dormitoryId,
  onOpenTransfer,
}: {
  dormitoryId: string;
  onOpenTransfer?: () => void;
}): JSX.Element {
  const [fields, setFields] = useState<{ id: string; label: string }[] | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    setFields(null);
    void api
      .arrivalSourceFields(dormitoryId, controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) setFields(items);
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted)
          setError(
            caught instanceof ApiError
              ? caught.message
              : 'Не удалось загрузить поля плана заездов.',
          );
      });
    return () => controller.abort();
  }, [dormitoryId, attempt]);

  return (
    <div className={styles.arrival}>
      <strong>Столбцы из плана заездов</strong>
      <p>
        Для каждого сотрудника появится своя строка. Столбцы обновляются вместе с формой заезда.
      </p>
      {error ? (
        <p role="alert">
          {error}{' '}
          <button type="button" className="link-button" onClick={() => setAttempt((n) => n + 1)}>
            Повторить
          </button>
        </p>
      ) : fields ? (
        <ul className={styles.arrivalFields} aria-label="Столбцы из плана заездов">
          {fields.map((field) => (
            <li key={field.id}>{field.label}</li>
          ))}
        </ul>
      ) : (
        <p role="status">Загружаем столбцы…</p>
      )}
      <dl className={styles.arrivalActions}>
        <dt>Приехал</dt>
        <dd>Меняет статус и добавляет сотрудника в «Приток».</dd>
        <dt>Не приехал</dt>
        <dd>Меняет только статус.</dd>
      </dl>
      {onOpenTransfer ? (
        <button type="button" className="link-button" onClick={onOpenTransfer}>
          Настроить перенос в «Приток»
        </button>
      ) : (
        <p className={styles.hint}>
          После сохранения выберите «Перенос столбцов» → «План заездов → Приток».
        </p>
      )}
    </div>
  );
}
