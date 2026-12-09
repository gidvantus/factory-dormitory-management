import { useState } from 'react';
import { ApiError } from '../../api/client';
import type { ExchangeOptions } from '../../api/client';
import { useExchangePermissions } from '../../auth/exchangePermissions';
import { downloadTableFile } from '../../api/tableExchange';
import type { DateRange } from '../dashboard/dates';
import styles from './TableExchange.module.css';

const errorText = (error: unknown): string =>
  error instanceof ApiError ? error.message : 'Не удалось выполнить действие. Попробуйте ещё раз.';

/**
 * Обмен с Excel. Импорт таблиц общежитий отключён (#350): сотрудники
 * создаются в «Персонале», поэтому остаётся только экспорт. Пропсы импорта
 * сохранены в сигнатуре, чтобы не менять всех вызывающих.
 */
export function TableExchange({
  dormitoryId,
  tableKey,
  name,
  options,
  range,
  readOnly,
  history = false,
  beforeAction,
}: {
  dormitoryId: string;
  tableKey: string;
  name: string;
  options: ExchangeOptions;
  range?: DateRange;
  readOnly: boolean;
  history?: boolean;
  calendar?: boolean;
  restoreImportFocus?: boolean;
  beforeAction: () => Promise<void>;
  onImported: (message: string) => void;
}): JSX.Element | null {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const permissions = useExchangePermissions();
  const canExport =
    permissions.export_enabled && !readOnly && !history && (options.export_enabled ?? true);

  async function download(): Promise<void> {
    if (busy || !canExport) return;
    setBusy(true);
    setError('');
    try {
      await beforeAction();
      await downloadTableFile(dormitoryId, tableKey, 'export', range, name);
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  if (!canExport) return null;
  return (
    <div className={styles.container}>
      <div className={styles.actions} aria-label={`Экспорт: ${name}`}>
        <button
          type="button"
          className="btn btn--ghost btn--compact"
          disabled={busy}
          onClick={() => void download()}
        >
          Экспорт в Excel
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
