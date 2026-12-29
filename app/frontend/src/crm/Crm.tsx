import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { FormEvent, MouseEvent } from 'react';
import { createPortal } from 'react-dom';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { api, ApiError } from '../api/client';
import type { CrmCard, CrmCardKind, CrmCardUpdateInput } from '../api/client';
import { useExchangePermissions } from '../auth/exchangePermissions';
import type { ExchangePermissions } from '../auth/exchangePermissions';
import { Modal } from '../components/Modal';
import pageStyles from '../workspace/Workspace.module.css';
import styles from './Crm.module.css';

const LIST_LOAD_ERROR = 'Не удалось загрузить карточки. Проверьте соединение и попробуйте ещё раз.';
const CARD_LOAD_ERROR = 'Не удалось загрузить карточку. Проверьте соединение и попробуйте ещё раз.';
const CREATE_ERROR = 'Не удалось создать карточку. Проверьте соединение и попробуйте ещё раз.';
const SAVE_ERROR = 'Не удалось сохранить карточку. Проверьте соединение и попробуйте ещё раз.';
const SESSION_ERROR = 'Сессия завершилась. Войдите в аккаунт снова.';

const KIND_LABELS: Record<CrmCardKind, string> = {
  individual: 'Физическое лицо',
  legal_entity: 'Юридическое лицо',
};

interface CrmKindAccess {
  individual: boolean;
  legal: boolean;
}

/** Отсутствие поля в старом ответе — право включено, как принято в проекте. */
function crmKindAccess(permissions: ExchangePermissions): CrmKindAccess {
  return {
    individual: permissions.crm_individual_enabled !== false,
    legal: permissions.crm_legal_entity_enabled !== false,
  };
}

function crmSubtitle(access: CrmKindAccess): string {
  if (access.individual && access.legal) return 'Карточки физических и юридических лиц';
  if (access.individual) return 'Карточки физических лиц';
  return 'Карточки юридических лиц';
}

function crmEmptyText(access: CrmKindAccess): string {
  if (access.individual && access.legal) {
    return 'Добавьте первую карточку физического или юридического лица.';
  }
  if (access.individual) return 'Добавьте первую карточку физического лица.';
  return 'Добавьте первую карточку юридического лица.';
}

const DATE_FORMAT = new Intl.DateTimeFormat('ru-RU', {
  timeZone: 'Europe/Moscow',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

const MOMENT_FORMAT = new Intl.DateTimeFormat('ru-RU', {
  timeZone: 'Europe/Moscow',
  day: 'numeric',
  month: 'long',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

function dateLabel(value: string): string {
  const moment = new Date(value);
  return Number.isNaN(moment.getTime()) ? value : DATE_FORMAT.format(moment).replace('.', '');
}

function momentLabel(value: string): string {
  const moment = new Date(value);
  return Number.isNaN(moment.getTime()) ? value : MOMENT_FORMAT.format(moment);
}

function errorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  return error.status === 401 ? SESSION_ERROR : error.message;
}

function initials(name: string): string {
  const word = name.trim().split(/\s+/)[0] ?? '';
  return word ? word.slice(0, 1).toUpperCase() : '—';
}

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

/**
 * Раздел «CRM»: список карточек организации, форма создания и карточка в
 * правом модальном окне поверх списка.
 *
 * Маршруты `/cabinet/crm` и `/cabinet/crm/:cardId` ведут в этот модуль: реестр
 * смонтирован на обоих, а `cardId` открывает выбранную карточку в drawer.
 * Право раздела и пробный период проверяет оболочка кабинета, а тексты
 * отказов сервера экран показывает дословно (`ApiError.message`).
 */
export function Crm(): JSX.Element {
  const { cardId } = useParams<{ cardId?: string }>();
  const [updatedCard, setUpdatedCard] = useState<CrmCard | null>(null);
  return (
    <>
      <CrmList selectedId={cardId} updatedCard={updatedCard} />
      {cardId && <CrmCardDrawer cardId={cardId} onCardChanged={(card) => setUpdatedCard(card)} />}
    </>
  );
}

function CrmListRow({
  card,
  archived,
  active,
}: {
  card: CrmCard;
  archived: boolean;
  active: boolean;
}): JSX.Element {
  return (
    <Link
      className={`${styles.row} ${active ? styles.rowActive : ''} ${
        archived ? styles.archivedRow : ''
      }`}
      to={`/cabinet/crm/${card.id}`}
      aria-current={active ? 'true' : undefined}
      data-testid={`crm-card-${card.id}`}
      data-archived={archived ? 'true' : undefined}
    >
      <span className={styles.person}>
        <span
          className={`${styles.avatar} ${card.kind === 'legal_entity' ? styles.avatarLegal : ''}`}
          aria-hidden="true"
        >
          {initials(card.name)}
        </span>
        <span className={styles.nameWrap}>
          <span className={styles.name}>{card.name}</span>
          <span className={styles.kind}>{KIND_LABELS[card.kind]}</span>
        </span>
      </span>
      <span className={styles.value}>
        {card.kind === 'individual' ? (card.phone ?? '—') : (card.inn ?? '—')}
      </span>
      <span className={styles.value}>{card.email ?? '—'}</span>
      {archived ? (
        <span className={styles.statusInline}>
          <span className={styles.archiveBadge}>Архив</span>
          <time className={styles.date} dateTime={card.created_at}>
            {dateLabel(card.created_at)}
          </time>
        </span>
      ) : (
        <time className={styles.date} dateTime={card.created_at}>
          {dateLabel(card.created_at)}
        </time>
      )}
    </Link>
  );
}

function CrmList({
  selectedId,
  updatedCard,
}: {
  selectedId?: string;
  updatedCard: CrmCard | null;
}): JSX.Element {
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [cards, setCards] = useState<CrmCard[]>([]);
  const [loadError, setLoadError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [formOpen, setFormOpen] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const permissions = useExchangePermissions();
  const access = crmKindAccess(permissions);

  useEffect(() => {
    if (selectedId) setFormOpen(false);
  }, [selectedId]);

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    setLoadError('');
    void api.crmCards(controller.signal).then(
      (items) => {
        if (controller.signal.aborted) return;
        setCards(Array.isArray(items) ? items : []);
        setStatus('ready');
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setLoadError(errorMessage(error, LIST_LOAD_ERROR));
        setStatus('error');
      },
    );
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (!updatedCard) return;
    setCards((current) => current.map((card) => (card.id === updatedCard.id ? updatedCard : card)));
  }, [updatedCard]);

  const ordered = orderCards(cards);
  const activeCards = ordered.filter((card) => !card.is_archived);
  const archivedCards = ordered.filter((card) => card.is_archived);

  useEffect(() => {
    if (status === 'ready' && activeCards.length === 0 && archivedCards.length > 0) {
      setArchiveOpen(true);
    }
  }, [status, activeCards.length, archivedCards.length]);

  function toggleArchive(event: MouseEvent<HTMLElement>): void {
    event.preventDefault();
    setArchiveOpen((open) => !open);
  }

  return (
    <section aria-labelledby="crm-title" data-testid="crm-page">
      <div className={pageStyles['page-heading']}>
        <div>
          <p className={pageStyles.eyebrow}>Рабочее пространство</p>
          <h1 id="crm-title" tabIndex={-1}>
            CRM
          </h1>
          <p className={pageStyles.subtitle}>{crmSubtitle(access)}</p>
        </div>
        <button
          className="btn btn--primary btn--compact"
          type="button"
          data-testid="crm-add"
          onClick={() => setFormOpen(true)}
          disabled={status === 'error'}
        >
          Добавить карточку
        </button>
      </div>

      {status === 'loading' && (
        <p className={pageStyles['view-note']} role="status" data-testid="crm-status">
          Загружаем карточки…
        </p>
      )}

      {status === 'error' && (
        <div className={pageStyles['organization-error']} role="alert" data-testid="crm-status">
          <p data-testid="crm-error">{loadError}</p>
          <button type="button" data-testid="crm-retry" onClick={() => setAttempt((n) => n + 1)}>
            Повторить
          </button>
        </div>
      )}

      {status === 'ready' && cards.length === 0 && (
        <div className={pageStyles['empty-state']} data-testid="crm-empty">
          <h2>Карточек пока нет</h2>
          <p>{crmEmptyText(access)}</p>
          <button
            className="btn btn--primary btn--sm"
            type="button"
            data-testid="crm-add-empty"
            onClick={() => setFormOpen(true)}
          >
            Добавить карточку
          </button>
        </div>
      )}

      {status === 'ready' && cards.length > 0 && (
        <section className={styles.listPanel} aria-labelledby="crm-list-title">
          <div className={styles.listHeader}>
            <h2 className={styles.listTitle} id="crm-list-title">
              Контакты
            </h2>
            <span className={styles.count}>{contactsLabel(activeCards.length)}</span>
          </div>
          {activeCards.length === 0 ? (
            <div className={styles.emptyActive} data-testid="crm-empty-active">
              <strong>Активных контактов нет</strong>
              <span>Архивные контакты можно восстановить в любой момент.</span>
            </div>
          ) : (
            <div className={styles.list} data-testid="crm-list">
              {activeCards.map((card) => (
                <CrmListRow
                  key={card.id}
                  card={card}
                  archived={false}
                  active={selectedId === String(card.id)}
                />
              ))}
            </div>
          )}
          {archivedCards.length > 0 && (
            <details
              className={styles.archive}
              data-testid="crm-archive-section"
              open={archiveOpen}
            >
              <summary
                className={styles.archiveSummary}
                data-testid="crm-archive-summary"
                onClick={toggleArchive}
              >
                Архивные контакты ({archivedCards.length})
              </summary>
              <div className={styles.list}>
                {archivedCards.map((card) => (
                  <CrmListRow
                    key={card.id}
                    card={card}
                    archived
                    active={selectedId === String(card.id)}
                  />
                ))}
              </div>
            </details>
          )}
        </section>
      )}

      {formOpen && status !== 'error' && (
        <CrmForm onCancel={() => setFormOpen(false)} onCreated={() => setAttempt((n) => n + 1)} />
      )}
    </section>
  );
}

function CrmForm({
  onCancel,
  onCreated,
}: {
  onCancel: () => void;
  onCreated: () => void;
}): JSX.Element {
  const navigate = useNavigate();
  const permissions = useExchangePermissions();
  const access = crmKindAccess(permissions);
  const lockedKind: CrmCardKind | null =
    access.individual && access.legal
      ? null
      : access.individual
        ? 'individual'
        : access.legal
          ? 'legal_entity'
          : null;
  const [kind, setKind] = useState<CrmCardKind>(lockedKind ?? 'individual');
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [email, setEmail] = useState('');
  const [inn, setInn] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const nameRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    nameRef.current?.focus();
  }, []);

  function chooseKind(next: CrmCardKind): void {
    setKind(next);
    setError('');
  }

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    setError('');
    try {
      const card = await api.createCrmCard({
        kind,
        name: name.trim(),
        phone: phone.trim() || null,
        email: email.trim() || null,
        inn: kind === 'legal_entity' ? inn.trim() || null : null,
      });
      onCreated();
      navigate(`/cabinet/crm/${card.id}`);
    } catch (caught: unknown) {
      setError(errorMessage(caught, CREATE_ERROR));
      setSubmitting(false);
    }
  }

  return (
    <section className={styles.formPanel} aria-labelledby="crm-form-title">
      <div className={styles.formHeader}>
        <div>
          <h2 className={styles.formTitle} id="crm-form-title">
            Создание карточки
          </h2>
          <p className={pageStyles.subtitle}>Вид контакта определяет обязательные поля</p>
        </div>
        <div className={styles.choice} role="group" aria-label="Вид карточки">
          {(lockedKind === null
            ? (['individual', 'legal_entity'] as const)
            : ([lockedKind] as const)
          ).map((option) => (
            <button
              key={option}
              className="btn btn--choice"
              type="button"
              aria-pressed={kind === option}
              data-testid={option === 'individual' ? 'crm-kind-individual' : 'crm-kind-legal'}
              onClick={() => chooseKind(option)}
            >
              {KIND_LABELS[option]}
            </button>
          ))}
        </div>
      </div>

      <form className={styles.fields} onSubmit={(event) => void submit(event)} noValidate>
        <label className={styles.field} htmlFor="crm-name">
          {kind === 'individual' ? 'ФИО' : 'Наименование'}
          <input
            id="crm-name"
            ref={nameRef}
            data-testid="crm-name"
            type="text"
            value={name}
            onChange={(event) => setName(event.target.value)}
            disabled={submitting}
          />
        </label>

        {kind === 'legal_entity' && (
          <label className={styles.field} htmlFor="crm-inn">
            ИНН <span className={styles.hint}>10 или 12 цифр</span>
            <input
              id="crm-inn"
              data-testid="crm-inn"
              type="text"
              inputMode="numeric"
              value={inn}
              onChange={(event) => setInn(event.target.value)}
              disabled={submitting}
            />
          </label>
        )}

        <label className={styles.field} htmlFor="crm-phone">
          Телефон{' '}
          <span className={styles.hint}>
            {kind === 'individual' ? 'обязательно для физического лица' : 'необязательно'}
          </span>
          <input
            id="crm-phone"
            data-testid="crm-phone"
            type="tel"
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
            disabled={submitting}
          />
        </label>

        <label className={styles.field} htmlFor="crm-email">
          Email <span className={styles.hint}>необязательно</span>
          <input
            id="crm-email"
            data-testid="crm-email"
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            disabled={submitting}
          />
        </label>

        <div className={styles.actions}>
          <button
            className="btn btn--primary btn--compact"
            type="submit"
            data-testid="crm-submit"
            disabled={submitting}
          >
            {submitting ? 'Создаём…' : 'Создать карточку'}
          </button>
          <button
            className="btn btn--ghost btn--compact"
            type="button"
            data-testid="crm-cancel"
            onClick={onCancel}
            disabled={submitting}
          >
            Отмена
          </button>
        </div>
      </form>

      {error && (
        <p className={styles.formError} role="alert" data-testid="crm-error">
          {error}
        </p>
      )}
    </section>
  );
}

function CrmEditModal({
  card,
  onClose,
  onSaved,
}: {
  card: CrmCard;
  onClose: () => void;
  onSaved: (card: CrmCard) => void;
}): JSX.Element {
  const [name, setName] = useState(card.name);
  const [phone, setPhone] = useState(card.phone ?? '');
  const [email, setEmail] = useState(card.email ?? '');
  const [inn, setInn] = useState(card.inn ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const normalizedName = name.trim().replace(/\s+/g, ' ');
  const normalizedPhone = phone.trim();
  const normalizedEmail = email.trim();
  const normalizedInn = inn.trim();

  const changes: CrmCardUpdateInput = {};
  if (normalizedName !== card.name) changes.name = normalizedName;
  if (normalizedPhone !== (card.phone ?? '')) changes.phone = normalizedPhone || null;
  if (normalizedEmail !== (card.email ?? '')) changes.email = normalizedEmail || null;
  if (card.kind === 'legal_entity' && normalizedInn !== (card.inn ?? '')) {
    changes.inn = normalizedInn || null;
  }
  const dirty = Object.keys(changes).length > 0;

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (saving || !dirty) return;
    setSaving(true);
    setError('');
    try {
      const updated = await api.updateCrmCard(card.id, changes);
      onSaved(updated);
    } catch (caught: unknown) {
      setError(errorMessage(caught, SAVE_ERROR));
      setSaving(false);
    }
  }

  return createPortal(
    <Modal
      title="Редактировать карточку"
      testId="crm-edit-modal"
      onClose={onClose}
      closeDisabled={saving}
      protectChanges={false}
    >
      <p className={styles.editKind} data-testid="crm-edit-kind">
        {KIND_LABELS[card.kind]}
      </p>
      <form className="form" noValidate onSubmit={(event) => void submit(event)}>
        <div className="field">
          <label className="field__label" htmlFor="crm-edit-name">
            {card.kind === 'individual' ? 'ФИО' : 'Наименование'}
          </label>
          <input
            id="crm-edit-name"
            className="field__input"
            data-testid="crm-edit-name"
            type="text"
            value={name}
            onChange={(event) => setName(event.target.value)}
            disabled={saving}
          />
        </div>
        {card.kind === 'legal_entity' && (
          <div className="field">
            <label className="field__label" htmlFor="crm-edit-inn">
              ИНН
            </label>
            <input
              id="crm-edit-inn"
              className="field__input"
              data-testid="crm-edit-inn"
              type="text"
              inputMode="numeric"
              value={inn}
              onChange={(event) => setInn(event.target.value)}
              disabled={saving}
            />
          </div>
        )}
        <div className="field">
          <label className="field__label" htmlFor="crm-edit-phone">
            Телефон
          </label>
          <input
            id="crm-edit-phone"
            className="field__input"
            data-testid="crm-edit-phone"
            type="tel"
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
            disabled={saving}
          />
        </div>
        <div className="field">
          <label className="field__label" htmlFor="crm-edit-email">
            Email
          </label>
          <input
            id="crm-edit-email"
            className="field__input"
            data-testid="crm-edit-email"
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            disabled={saving}
          />
        </div>
        {error && (
          <p className={styles.formError} role="alert" data-testid="crm-edit-error">
            {error}
          </p>
        )}
        <div className="dialog-actions">
          <button
            className="btn btn--ghost btn--compact"
            type="button"
            data-testid="crm-edit-cancel"
            onClick={onClose}
            disabled={saving}
          >
            Отмена
          </button>
          <button
            className="btn btn--primary btn--compact"
            type="submit"
            data-testid="crm-edit-submit"
            disabled={saving || !dirty}
          >
            {saving ? 'Сохраняем…' : 'Сохранить'}
          </button>
        </div>
      </form>
    </Modal>,
    document.body,
  );
}

function CrmArchiveModal({
  card,
  onClose,
  onArchived,
}: {
  card: CrmCard;
  onClose: () => void;
  onArchived: (card: CrmCard) => void;
}): JSX.Element {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function confirm(): Promise<void> {
    if (saving) return;
    setSaving(true);
    setError('');
    try {
      const updated = await api.updateCrmCard(card.id, { is_archived: true });
      onArchived(updated);
    } catch (caught: unknown) {
      setError(errorMessage(caught, SAVE_ERROR));
      setSaving(false);
    }
  }

  return createPortal(
    <Modal
      title={`Перенести «${card.name}» в архив?`}
      testId="crm-archive-modal"
      onClose={onClose}
      closeDisabled={saving}
      protectChanges={false}
    >
      <p className={styles.confirmText}>
        Карточка уйдёт в архив. Данные сохранятся, восстановить можно в любой момент.
      </p>
      {error && (
        <p className={styles.formError} role="alert" data-testid="crm-archive-error">
          {error}
        </p>
      )}
      <div className="dialog-actions">
        <button
          className="btn btn--ghost btn--compact"
          type="button"
          data-testid="crm-archive-cancel"
          onClick={onClose}
          disabled={saving}
        >
          Отмена
        </button>
        <button
          className="btn btn--danger btn--compact"
          type="button"
          data-testid="crm-archive-confirm"
          onClick={() => void confirm()}
          disabled={saving}
        >
          {saving ? 'Переносим…' : 'Перенести в архив'}
        </button>
      </div>
    </Modal>,
    document.body,
  );
}

const DRAWER_TEST_ID = 'crm-card-drawer';

function CrmCardDrawer({
  cardId,
  onCardChanged,
}: {
  cardId: string;
  onCardChanged: (card: CrmCard) => void;
}): JSX.Element {
  const navigate = useNavigate();
  const [status, setStatus] = useState<'loading' | 'ready' | 'error' | 'not-found' | 'forbidden'>(
    'loading',
  );
  const [card, setCard] = useState<CrmCard | null>(null);
  const [loadError, setLoadError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [dialog, setDialog] = useState<'edit' | 'archive' | null>(null);
  const [restoring, setRestoring] = useState(false);
  const [actionError, setActionError] = useState('');
  const triggerRef = useRef<HTMLElement | null | undefined>(undefined);

  // Оболочка кабинета на каждую смену pathname переводит фокус на заголовок
  // раздела (`Cabinet.tsx`): при открытии это уводит фокус из диалога, а при
  // закрытии — со строки списка. Запоминаем строку-источник до того, как Modal
  // начнёт управлять фокусом, а сам фокус восстанавливаем после эффекта
  // оболочки — отдельным кадром.
  useLayoutEffect(() => {
    if (triggerRef.current !== undefined) return;
    triggerRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
  }, []);

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      const panel = document.querySelector<HTMLElement>(`[data-testid="${DRAWER_TEST_ID}"]`);
      if (panel === null) return;
      const active = document.activeElement;
      if (active !== null && panel.contains(active)) return;
      panel.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [cardId]);

  useEffect(
    () => () => {
      const trigger = triggerRef.current;
      window.requestAnimationFrame(() => {
        if (!trigger?.isConnected) return;
        const page = document.querySelector('[data-testid="crm-page"]');
        if (!page?.contains(trigger)) return;
        trigger.focus({ preventScroll: true });
      });
    },
    [],
  );

  useEffect(() => {
    setDialog(null);
    setActionError('');
  }, [cardId]);

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    setLoadError('');
    void api.crmCard(cardId, controller.signal).then(
      (item) => {
        if (controller.signal.aborted) return;
        setCard(item);
        setStatus('ready');
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 404) {
          setLoadError(error.message);
          setStatus('not-found');
          return;
        }
        if (error instanceof ApiError && error.status === 403) {
          setLoadError(error.message);
          setStatus('forbidden');
          return;
        }
        setLoadError(errorMessage(error, CARD_LOAD_ERROR));
        setStatus('error');
      },
    );
    return () => controller.abort();
  }, [cardId, attempt]);

  function applyCard(updated: CrmCard): void {
    setCard(updated);
    onCardChanged(updated);
  }

  async function restore(): Promise<void> {
    if (!card || restoring) return;
    setRestoring(true);
    setActionError('');
    try {
      const updated = await api.updateCrmCard(card.id, { is_archived: false });
      applyCard(updated);
    } catch (caught: unknown) {
      setActionError(errorMessage(caught, SAVE_ERROR));
    } finally {
      setRestoring(false);
    }
  }

  return (
    <>
      <Modal
        title="Карточка CRM"
        testId={DRAWER_TEST_ID}
        initialFocus="panel"
        onClose={() => {
          if (dialog === null) navigate('/cabinet/crm', { replace: true });
        }}
        panelClassName={styles.drawer}
        containerClassName={styles.drawerContainer}
      >
        {status === 'loading' && (
          <p className={pageStyles['view-note']} role="status" data-testid="crm-card-drawer-status">
            Загружаем карточку…
          </p>
        )}

        {(status === 'not-found' || status === 'error' || status === 'forbidden') && (
          <div
            className={pageStyles['organization-error']}
            role="alert"
            data-testid="crm-card-drawer-status"
          >
            <p data-testid="crm-card-drawer-error">{loadError}</p>
            {status === 'error' && (
              <button
                type="button"
                data-testid="crm-card-drawer-retry"
                onClick={() => setAttempt((n) => n + 1)}
              >
                Повторить
              </button>
            )}
            {status === 'not-found' && (
              <Link
                className="btn btn--ghost btn--compact"
                to="/cabinet/crm"
                replace
                data-testid="crm-back"
              >
                К списку контактов
              </Link>
            )}
          </div>
        )}

        {status === 'ready' && card && (
          <article className={styles.cardPanel} data-testid="crm-card">
            <div className={styles.cardTop}>
              <div className={styles.cardTitleWrap}>
                <div className={styles.cardMeta}>
                  <p className={styles.cardKind}>{KIND_LABELS[card.kind]}</p>
                  {card.is_archived && (
                    <span className={styles.cardArchiveBadge} data-testid="crm-card-archive-badge">
                      Архив
                    </span>
                  )}
                </div>
                <h2 className={styles.cardName} data-testid="crm-card-name">
                  {card.name}
                </h2>
              </div>
              <div className={styles.cardActions}>
                {card.is_archived ? (
                  <button
                    className="btn btn--outline btn--compact"
                    type="button"
                    data-testid="crm-restore"
                    onClick={() => void restore()}
                    disabled={restoring}
                  >
                    {restoring ? 'Восстанавливаем…' : 'Восстановить'}
                  </button>
                ) : (
                  <>
                    <button
                      className="btn btn--outline btn--compact"
                      type="button"
                      data-testid="crm-edit"
                      onClick={() => {
                        setActionError('');
                        setDialog('edit');
                      }}
                    >
                      Редактировать
                    </button>
                    <button
                      className="btn btn--danger btn--compact"
                      type="button"
                      data-testid="crm-archive"
                      onClick={() => {
                        setActionError('');
                        setDialog('archive');
                      }}
                    >
                      В архив
                    </button>
                  </>
                )}
              </div>
            </div>
            <dl className={styles.details}>
              <dt>Вид</dt>
              <dd data-testid="crm-card-kind">{KIND_LABELS[card.kind]}</dd>
              <dt>Телефон</dt>
              <dd data-testid="crm-card-phone">{card.phone ?? 'Не указан'}</dd>
              <dt>Email</dt>
              <dd data-testid="crm-card-email">{card.email ?? 'Не указан'}</dd>
              <dt>ИНН</dt>
              <dd data-testid="crm-card-inn">{card.inn ?? 'Не указан'}</dd>
              <dt>Создана</dt>
              <dd>{momentLabel(card.created_at)}</dd>
            </dl>
            {actionError && (
              <p className={styles.formError} role="alert" data-testid="crm-action-error">
                {actionError}
              </p>
            )}
          </article>
        )}
      </Modal>

      {dialog === 'edit' && card && (
        <CrmEditModal
          card={card}
          onClose={() => setDialog(null)}
          onSaved={(updated) => {
            applyCard(updated);
            setDialog(null);
            setActionError('');
          }}
        />
      )}
      {dialog === 'archive' && card && (
        <CrmArchiveModal
          card={card}
          onClose={() => setDialog(null)}
          onArchived={(updated) => {
            applyCard(updated);
            setDialog(null);
            setActionError('');
          }}
        />
      )}
    </>
  );
}
