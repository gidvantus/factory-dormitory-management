import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError, api, type CrmConnector, type CrmConnectorUpdateInput } from '../api/client';
import s from './CrmIntegrations.module.css';

const NAME_REQUIRED = 'Укажите название компании';
const CLIENT_ID_REQUIRED = 'Укажите Client ID';
const CLIENT_SECRET_REQUIRED = 'Укажите Client Secret';
const NAME_TOO_LONG = 'Название компании не длиннее 255 символов';
const CLIENT_ID_TOO_LONG = 'Client ID не длиннее 255 символов';
const CLIENT_SECRET_TOO_LONG = 'Client Secret не длиннее 512 символов';
const FETCH_LIMIT_INVALID = 'Количество откликов за один запуск — от 1 до 500';
// Ручной синк исполняет воркер в ближайший тик (по умолчанию 5 с), поэтому после
// 202 список опрашивается, пока не изменится last_sync_at/last_error строки.
// 7 попыток по 2 с покрывают тик с запасом и не держат опрос дольше ~14 с.
const SYNC_POLL_INTERVAL_MS = 2000;
const SYNC_POLL_ATTEMPTS = 7;

function syncChanged(before: CrmConnector, after: CrmConnector): boolean {
  return (
    before.last_sync_at !== after.last_sync_at ||
    (before.last_error ?? null) !== (after.last_error ?? null)
  );
}

function dateLabel(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

function ConnectorForm({
  connector,
  onClose,
  onSaved,
}: {
  connector?: CrmConnector;
  onClose: () => void;
  onSaved: () => void;
}): JSX.Element {
  const editing = !!connector;
  const [name, setName] = useState(connector?.name ?? '');
  const [clientId, setClientId] = useState(connector?.client_id ?? '');
  const [clientSecret, setClientSecret] = useState('');
  const [fetchLimit, setFetchLimit] = useState(String(connector?.fetch_limit ?? 100));
  const [active, setActive] = useState(connector?.is_active ?? true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const cleanName = name.trim();
    const cleanClientId = clientId.trim();
    const cleanSecret = clientSecret.trim();
    const limit = Number(fetchLimit);
    let validation = '';
    if (!cleanName) validation = NAME_REQUIRED;
    else if (cleanName.length > 255) validation = NAME_TOO_LONG;
    else if (!cleanClientId) validation = CLIENT_ID_REQUIRED;
    else if (cleanClientId.length > 255) validation = CLIENT_ID_TOO_LONG;
    else if (!editing && !cleanSecret) validation = CLIENT_SECRET_REQUIRED;
    else if (cleanSecret.length > 512) validation = CLIENT_SECRET_TOO_LONG;
    else if (!fetchLimit.trim() || !Number.isInteger(limit) || limit < 1 || limit > 500)
      validation = FETCH_LIMIT_INVALID;
    if (validation) {
      setError(validation);
      return;
    }
    setError('');
    setBusy(true);
    try {
      if (connector) {
        const payload: CrmConnectorUpdateInput = {
          name: cleanName,
          client_id: cleanClientId,
          fetch_limit: limit,
          is_active: active,
        };
        if (cleanSecret) payload.client_secret = cleanSecret;
        await api.updateCrmConnector(connector.id, payload);
      } else {
        await api.createCrmConnector({
          name: cleanName,
          client_id: cleanClientId,
          client_secret: cleanSecret,
          fetch_limit: limit,
          is_active: active,
        });
      }
      onSaved();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : 'Не удалось сохранить интеграцию. Проверьте соединение и попробуйте ещё раз.',
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className={s.form} data-testid="connector-form" onSubmit={submit} noValidate>
      <h2>{editing ? 'Изменить интеграцию' : 'Добавить интеграцию'}</h2>
      {error && (
        <p className={s.formError} role="alert" data-testid="connector-form-error">
          {error}
        </p>
      )}
      <label className={s.field}>
        <span>Название компании</span>
        <input
          data-testid="connector-name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={255}
          required
        />
      </label>
      <label className={s.field}>
        <span>Client ID</span>
        <input
          data-testid="connector-client-id"
          value={clientId}
          onChange={(event) => setClientId(event.target.value)}
          maxLength={255}
          required
        />
      </label>
      <label className={s.field}>
        <span>Client Secret</span>
        <input
          data-testid="connector-client-secret"
          type="password"
          value={clientSecret}
          onChange={(event) => setClientSecret(event.target.value)}
          maxLength={512}
          required={!editing}
          placeholder={editing ? 'Оставьте пустым, чтобы не менять' : undefined}
        />
        {editing && <small>Оставьте пустым, чтобы не менять</small>}
      </label>
      <label className={s.field}>
        <span>Откликов за один запуск</span>
        <input
          data-testid="connector-fetch-limit"
          type="number"
          min={1}
          max={500}
          value={fetchLimit}
          onChange={(event) => setFetchLimit(event.target.value)}
          required
        />
      </label>
      <label className={s.check}>
        <input
          data-testid="connector-active"
          type="checkbox"
          checked={active}
          onChange={(event) => setActive(event.target.checked)}
        />
        Активен
      </label>
      <div className={s.formActions}>
        <button
          type="button"
          className="btn btn--ghost btn--compact"
          data-testid="connector-cancel"
          onClick={onClose}
          disabled={busy}
        >
          Отмена
        </button>
        <button
          type="submit"
          className="btn btn--primary btn--compact"
          data-testid="connector-save"
          disabled={busy}
        >
          {editing ? 'Сохранить изменения' : 'Сохранить интеграцию'}
        </button>
      </div>
    </form>
  );
}

export function CrmIntegrations(): JSX.Element {
  const [connectors, setConnectors] = useState<CrmConnector[]>();
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [forbidden, setForbidden] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [form, setForm] = useState<CrmConnector | 'create' | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<CrmConnector | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [testState, setTestState] = useState<Record<number, { busy: boolean; result?: string }>>(
    {},
  );
  const [syncState, setSyncState] = useState<Record<number, { busy: boolean; result?: string }>>(
    {},
  );
  const aliveRef = useRef(true);
  const pollTimersRef = useRef(new Map<number, ReturnType<typeof setTimeout>>());
  const pollRunsRef = useRef(new Map<number, number>());

  useEffect(() => {
    aliveRef.current = true;
    const timers = pollTimersRef.current;
    return () => {
      aliveRef.current = false;
      for (const timer of timers.values()) clearTimeout(timer);
      timers.clear();
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setLoadError('');
    api.crmConnectors(controller.signal).then(
      (items) => {
        if (controller.signal.aborted) return;
        setConnectors(items);
        setForbidden('');
        setLoading(false);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setLoading(false);
        if (err instanceof ApiError && err.status === 403) {
          setForbidden(err.message);
          setConnectors(undefined);
          return;
        }
        setLoadError(
          err instanceof ApiError
            ? err.message
            : 'Не удалось загрузить интеграции. Проверьте соединение и попробуйте ещё раз.',
        );
      },
    );
    return () => controller.abort();
  }, [attempt]);

  async function handleTest(connector: CrmConnector) {
    setActionError('');
    setTestState((current) => ({ ...current, [connector.id]: { busy: true } }));
    try {
      const result = await api.testCrmConnector(connector.id);
      setTestState((current) => ({
        ...current,
        [connector.id]: { busy: false, result: result.detail },
      }));
    } catch (err) {
      setTestState((current) => ({
        ...current,
        [connector.id]: {
          busy: false,
          result:
            err instanceof ApiError
              ? err.message
              : 'Не удалось проверить интеграцию. Попробуйте ещё раз.',
        },
      }));
    }
  }

  function watchSync(connector: CrmConnector) {
    const runId = (pollRunsRef.current.get(connector.id) ?? 0) + 1;
    pollRunsRef.current.set(connector.id, runId);
    const existing = pollTimersRef.current.get(connector.id);
    if (existing !== undefined) clearTimeout(existing);

    let attempts = 0;
    const poll = async () => {
      pollTimersRef.current.delete(connector.id);
      if (!aliveRef.current || pollRunsRef.current.get(connector.id) !== runId) return;
      attempts += 1;
      try {
        const items = await api.crmConnectors();
        if (!aliveRef.current || pollRunsRef.current.get(connector.id) !== runId) return;
        const updated = items.find((item) => item.id === connector.id);
        if (updated) {
          setConnectors(items);
          if (syncChanged(connector, updated)) return;
        }
      } catch {
        // Сбой опроса не отменяет запущенную синхронизацию: ждём следующий тик.
      }
      if (attempts < SYNC_POLL_ATTEMPTS) {
        const timer = setTimeout(() => void poll(), SYNC_POLL_INTERVAL_MS);
        pollTimersRef.current.set(connector.id, timer);
      }
    };

    const timer = setTimeout(() => void poll(), SYNC_POLL_INTERVAL_MS);
    pollTimersRef.current.set(connector.id, timer);
  }

  async function handleSync(connector: CrmConnector) {
    setActionError('');
    setSyncState((current) => ({ ...current, [connector.id]: { busy: true } }));
    try {
      await api.syncCrmConnector(connector.id);
      setSyncState((current) => ({
        ...current,
        [connector.id]: { busy: false, result: 'Синхронизация запущена' },
      }));
      setAttempt((value) => value + 1);
      watchSync(connector);
    } catch (err) {
      setSyncState((current) => ({
        ...current,
        [connector.id]: {
          busy: false,
          result:
            err instanceof ApiError
              ? err.message
              : 'Не удалось запустить синхронизацию. Попробуйте ещё раз.',
        },
      }));
    }
  }

  async function confirmDelete() {
    if (!deleteTarget || deleting) return;
    setDeleting(true);
    setActionError('');
    try {
      await api.deleteCrmConnector(deleteTarget.id);
      setDeleteTarget(null);
      setAttempt((value) => value + 1);
    } catch (err) {
      setActionError(
        err instanceof ApiError
          ? err.message
          : 'Не удалось удалить интеграцию. Попробуйте ещё раз.',
      );
    } finally {
      setDeleting(false);
    }
  }

  function retry() {
    setLoading(true);
    setAttempt((value) => value + 1);
  }

  return (
    <section className={s.page} data-testid="crm-integrations-page">
      {forbidden ? (
        <div className={s.forbidden} role="alert" data-testid="crm-integrations-forbidden">
          {forbidden}
        </div>
      ) : (
        <>
          {!loadError && !form && (connectors !== undefined || !loading) && (
            <div className={s.toolbar}>
              <div className={s.intro}>
                <div>
                  <strong>Свяжите аккаунт Avito Job с CRM</strong>
                  <span>
                    Для каждого аккаунта можно настроить отдельный коннектор. Секрет хранится
                    защищённо и после сохранения здесь не показывается.
                  </span>
                </div>
              </div>
              <button
                type="button"
                className="btn btn--primary btn--compact"
                data-testid="crm-integrations-add"
                onClick={() => {
                  setActionError('');
                  setForm('create');
                }}
              >
                Добавить интеграцию
              </button>
            </div>
          )}
          {form && (
            <ConnectorForm
              connector={form === 'create' ? undefined : form}
              onClose={() => setForm(null)}
              onSaved={() => {
                setForm(null);
                setAttempt((value) => value + 1);
              }}
            />
          )}
          {actionError && (
            <p className={s.formError} role="alert">
              {actionError}
            </p>
          )}
          {loading && connectors === undefined && (
            <p className={s.status} role="status" data-testid="crm-integrations-status">
              Загружаем интеграции…
            </p>
          )}
          {loadError && (
            <div className={s.error} role="alert">
              <p data-testid="crm-integrations-error">{loadError}</p>
              <button
                type="button"
                className="btn btn--ghost btn--compact"
                data-testid="crm-integrations-retry"
                onClick={retry}
              >
                Повторить
              </button>
            </div>
          )}
          {connectors !== undefined && connectors.length === 0 && !form && !loading && (
            <div className={s.empty} data-testid="crm-integrations-empty">
              <h2>Интеграций пока нет</h2>
              <p>Подключите первый аккаунт Avito Job, чтобы отклики попадали в карточки CRM.</p>
              <button
                type="button"
                className="btn btn--primary btn--compact"
                data-testid="crm-integrations-add-empty"
                onClick={() => {
                  setActionError('');
                  setForm('create');
                }}
              >
                Добавить первую интеграцию
              </button>
            </div>
          )}
          {connectors !== undefined && connectors.length > 0 && (
            <div className={s.list} data-testid="crm-integrations-list">
              {connectors.map((connector) => {
                const test = testState[connector.id];
                const sync = syncState[connector.id];
                return (
                  <article
                    key={connector.id}
                    className={s.row}
                    data-testid={`connector-row-${connector.id}`}
                  >
                    <div className={s.rowTop}>
                      <div>
                        <p className={s.company}>{connector.name}</p>
                        <p className={s.clientId}>Client ID: {connector.client_id}</p>
                      </div>
                      <div className={s.meta}>
                        <span
                          className={s.statusBadge}
                          data-active={connector.is_active}
                          data-testid={`connector-status-${connector.id}`}
                        >
                          {connector.is_active ? 'Активен' : 'Отключён'}
                        </span>
                        <span>
                          Откликов за запуск: <strong>{connector.fetch_limit}</strong>
                        </span>
                      </div>
                      <div className={s.meta}>
                        <span className={s.lastSyncLabel}>Последняя синхронизация</span>
                        <strong data-testid={`connector-last-sync-${connector.id}`}>
                          {connector.last_sync_at
                            ? dateLabel(connector.last_sync_at)
                            : 'Ещё не запускалась'}
                        </strong>
                      </div>
                    </div>
                    {connector.last_error && (
                      <p
                        className={s.errorInline}
                        data-testid={`connector-last-error-${connector.id}`}
                      >
                        {connector.last_error}
                      </p>
                    )}
                    <div className={s.actions}>
                      <button
                        type="button"
                        className="btn btn--ghost btn--compact"
                        data-testid={`connector-test-${connector.id}`}
                        disabled={!!test?.busy}
                        onClick={() => void handleTest(connector)}
                      >
                        Проверить
                      </button>
                      <button
                        type="button"
                        className="btn btn--ghost btn--compact"
                        data-testid={`connector-sync-${connector.id}`}
                        disabled={!!sync?.busy}
                        onClick={() => void handleSync(connector)}
                      >
                        Синхронизировать
                      </button>
                      <button
                        type="button"
                        className="btn btn--ghost btn--compact"
                        data-testid={`connector-edit-${connector.id}`}
                        onClick={() => {
                          setActionError('');
                          setForm(connector);
                        }}
                      >
                        Изменить
                      </button>
                      <button
                        type="button"
                        className="btn btn--danger btn--compact"
                        data-testid={`connector-delete-${connector.id}`}
                        onClick={() => {
                          setActionError('');
                          setDeleteTarget(connector);
                        }}
                      >
                        Удалить
                      </button>
                    </div>
                    {test?.result !== undefined && (
                      <p
                        className={s.testResult}
                        role="status"
                        data-testid={`connector-test-result-${connector.id}`}
                      >
                        {test.result}
                      </p>
                    )}
                    {sync?.result !== undefined && (
                      <p
                        className={s.syncResult}
                        role="status"
                        data-testid={`connector-sync-result-${connector.id}`}
                      >
                        {sync.result}
                      </p>
                    )}
                  </article>
                );
              })}
            </div>
          )}
          {deleteTarget && (
            <div className={s.confirm} role="alertdialog" aria-labelledby="delete-connector-title">
              <p id="delete-connector-title">Удалить интеграцию «{deleteTarget.name}»?</p>
              <div className={s.confirmActions}>
                <button
                  type="button"
                  className="btn btn--ghost btn--compact"
                  data-testid="connector-delete-cancel"
                  onClick={() => setDeleteTarget(null)}
                  disabled={deleting}
                >
                  Отмена
                </button>
                <button
                  type="button"
                  className="btn btn--danger btn--compact"
                  data-testid="connector-delete-confirm"
                  onClick={() => void confirmDelete()}
                  disabled={deleting}
                >
                  Удалить
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
