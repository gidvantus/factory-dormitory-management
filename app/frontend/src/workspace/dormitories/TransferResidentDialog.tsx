import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { createPortal } from 'react-dom';

import { api, ApiError } from '../../api/client';
import type { Dormitory, Resident, ResidentTransferPreview } from '../../api/client';
import { Modal, ModalCancelButton } from '../../components/Modal';
import { todayDate } from '../dashboard/dates';
import { OutflowTransferFields } from './OutflowTransferFields';
import { TransferColumnFields } from './TransferColumnFields';
import styles from './TransferResidentDialog.module.css';

function TransferWarnings({ warnings }: Pick<ResidentTransferPreview, 'warnings'>): JSX.Element {
  return (
    <div role="alert" className={styles.warning}>
      <p>
        <strong>Поля, которые не перенесутся</strong>
      </p>
      <ul>
        {warnings.map((item, index) => (
          <li key={`${item.column}:${index}`}>
            <strong>{item.column}</strong> — {item.reason}.
          </li>
        ))}
      </ul>
    </div>
  );
}

export function TransferResidentDialog({
  dormitoryId,
  resident,
  month,
  trigger,
  onClose,
  onTransferred,
}: {
  dormitoryId: string;
  resident: Resident;
  month: string;
  trigger: HTMLButtonElement;
  onClose: () => void;
  onTransferred: (residentId: number, destination: Dormitory) => void;
}): JSX.Element {
  const [dormitories, setDormitories] = useState<Dormitory[]>([]);
  const [listStatus, setListStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [listAttempt, setListAttempt] = useState(0);
  const [target, setTarget] = useState('');
  const [preview, setPreview] = useState<ResidentTransferPreview | null>(null);
  const [reason, setReason] = useState('');
  const [departureOverride, setDepartureOverride] = useState<string>();
  const [checking, setChecking] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [mappingBusy, setMappingBusy] = useState(false);
  const inFlight = useRef(false);
  const outflow = preview?.outflow;
  const today = todayDate();
  const departure = departureOverride ?? outflow?.departure_date ?? today;
  const hasWarnings = !!(preview?.warnings.length || outflow?.warnings.length);
  const canTransfer =
    preview?.target_dormitory_id === Number(target) &&
    !!outflow?.fields.reason_column &&
    !!outflow.fields.departure_column &&
    !!reason.trim() &&
    !!departure &&
    departure <= today &&
    !checking &&
    !mappingBusy &&
    !saving &&
    (!hasWarnings || confirmed);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previousOverflow;
      if (trigger.isConnected) trigger.focus({ preventScroll: true });
    };
  }, [trigger]);

  useEffect(() => {
    const controller = new AbortController();
    setListStatus('loading');
    void api
      .dormitories(controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) {
          setDormitories(
            items.filter((item) => String(item.id) !== dormitoryId && !item.is_archived),
          );
          setListStatus('ready');
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setListStatus('error');
      });
    return () => controller.abort();
  }, [dormitoryId, listAttempt]);

  useEffect(() => {
    if (!target) return;
    const controller = new AbortController();
    setPreview(null);
    setConfirmed(false);
    setChecking(true);
    void api
      .previewResidentTransfer(dormitoryId, resident.id, Number(target), month, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setPreview(result);
        const { fields } = result.outflow;
        if (fields.reason_column?.kind === 'select') {
          setReason((current) =>
            fields.reasons.some((option) => option.value === current) ? current : '',
          );
        }
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) {
          setError(caught instanceof ApiError ? caught.message : 'Не удалось сравнить столбцы.');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setChecking(false);
      });
    return () => controller.abort();
  }, [dormitoryId, resident.id, target, month, attempt]);

  function refreshPreview(): void {
    setPreview(null);
    setConfirmed(false);
    setAttempt((value) => value + 1);
  }

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const destination = dormitories.find((item) => String(item.id) === target);
    if (inFlight.current || !destination || !preview || !canTransfer) return;
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      await api.transferResident(
        dormitoryId,
        resident.id,
        destination.id,
        month,
        preview.preview_token,
        confirmed,
        { reason: reason.trim(), departure_date: departure },
      );
      onTransferred(resident.id, destination);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось перевести проживающего.');
      if (caught instanceof ApiError && caught.status === 409) {
        refreshPreview();
      }
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  return createPortal(
    <Modal
      title="Перевести проживающего"
      testId="transfer-resident-modal"
      onClose={onClose}
      closeDisabled={saving || mappingBusy}
    >
      <form className={styles.form} onSubmit={(event) => void submit(event)} aria-busy={saving}>
        <p>{resident.full_name || `Строка № ${resident.id}`}</p>
        <p>
          В прежнем общежитии сотрудник попадёт в «Отток». В новом появится запись в «Притоке» со
          статусом «Ожидает». Заселите сотрудника отдельно после заезда.
        </p>
        {listStatus === 'loading' && <p role="status">Загружаем общежития…</p>}
        {listStatus === 'error' && (
          <p role="alert">
            Не удалось загрузить общежития.{' '}
            <button type="button" onClick={() => setListAttempt((value) => value + 1)}>
              Повторить загрузку
            </button>
          </p>
        )}
        {listStatus === 'ready' && dormitories.length === 0 && (
          <p>Нет других активных общежитий для перевода.</p>
        )}
        {listStatus === 'ready' && dormitories.length > 0 && (
          <div className="field">
            <label className="field__label" htmlFor="transfer-dormitory">
              В какое общежитие перевести
            </label>
            <select
              id="transfer-dormitory"
              className="field__input"
              value={target}
              disabled={saving || mappingBusy}
              onChange={(event) => {
                setTarget(event.target.value);
                setPreview(null);
                setConfirmed(false);
                setChecking(false);
                setError('');
              }}
            >
              <option value="">Выберите общежитие</option>
              {dormitories.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} — {item.client_name}
                </option>
              ))}
            </select>
          </div>
        )}
        {checking && <p role="status">Сравниваем столбцы и значения…</p>}
        {preview && outflow && preview.target_dormitory_id === Number(target) && (
          <>
            <section className={styles.summary} aria-labelledby="transfer-outflow-title">
              <h3 id="transfer-outflow-title">Отток в прежнем общежитии</h3>
              <OutflowTransferFields
                fields={outflow.fields}
                reason={reason}
                departure={departure}
                maxDeparture={today}
                onReason={setReason}
                onDeparture={setDepartureOverride}
                disabled={saving || mappingBusy}
              />
              <p>
                Записи выплат к удалению — аванс {outflow.payments_to_delete.advance}, расчёт{' '}
                {outflow.payments_to_delete.settlement}.
              </p>
              {!!outflow.column_choices?.length && (
                <TransferColumnFields
                  dormitoryId={dormitoryId}
                  route={{ source: 'residents', target: 'outflow' }}
                  choices={outflow.column_choices}
                  disabled={saving || mappingBusy}
                  onBusy={setMappingBusy}
                  onSaved={refreshPreview}
                />
              )}
              {outflow.warnings.length > 0 && <TransferWarnings warnings={outflow.warnings} />}
            </section>
            <section className={styles.summary} aria-labelledby="transfer-inflow-title">
              <h3 id="transfer-inflow-title">Приток в новом общежитии</h3>
              {!!preview.column_choices?.length && (
                <TransferColumnFields
                  dormitoryId={dormitoryId}
                  route={{
                    source: 'residents',
                    target: 'residents',
                    targetDormitoryId: preview.target_dormitory_id,
                  }}
                  choices={preview.column_choices}
                  disabled={saving || mappingBusy}
                  onBusy={setMappingBusy}
                  onSaved={refreshPreview}
                />
              )}
              {preview.matched_columns.length > 0 && (
                <p>Поля для переноса в «Проживающие» — {preview.matched_columns.join(', ')}.</p>
              )}
              {preview.warnings.length > 0 && <TransferWarnings warnings={preview.warnings} />}
              {preview.empty_columns.length > 0 && (
                <p>Поля для заполнения при заселении — {preview.empty_columns.join(', ')}.</p>
              )}
            </section>
            {hasWarnings && (
              <label className={styles.confirmation}>
                <input
                  type="checkbox"
                  checked={confirmed}
                  disabled={saving || mappingBusy}
                  onChange={(event) => setConfirmed(event.target.checked)}
                />
                Подтверждаю перевод без перечисленных полей
              </label>
            )}
          </>
        )}
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        {target && !preview && !checking && (
          <button
            type="button"
            disabled={saving}
            onClick={() => {
              setError('');
              setAttempt((value) => value + 1);
            }}
          >
            Повторить сравнение
          </button>
        )}
        <div className={styles.actions}>
          <ModalCancelButton onClick={onClose} type="button" disabled={saving || mappingBusy}>
            Отмена
          </ModalCancelButton>
          <button type="submit" disabled={!canTransfer}>
            {saving ? 'Переводим…' : 'Перевести'}
          </button>
        </div>
      </form>
    </Modal>,
    document.body,
  );
}
