import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api, ApiError, type CrmCard, type CrmSettings, type CrmStatus } from '../api/client';
import { canEdit, useExchangePermissions } from '../auth/exchangePermissions';
import { CardForm } from './cards/CardForm';
import type { CardDraft, Entry } from './cards/model';
import { WindowFrame } from './cards/Shared';
import { asContact, cardPatch, errorMessage } from './cardApi';
import s from './cards/Cards.module.css';

const drawerId = 'crm-card-drawer';

export function OpenCard({
  id,
  settings,
  statuses,
  responsibleRoleId,
  onChanged,
}: {
  id: string;
  settings: CrmSettings;
  statuses: CrmStatus[];
  responsibleRoleId: number | null;
  onChanged: (next: CrmCard) => void;
}) {
  const navigate = useNavigate();
  const permissions = useExchangePermissions();
  const close = () => navigate('/cabinet/crm', { replace: true });
  const [attempt, setAttempt] = useState(0);
  const [card, setCard] = useState<CrmCard | null>(null);
  const [failure, setFailure] = useState<{ status?: number; message: string }>();
  const [entries, setEntries] = useState<Entry[]>([]);
  const [historyAttempt, setHistoryAttempt] = useState(0);
  const [historyError, setHistoryError] = useState('');
  const [historyLoading, setHistoryLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState('');
  const trigger = useRef<HTMLElement | null>(null);

  // Оболочка кабинета также переводит фокус на заголовок при смене маршрута.
  useLayoutEffect(() => {
    trigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    return () => {
      const source = trigger.current;
      requestAnimationFrame(() => {
        if (source?.isConnected && source.closest('[data-testid="crm-page"]'))
          source.focus({ preventScroll: true });
      });
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setFailure(undefined);
    void api.crmCard(id, controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) setCard(result);
      },
      (err: unknown) => {
        if (!controller.signal.aborted)
          setFailure({
            status: err instanceof ApiError ? err.status : undefined,
            message: errorMessage(
              err,
              'Не удалось загрузить карточку. Проверьте соединение и попробуйте ещё раз.',
            ),
          });
      },
    );
    return () => controller.abort();
  }, [id, attempt]);

  const cardId = card?.id;
  useEffect(() => {
    if (!cardId) return;
    const controller = new AbortController();
    setHistoryLoading(true);
    setHistoryError('');
    void api.crmHistory(cardId, controller.signal).then(
      (history) => {
        if (!controller.signal.aborted) {
          setEntries(history);
          setHistoryLoading(false);
        }
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setHistoryLoading(false);
        setHistoryError(errorMessage(err, 'Не удалось загрузить историю.'));
      },
    );
    return () => controller.abort();
  }, [cardId, card?.revision, historyAttempt]);

  if (!card)
    return (
      <WindowFrame title="Карточка CRM" onClose={close} variant="form" testId={drawerId}>
        <div
          data-testid="crm-card-drawer-status"
          role={failure ? 'alert' : 'status'}
          className={s.formScroll}
        >
          {!failure ? (
            'Загружаем карточку…'
          ) : (
            <>
              <p data-testid="crm-card-drawer-error">{failure.message}</p>
              {failure.status === 404 ? (
                <Link to="/cabinet/crm" replace data-testid="crm-back">
                  К списку контактов
                </Link>
              ) : (
                failure.status !== 403 && (
                  <button
                    className="btn btn--ghost btn--compact"
                    data-testid="crm-card-drawer-retry"
                    onClick={() => setAttempt((n) => n + 1)}
                  >
                    Повторить
                  </button>
                )
              )}
            </>
          )}
        </div>
      </WindowFrame>
    );

  async function update(current: CrmCard, draft?: CardDraft): Promise<CardDraft | undefined> {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const data = draft
        ? cardPatch(
            current,
            draft.values,
            draft.statusId,
            draft.responsibleUserId,
            draft.responsibleName,
          )
        : { is_archived: !current.is_archived, revision: current.revision };
      const next = await api.updateCrmCard(current.id, data);
      setCard(next);
      setConfirming(false);
      onChanged(next);
      return {
        values: asContact(next).values,
        statusId: next.status_id ?? null,
        responsibleUserId: next.responsible_user_id ?? null,
        responsibleName: next.responsible_name ?? null,
      };
    } catch (err) {
      setError(
        errorMessage(
          err,
          'Не удалось сохранить карточку. Проверьте соединение и попробуйте ещё раз.',
        ),
      );
    } finally {
      setBusy(false);
    }
  }
  async function send(text: string) {
    if (!cardId || busy) return false;
    setBusy(true);
    setError('');
    try {
      const entry = await api.sendCrmMessage(cardId, text);
      setEntries((current) => [entry, ...current]);
      // Получаем также записи коллег, сделанные после открытия карточки.
      setHistoryAttempt((n) => n + 1);
      return true;
    } catch (err) {
      setError(errorMessage(err, 'Не удалось отправить сообщение. Попробуйте ещё раз.'));
      return false;
    } finally {
      setBusy(false);
    }
  }

  const canEditCard = canEdit(
    permissions,
    card.kind === 'legal_entity' ? 'crm_legal_entity' : 'crm_individual',
  );

  return (
    <CardForm
      testId={drawerId}
      fields={settings.fields}
      statuses={statuses}
      responsibleRoleId={responsibleRoleId}
      protectChanges
      author={settings.author}
      person={asContact(card, entries)}
      legacyInn={card.inn}
      archived={card.is_archived}
      readOnly={!canEditCard}
      onClose={close}
      onSave={(draft) => update(card, draft)}
      onSend={canEditCard ? send : undefined}
      busy={busy}
      error={error}
      historyNotice={
        historyError ? (
          <div role="alert">
            {historyError}
            <button
              className="btn btn--ghost btn--compact"
              type="button"
              onClick={() => setHistoryAttempt((n) => n + 1)}
            >
              Повторить
            </button>
          </div>
        ) : historyLoading && !entries.length ? (
          <p role="status">Загружаем историю…</p>
        ) : undefined
      }
      archiveAction={
        !canEditCard ? undefined : card.is_archived ? (
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            disabled={busy}
            data-testid="crm-restore"
            onClick={() => void update(card)}
          >
            Восстановить
          </button>
        ) : confirming ? (
          <div role="group" data-testid="crm-archive-modal" className={s.archiveActions}>
            <strong>Перенести «{card.name}» в архив?</strong>
            <span>Карточку можно будет восстановить.</span>
            <button
              type="button"
              disabled={busy}
              className="btn btn--danger btn--compact"
              data-testid="crm-archive-confirm"
              onClick={() => void update(card)}
            >
              Перенести в архив
            </button>
            <button
              type="button"
              disabled={busy}
              className="btn btn--ghost btn--compact"
              data-testid="crm-archive-cancel"
              onClick={() => {
                setConfirming(false);
                setError('');
              }}
            >
              Отмена
            </button>
          </div>
        ) : (
          <button
            type="button"
            disabled={busy}
            className="btn btn--ghost btn--compact"
            data-testid="crm-archive"
            onClick={() => setConfirming(true)}
          >
            В архив
          </button>
        )
      }
    />
  );
}
