import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { api, ApiError } from '../../api/client';
import type { InflowRow, SettlementCancellationPreview } from '../../api/client';
import { Modal, ModalCancelButton } from '../../components/Modal';
import styles from './TransferResidentDialog.module.css';

const tableNames = {
  residents: 'Проживающие',
  outflow: 'Отток',
  advance: 'На аванс',
  settlement: 'На расчёт',
};

export function CancelSettlementDialog({
  dormitoryId,
  row,
  onClose,
  onCancelled,
}: {
  dormitoryId: string;
  row: InflowRow;
  onClose: () => void;
  onCancelled: (row: InflowRow) => void;
}): JSX.Element {
  const [preview, setPreview] = useState<SettlementCancellationPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const submitting = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setPreview(null);
    void api
      .previewSettlementCancellation(dormitoryId, row.id, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setPreview(result);
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted)
          setError(caught instanceof ApiError ? caught.message : 'Не удалось проверить заселение.');
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [dormitoryId, row.id, attempt]);

  async function confirm(): Promise<void> {
    if (!preview || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError('');
    try {
      onCancelled(await api.cancelInflowSettlement(dormitoryId, row.id, preview.preview_token));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось отменить заселение.');
      if (caught instanceof ApiError && caught.status === 409) {
        setPreview(null);
        setAttempt((value) => value + 1);
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  const deletesResident = preview?.deletes.some(({ table }) => table === 'residents');

  return createPortal(
    <Modal
      title="Отменить заселение?"
      testId="inflow-cancel-settlement-modal"
      onClose={onClose}
      closeDisabled={busy}
    >
      {row.full_name && <p>{row.full_name}</p>}
      {loading && <p role="status">Проверяем связанные записи…</p>}
      {preview && (
        <>
          {!deletesResident && (
            <p>
              Период ошибочного проживания будет исключён из истории. Данные в «Размещении
              персонала» и связанные показатели «Общего отчёта» пересчитаются.
            </p>
          )}
          {preview.deletes.length > 0 && (
            <>
              <p>
                Связанные строки будут удалены.
                {deletesResident && ' Размещение пересчитается за дни этого проживания.'}
              </p>
              <ul>
                {preview.deletes.map(({ dormitory_name, table, count }, index) => (
                  <li key={index}>
                    {tableNames[table]} ({dormitory_name}) — {count}
                  </li>
                ))}
              </ul>
            </>
          )}
          <p>Строка вернётся в «Приток». Там её можно будет удалить или заселить заново.</p>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      <div className={styles.actions}>
        <ModalCancelButton type="button" onClick={onClose} disabled={busy}>
          Закрыть
        </ModalCancelButton>
        <button
          type="button"
          className="btn btn--danger btn--compact"
          disabled={loading || busy || !preview}
          onClick={() => void confirm()}
        >
          {busy ? 'Отменяем заселение…' : 'Отменить заселение'}
        </button>
      </div>
    </Modal>,
    document.body,
  );
}
