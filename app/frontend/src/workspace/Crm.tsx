import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { api, ApiError } from '../api/client';
import type { CrmCard, CrmCardKind } from '../api/client';
import { Modal } from '../components/Modal';
import pageStyles from './Workspace.module.css';
import styles from './Crm.module.css';

const LIST_LOAD_ERROR = 'Не удалось загрузить карточки. Проверьте соединение и попробуйте ещё раз.';
const CARD_LOAD_ERROR = 'Не удалось загрузить карточку. Проверьте соединение и попробуйте ещё раз.';
const CREATE_ERROR = 'Не удалось создать карточку. Проверьте соединение и попробуйте ещё раз.';
const SESSION_ERROR = 'Сессия завершилась. Войдите в аккаунт снова.';

const KIND_LABELS: Record<CrmCardKind, string> = {
  individual: 'Физическое лицо',
  legal_entity: 'Юридическое лицо',
};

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
  return (
    <>
      <CrmList selectedId={cardId} />
      {cardId && <CrmCardDrawer cardId={cardId} />}
    </>
  );
}

function CrmList({ selectedId }: { selectedId?: string }): JSX.Element {
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [cards, setCards] = useState<CrmCard[]>([]);
  const [loadError, setLoadError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [formOpen, setFormOpen] = useState(false);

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

  return (
    <section aria-labelledby="crm-title" data-testid="crm-page">
      <div className={pageStyles['page-heading']}>
        <div>
          <p className={pageStyles.eyebrow}>Рабочее пространство</p>
          <h1 id="crm-title" tabIndex={-1}>
            CRM
          </h1>
          <p className={pageStyles.subtitle}>Карточки физических и юридических лиц</p>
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
          <p>Добавьте первую карточку физического или юридического лица.</p>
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
              Все контакты
            </h2>
            <span className={styles.count}>{contactsLabel(cards.length)}</span>
          </div>
          <div className={styles.list} data-testid="crm-list">
            {cards.map((card) => {
              const active = selectedId === String(card.id);
              return (
                <Link
                  className={`${styles.row} ${active ? styles.rowActive : ''}`}
                  key={card.id}
                  to={`/cabinet/crm/${card.id}`}
                  aria-current={active ? 'true' : undefined}
                  data-testid={`crm-card-${card.id}`}
                >
                  <span className={styles.person}>
                    <span
                      className={`${styles.avatar} ${
                        card.kind === 'legal_entity' ? styles.avatarLegal : ''
                      }`}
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
                  <time className={styles.date} dateTime={card.created_at}>
                    {dateLabel(card.created_at)}
                  </time>
                </Link>
              );
            })}
          </div>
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
  const [kind, setKind] = useState<CrmCardKind>('individual');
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
          <button
            className="btn btn--choice"
            type="button"
            aria-pressed={kind === 'individual'}
            data-testid="crm-kind-individual"
            onClick={() => chooseKind('individual')}
          >
            Физическое лицо
          </button>
          <button
            className="btn btn--choice"
            type="button"
            aria-pressed={kind === 'legal_entity'}
            data-testid="crm-kind-legal"
            onClick={() => chooseKind('legal_entity')}
          >
            Юридическое лицо
          </button>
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

const DRAWER_TEST_ID = 'crm-card-drawer';

function CrmCardDrawer({ cardId }: { cardId: string }): JSX.Element {
  const navigate = useNavigate();
  const [status, setStatus] = useState<'loading' | 'ready' | 'error' | 'not-found'>('loading');
  const [card, setCard] = useState<CrmCard | null>(null);
  const [loadError, setLoadError] = useState('');
  const [attempt, setAttempt] = useState(0);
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
        setLoadError(errorMessage(error, CARD_LOAD_ERROR));
        setStatus('error');
      },
    );
    return () => controller.abort();
  }, [cardId, attempt]);

  return (
    <Modal
      title="Карточка CRM"
      testId={DRAWER_TEST_ID}
      initialFocus="panel"
      onClose={() => navigate('/cabinet/crm', { replace: true })}
      panelClassName={styles.drawer}
      containerClassName={styles.drawerContainer}
    >
      {status === 'loading' && (
        <p className={pageStyles['view-note']} role="status" data-testid="crm-card-drawer-status">
          Загружаем карточку…
        </p>
      )}

      {(status === 'not-found' || status === 'error') && (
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
          <p className={styles.cardKind}>{KIND_LABELS[card.kind]}</p>
          <h2 className={styles.cardName} data-testid="crm-card-name">
            {card.name}
          </h2>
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
        </article>
      )}
    </Modal>
  );
}
