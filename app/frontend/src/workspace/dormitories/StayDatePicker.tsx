import { useEffect, useState } from 'react';
import { api, ApiError } from '../../api/client';
import type { StayDateSource, TableColumn, TableKey } from '../../api/client';
import styles from './ReportTable.module.css';

export function StayDatePicker({
  dormitoryId,
  label,
  tables,
  source,
  onChange,
}: {
  dormitoryId: string;
  label: 'начала' | 'окончания';
  tables: { key: TableKey; name: string }[];
  source: StayDateSource | null;
  onChange: (source: StayDateSource | null) => void;
}): JSX.Element {
  const [table, setTable] = useState<TableKey | ''>(source?.table_key ?? '');
  const [columns, setColumns] = useState<TableColumn[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    setColumns([]);
    setError('');
    if (!table) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    void api
      .tableColumns(dormitoryId, table, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setColumns(result.filter((column) => column.kind === 'date' && !column.archived));
        setLoading(false);
      })
      .catch((caught: unknown) => {
        if (controller.signal.aborted) return;
        setError(caught instanceof ApiError ? caught.message : 'Не удалось загрузить столбцы.');
        setLoading(false);
      });
    return () => controller.abort();
  }, [dormitoryId, table, attempt]);

  return (
    <>
      <label className={styles.field}>
        Таблица даты {label}
        <select
          value={table}
          onChange={(event) => {
            setTable(event.target.value as TableKey | '');
            onChange(null);
          }}
        >
          <option value="">Выберите таблицу</option>
          {tables.map((item) => (
            <option key={item.key} value={item.key}>
              {item.name}
            </option>
          ))}
        </select>
      </label>
      {table && (
        <label className={styles.field}>
          Столбец даты {label}
          <select
            value={source?.column_id ?? ''}
            disabled={loading || columns.length === 0}
            onChange={(event) =>
              onChange(
                event.target.value
                  ? { table_key: table, column_id: Number(event.target.value) }
                  : null,
              )
            }
          >
            <option value="">
              {loading
                ? 'Загружаем столбцы…'
                : columns.length
                  ? 'Выберите столбец'
                  : 'Нет столбцов с датой'}
            </option>
            {columns.map((column) => (
              <option key={column.id} value={column.id}>
                {column.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {error && (
        <p role="alert" className={styles.formError}>
          {error}{' '}
          <button className="link-button" type="button" onClick={() => setAttempt((n) => n + 1)}>
            Повторить
          </button>
        </p>
      )}
    </>
  );
}
