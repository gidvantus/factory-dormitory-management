import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { api, ApiError } from '../../api/client';
import type { InflowAction, InflowActionPreview, InflowRow } from '../../api/client';
import { Modal, ModalCancelButton } from '../../components/Modal';
import { formatDate, todayDate } from '../dashboard/dates';
import { OutflowTransferFields } from './OutflowTransferFields';
import { TransferColumnFields } from './TransferColumnFields';
import transferStyles from './TransferResidentDialog.module.css';
import styles from './TransferResidentDialog.module.css';

export function InflowActionDialog({
  dormitoryId,
  row,
  action,
  onClose,
  onProcessed,
}: {
  dormitoryId: string;
  row: InflowRow;
  action: InflowAction;
  onClose: () => void;
  onProcessed: (row: InflowRow) => void;
}): JSX.Element {
  const [preview, setPreview] = useState<InflowActionPreview | null>(null);
  const [checking, setChecking] = useState(true);
  const [saving, setSaving] = useState(false);
  const [mappingBusy, setMappingBusy] = useState(false);
  const [skipMappings, setSkipMappings] = useState(false);
  const choices = preview?.column_choices ?? [];
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  const [reason, setReason] = useState('');
  const [departureOverride, setDepartureOverride] = useState<string>();
  const [settlementOverride, setSettlementOverride] = useState<string>();
  const [correction, setCorrection] = useState<string | null>(null);
  const [hostelOverride, setHostelOverride] = useState<number | null>();
  const today = todayDate();
  const departure = departureOverride ?? preview?.departure_date ?? today;
  const transferDeparture = action === 'settle' ? preview?.transfer_departure_date : null;
  const settlementInFuture = !!transferDeparture && transferDeparture > today;
  const settlement =
    settlementOverride ?? preview?.settlement_date ?? (settlementInFuture ? '' : today);
  const validSettlement =
    !transferDeparture || (settlement >= transferDeparture && settlement <= today);
  const settlementMonth = settlement.slice(0, 7);
  const hostelOptions = transferDeparture ? preview?.transfer_hostels : undefined;
  const hostels = (hostelOptions ?? []).filter(
    (hostel) =>
      hostel.active_from_month.slice(0, 7) <= settlementMonth &&
      (!hostel.active_until_month || hostel.active_until_month.slice(0, 7) > settlementMonth),
  );
  const preferredHostel =
    hostelOverride === undefined ? preview?.transfer_hostel_id : hostelOverride;
  const hostelId =
    hostels.find((hostel) => hostel.id === preferredHostel)?.id ??
    (hostelOverride === undefined && hostels.length === 1 ? hostels[0].id : null);
  const inFlight = useRef(false);
  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    setChecking(true);
    setPreview(null);
    setSkipMappings(false);
    void api
      .previewInflowAction(dormitoryId, row.id, action, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setPreview(result);
        setReason((current) =>
          result.fields?.reason_column?.kind === 'select' &&
          !result.fields.reasons.some((option) => option.value === current)
            ? ''
            : current,
        );
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted)
          setError(
            caught instanceof ApiError ? caught.message : 'Не удалось подготовить действие.',
          );
      })
      .finally(() => {
        if (!controller.signal.aborted) setChecking(false);
      });
    return () => controller.abort();
  }, [dormitoryId, row.id, action, attempt]);
  const canCorrect = !!correction && correction <= today && correction !== transferDeparture;
  async function saveCorrection(): Promise<void> {
    if (!preview?.can_correct_transfer_departure || !canCorrect || !correction || inFlight.current)
      return;
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      await api.correctTransferDeparture(dormitoryId, row.id, preview.preview_token, correction);
      setSettlementOverride(undefined);
      setHostelOverride(undefined);
      setCorrection(null);
      setPreview(null);
      setAttempt((value) => value + 1);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Не удалось исправить дату выезда.');
      if (caught instanceof ApiError && caught.status === 409) {
        setCorrection(null);
        setPreview(null);
        setAttempt((value) => value + 1);
      }
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }
  async function submit(): Promise<void> {
    if (
      !preview ||
      checking ||
      inFlight.current ||
      mappingBusy ||
      !validSettlement ||
      (choices.length && !skipMappings)
    )
      return;
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      const result = await api.processInflow(dormitoryId, row.id, action, preview.preview_token, {
        ...(preview.fields?.reason_column ? { reason: reason.trim() } : {}),
        ...(preview.fields?.departure_column ? { departure_date: departure } : {}),
        ...(transferDeparture ? { settlement_date: settlement } : {}),
        ...(hostelOptions ? { hostel_id: hostelId } : {}),
      });
      onProcessed(result.inflow);
    } catch (caught) {
      setError(
        caught instanceof ApiError ? caught.message : 'Не удалось обработать строку притока.',
      );
      if (caught instanceof ApiError && caught.status === 409) setAttempt((value) => value + 1);
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }
  if (correction !== null && transferDeparture) {
    return createPortal(
      <Modal
        title="Исправить дату выезда"
        testId="transfer-departure-modal"
        onClose={onClose}
        closeDisabled={saving}
      >
        <form
          className={styles.form}
          aria-busy={saving}
          onSubmit={(event) => {
            event.preventDefault();
            void saveCorrection();
          }}
        >
          <p>
            {row.full_name || `Строка № ${row.id}`} · Выезд {formatDate(transferDeparture)}
          </p>
          <label className={styles.field}>
            Фактическая дата выезда
            <input
              type="date"
              required
              max={today}
              value={correction}
              disabled={saving}
              onChange={(event) => setCorrection(event.target.value)}
            />
          </label>
          {correction > today && (
            <p className={styles.error} role="alert">
              Дата выезда не может быть позже сегодняшнего дня.
            </p>
          )}
          <p>
            Дата изменится в «Оттоке» прежнего общежития и в «Притоке» нового. День выезда войдёт в
            проживание в прежнем общежитии. Заселение нужно подтвердить отдельно.
          </p>
          {error && (
            <p role="alert" className={styles.error}>
              {error}
            </p>
          )}
          <div className={styles.actions}>
            <button
              type="button"
              disabled={saving}
              onClick={() => {
                setCorrection(null);
                setError('');
              }}
            >
              Назад
            </button>
            <button type="submit" disabled={saving || !canCorrect}>
              {saving ? 'Сохраняем…' : 'Сохранить дату'}
            </button>
          </div>
        </form>
      </Modal>,
      document.body,
    );
  }
  return createPortal(
    <Modal
      title={action === 'settle' ? 'Заселить из притока' : 'В отток из притока'}
      testId="inflow-action-modal"
      onClose={onClose}
      closeDisabled={saving || mappingBusy}
    >
      <form
        className={styles.form}
        aria-busy={saving}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <p>
          {action === 'settle' ? 'Заселить' : 'Отправить'}{' '}
          {row.full_name?.trim() ? `сотрудника «${row.full_name.trim()}»` : 'этого сотрудника'}
          {action === 'outflow' ? ' в «Отток»' : ''}?
        </p>
        {checking && <p role="status">Подготавливаем действие…</p>}
        {!checking && preview && !!choices.length && (
          <>
            <TransferColumnFields
              dormitoryId={dormitoryId}
              route={{ source: 'inflow', target: preview.destination }}
              choices={choices}
              disabled={saving}
              onBusy={setMappingBusy}
              onSaved={() => {
                setPreview(null);
                setAttempt((value) => value + 1);
              }}
            />
            <label className={transferStyles.confirmation}>
              <input
                type="checkbox"
                checked={skipMappings}
                disabled={saving || mappingBusy}
                onChange={(event) => setSkipMappings(event.target.checked)}
              />
              Перенести без полей, для которых не выбраны столбцы
            </label>
          </>
        )}
        {transferDeparture && !checking && (
          <label className={styles.field}>
            Дата заселения
            <input
              aria-label="Дата заселения"
              type="date"
              min={transferDeparture}
              max={today}
              value={settlement}
              required
              disabled={saving || mappingBusy || settlementInFuture}
              onChange={(event) => setSettlementOverride(event.target.value)}
            />
            {!settlementInFuture && (
              <small>
                Можно выбрать дату с {formatDate(transferDeparture)} по сегодня включительно.
              </small>
            )}
          </label>
        )}
        {transferDeparture && settlementInFuture && !checking && (
          <p role="alert" className={styles.warning}>
            Заселение станет доступно с даты выезда из прежнего общежития —{' '}
            {formatDate(transferDeparture)}.
          </p>
        )}
        {transferDeparture && !checking && preview?.can_correct_transfer_departure && (
          <button
            type="button"
            className={styles.correctDate}
            disabled={saving || mappingBusy}
            onClick={() => {
              setCorrection('');
              setError('');
            }}
          >
            Исправить дату выезда
          </button>
        )}
        {settlementInFuture && preview?.can_correct_transfer_departure === false && (
          <p>
            Если дата ошибочна, обратитесь к сотруднику с доступом к обоим действующим общежитиям.
          </p>
        )}
        {!checking && validSettlement && hostels.length > 0 && (
          <label className={styles.field}>
            Место проживания
            <select
              value={hostelId ?? ''}
              disabled={saving || mappingBusy}
              onChange={(event) =>
                setHostelOverride(event.target.value ? Number(event.target.value) : null)
              }
            >
              <option value="">Без места</option>
              {hostels.map((hostel) => (
                <option key={hostel.id} value={hostel.id}>
                  {hostel.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {action === 'settle' && !checking && !transferDeparture && preview?.settlement_date && (
          <p>
            Дата заселения в «Притоке» <strong>{formatDate(preview.settlement_date)}</strong>
          </p>
        )}
        {preview && !checking && action === 'outflow' && preview.fields && (
          <OutflowTransferFields
            fields={preview.fields}
            reason={reason}
            departure={departure}
            onReason={setReason}
            onDeparture={setDepartureOverride}
            disabled={saving}
          />
        )}
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        {!preview && !checking && (
          <button
            type="button"
            disabled={saving}
            onClick={() => {
              setError('');
              setAttempt((value) => value + 1);
            }}
          >
            Повторить проверку
          </button>
        )}
        <div className={styles.actions}>
          <ModalCancelButton onClick={onClose} type="button" disabled={saving || mappingBusy}>
            Отмена
          </ModalCancelButton>
          <button
            type="submit"
            disabled={
              saving ||
              mappingBusy ||
              (choices.length > 0 && !skipMappings) ||
              checking ||
              !preview ||
              !validSettlement ||
              (!!preview.fields?.reason_column && !reason.trim()) ||
              (!!preview.fields?.departure_column && !departure)
            }
          >
            {saving ? 'Сохраняем…' : 'Подтвердить'}
          </button>
        </div>
      </form>
    </Modal>,
    document.body,
  );
}
