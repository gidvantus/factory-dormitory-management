import { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import {
  api,
  type CrmCard,
  type CrmResponsibleRole,
  type CrmSettings,
  type CrmStatus,
} from '../api/client';
import { canEdit as canEditPermission, useExchangePermissions } from '../auth/exchangePermissions';
import pageStyles from '../workspace/Workspace.module.css';
import { CardForm } from './cards/CardForm';
import { Settings } from './cards/Settings';
import { ContactTile, Icon } from './cards/Shared';
import { normal, tileExtras, displayValue, type CardDraft, type Field } from './cards/model';
import { asContact, errorMessage } from './cardApi';
import { CrmIntegrations } from './CrmIntegrations';
import { CrmSettings as CrmSettingsPage } from './CrmSettings';
import { OpenCard } from './OpenCard';
import s from './cards/Cards.module.css';
import styles from './Crm.module.css';

function contactsLabel(count: number): string {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return `${count} контакт`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} контакта`;
  return `${count} контактов`;
}

function orderCards(cards: CrmCard[]): CrmCard[] {
  return [...cards].sort((left, right) => {
    if (left.is_archived !== right.is_archived) return left.is_archived ? 1 : -1;
    const byCreated = right.created_at.localeCompare(left.created_at);
    return byCreated !== 0 ? byCreated : right.id - left.id;
  });
}

export function Crm(): JSX.Element {
  const { cardId } = useParams<{ cardId?: string }>();
  const navigate = useNavigate();
  const permissions = useExchangePermissions();
  const canCreate = canEditPermission(permissions, 'crm_individual');
  const location = useLocation();
  const pathname = location.pathname.replace(/\/+$/, '');
  const isIntegrations = pathname.endsWith('/cabinet/crm/integrations');
  const isSettings = pathname.endsWith('/cabinet/crm/settings');
  const [settings, setSettings] = useState<CrmSettings>();
  const [cards, setCards] = useState<CrmCard[]>();
  const [statuses, setStatuses] = useState<CrmStatus[]>();
  const [responsibleRole, setResponsibleRole] = useState<CrmResponsibleRole>();
  const [attempt, setAttempt] = useState(0);
  const [loadError, setLoadError] = useState('');
  const [settingsError, setSettingsError] = useState('');
  const [dialog, setDialog] = useState<'create' | 'settings'>();
  const [search, setSearch] = useState('');
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    if (isIntegrations || isSettings) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoadError('');
    setSettingsError('');
    void api.crmSettings(signal).then(
      (data) => {
        if (!signal.aborted) setSettings(data);
      },
      (err: unknown) => {
        if (!signal.aborted)
          setSettingsError(errorMessage(err, 'Не удалось загрузить настройки CRM.'));
      },
    );
    void api.crmCards(signal).then(
      (items) => {
        if (!signal.aborted) setCards(orderCards(items));
      },
      (err: unknown) => {
        if (!signal.aborted)
          setLoadError(
            errorMessage(
              err,
              'Не удалось загрузить карточки. Проверьте соединение и попробуйте ещё раз.',
            ),
          );
      },
    );
    void api.crmStatuses(signal).then(
      (items) => {
        if (!signal.aborted) setStatuses(items);
      },
      (err: unknown) => {
        if (!signal.aborted) setLoadError(errorMessage(err, 'Не удалось загрузить статусы CRM.'));
      },
    );
    void api.crmResponsibleRole(signal).then(
      (data) => {
        if (!signal.aborted) setResponsibleRole(data);
      },
      (err: unknown) => {
        if (!signal.aborted)
          setLoadError(errorMessage(err, 'Не удалось загрузить настройки ответственного.'));
      },
    );
    return () => controller.abort();
  }, [attempt, isIntegrations, isSettings]);

  useEffect(() => {
    if (cardId) setDialog(undefined);
  }, [cardId]);

  function open(next: 'create' | 'settings') {
    setError('');
    setNotice('');
    setDialog(next);
  }
  function applyCard(card: CrmCard) {
    setCards(
      (current) => current && orderCards([card, ...current.filter((item) => item.id !== card.id)]),
    );
  }
  async function saveSettings(fields: Field[], tileIds: string[]) {
    if (!settings || busy) return;
    setError('');
    setBusy(true);
    try {
      const updated = await api.saveCrmSettings({
        revision: settings.revision,
        fields,
        tile_field_ids: tileIds,
      });
      setSettings(updated);
      setDialog(undefined);
      setNotice('Настройки применены ко всем карточкам');
    } catch (err) {
      setError(errorMessage(err, 'Не удалось сохранить настройки. Попробуйте ещё раз.'));
    } finally {
      setBusy(false);
    }
  }
  async function create({ values, statusId, responsibleUserId, responsibleName }: CardDraft) {
    if (busy) return;
    setError('');
    setBusy(true);
    try {
      const { name, phone, email, ...custom } = values;
      const custom_values = Object.fromEntries(Object.entries(custom).filter(([, value]) => value));
      const card = await api.createCrmCard({
        kind: 'individual',
        name,
        phone,
        email: email || null,
        inn: null,
        status_id: statusId,
        custom_values,
        ...(responsibleUserId !== null ? { responsible_user_id: responsibleUserId } : {}),
        ...(responsibleName !== null ? { responsible_name: responsibleName } : {}),
      });
      applyCard(card);
      setDialog(undefined);
      setSearch('');
      navigate('/cabinet/crm/' + card.id);
    } catch (err) {
      setError(
        errorMessage(
          err,
          'Не удалось создать карточку. Проверьте соединение и попробуйте ещё раз.',
        ),
      );
    } finally {
      setBusy(false);
    }
    return undefined;
  }

  const failure = settingsError || loadError;
  const ready = !!settings && !!cards && !!statuses && !!responsibleRole && !failure;
  const responsibleRoleId = responsibleRole?.role_id ?? null;
  const fields = settings?.fields ?? [];
  const extras = tileExtras(fields, settings?.tile_field_ids);
  const query = normal(search);
  const filtered = (cards ?? []).filter((card) => {
    if (!query) return true;
    const { values } = asContact(card);
    return (
      card.inn?.includes(query) ||
      normal(card.status_name ?? '').includes(query) ||
      normal(card.responsible_name ?? '').includes(query) ||
      fields.some((field) => {
        const raw = values[field.id];
        return (
          raw && (normal(raw).includes(query) || normal(displayValue(field, raw)).includes(query))
        );
      })
    );
  });
  const active = filtered.filter((card) => !card.is_archived);
  const archive = filtered.filter((card) => card.is_archived);
  const showArchive = !active.length || !!query || archiveOpen;
  function tile(card: CrmCard) {
    return (
      <ContactTile
        key={card.id}
        person={asContact(card)}
        fields={fields}
        extras={extras}
        to={'/cabinet/crm/' + card.id}
        archived={card.is_archived}
        active={String(card.id) === cardId}
      />
    );
  }

  return (
    <section
      className={s.cards + ' ' + s.workspace}
      aria-labelledby="crm-title"
      data-testid="crm-page"
    >
      <div className={pageStyles['page-heading']}>
        <div>
          <p className={pageStyles.eyebrow}>Рабочее пространство</p>
          <h1 id="crm-title" tabIndex={-1}>
            CRM
          </h1>
          <p className={pageStyles.subtitle}>Карточки контактов и история изменений</p>
        </div>
        <div className={s.actions + ' ' + styles.actions}>
          {canCreate && !isIntegrations && !isSettings && (
            <button
              className="btn btn--ghost btn--compact"
              disabled={!ready}
              onClick={() => open('settings')}
              data-testid="crm-settings-open"
            >
              <Icon name="settings" />
              Настройки
            </button>
          )}
          {canCreate && (
            <button
              className="btn btn--primary btn--compact"
              disabled={!ready}
              onClick={() => open('create')}
              data-testid="crm-add"
            >
              <Icon name="plus" />
              Создать карточку
            </button>
          )}
        </div>
      </div>
      <nav className={styles.crmTabs} aria-label="Разделы CRM">
        <Link
          to="/cabinet/crm"
          className={styles.crmTab}
          aria-current={!isIntegrations && !isSettings ? 'page' : undefined}
        >
          Лиды
        </Link>
        <Link
          to="/cabinet/crm/integrations"
          className={styles.crmTab}
          aria-current={isIntegrations ? 'page' : undefined}
        >
          Интеграция
        </Link>
        <Link
          to="/cabinet/crm/settings"
          className={styles.crmTab}
          data-testid="crm-tab-settings"
          aria-current={isSettings ? 'page' : undefined}
        >
          Настройки
        </Link>
      </nav>
      {isIntegrations ? (
        <CrmIntegrations />
      ) : isSettings ? (
        <CrmSettingsPage />
      ) : (
        <>
          {notice && (
            <p role="status" className={s.notice}>
              <Icon name="check" />
              {notice}
            </p>
          )}
          {failure ? (
            <div role="alert" data-testid="crm-status" className={pageStyles['organization-error']}>
              <p data-testid="crm-error">{failure}</p>
              <button
                type="button"
                data-testid="crm-retry"
                onClick={() => setAttempt((n) => n + 1)}
              >
                Повторить
              </button>
            </div>
          ) : !settings || !cards ? (
            <p className={pageStyles['view-note']} role="status" data-testid="crm-status">
              Загружаем карточки…
            </p>
          ) : cards.length === 0 ? (
            <div className={pageStyles['empty-state']} data-testid="crm-empty">
              <h2>Карточек пока нет</h2>
              {canCreate && (
                <button
                  className="btn btn--primary btn--compact"
                  data-testid="crm-add-empty"
                  onClick={() => open('create')}
                >
                  Создать карточку
                </button>
              )}
            </div>
          ) : (
            <section className={s.contacts} aria-labelledby="crm-list-title">
              <div className={s.toolbar}>
                <h2 id="crm-list-title">
                  Контакты <span title={contactsLabel(active.length)}>{active.length}</span>
                </h2>
                <label>
                  <Icon name="search" />
                  <input
                    type="search"
                    aria-label="Поиск по карточкам"
                    placeholder="Поиск по карточкам"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                  />
                </label>
              </div>
              {!!active.length && (
                <div className={s.contactGrid} data-testid="crm-list">
                  {active.map(tile)}
                </div>
              )}
              {!filtered.length && <p className={s.noResults}>Карточки не найдены</p>}
              {!active.length && !!archive.length && !query && (
                <div className={styles.emptyActive} data-testid="crm-empty-active">
                  <strong>Активных контактов нет</strong>Архивные контакты можно восстановить в
                  любой момент.
                </div>
              )}
              {!!archive.length && (
                <details
                  className={styles.archive}
                  data-testid="crm-archive-section"
                  open={showArchive}
                  onToggle={(event) => {
                    if (active.length && !query) setArchiveOpen(event.currentTarget.open);
                  }}
                >
                  <summary className={styles.archiveSummary} data-testid="crm-archive-summary">
                    Архивные контакты ({archive.length})
                  </summary>
                  <div className={s.contactGrid}>{archive.map(tile)}</div>
                </details>
              )}
            </section>
          )}
          {settings && !cardId && canCreate && dialog === 'settings' && (
            <Settings
              config={{
                fields,
                tileFieldIds: settings.tile_field_ids,
                contacts: (cards ?? []).slice(0, 3).map((card) => asContact(card)),
              }}
              onClose={() => setDialog(undefined)}
              onSave={saveSettings}
              busy={busy}
              saveError={error}
            />
          )}
          {settings && !cardId && canCreate && dialog === 'create' && (
            <CardForm
              fields={fields}
              statuses={statuses ?? []}
              author={settings.author}
              responsibleRoleId={responsibleRoleId}
              onClose={() => setDialog(undefined)}
              onSave={create}
              busy={busy}
              error={error}
            />
          )}
          {cardId && settings && statuses && responsibleRole && (
            <OpenCard
              key={cardId}
              id={cardId}
              settings={settings}
              statuses={statuses}
              responsibleRoleId={responsibleRoleId}
              onChanged={applyCard}
            />
          )}
        </>
      )}
    </section>
  );
}
