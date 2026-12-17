import { useEffect, useRef, useState } from 'react';
import type { ChangeEvent, FormEvent } from 'react';

import { ApiError, createAnnouncement, listAnnouncements, updateAnnouncement } from '../api/client';
import type { PlatformAnnouncement } from '../api/client';
import { OperatorNav } from '../components/OperatorNav';
import { OperatorTopBar } from '../components/OperatorTopBar';
import { Screen } from '../components/Screen';

/** Размер страницы — столько же, сколько кабинет-API отдаёт по умолчанию. */
const PAGE_SIZE = 50;

const LOAD_ERROR = 'Не удалось загрузить объявления';

/** Состояние списка. */
type ListState =
  | { status: 'loading' }
  | { status: 'ready'; items: PlatformAnnouncement[]; total: number }
  | { status: 'error'; text: string };

/** Состояние формы создания. */
type FormState = { status: 'idle' } | { status: 'saving' } | { status: 'error'; text: string };

/** Поля формы создания. */
type AnnouncementForm = {
  title: string;
  text: string;
  published_at: string | null;
  expires_at: string | null;
};

/** Ошибка для экрана: `detail` сервера дословно, кроме сети. */
function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  return LOAD_ERROR;
}

/** `2026-12-16T12:00:00Z` → `16.12.2026 12:00` без пересчёта часового пояса. */
function formatDateTime(value: string | null): string {
  if (!value) return '—';
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value);
  if (!match) return value;
  return `${match[3]}.${match[2]}.${match[1]} ${match[4]}:${match[5]}`;
}

/** Период показа: `16.12.2026 12:00 — 19.12.2026 09:00`. */
function formatPeriod(item: PlatformAnnouncement): string {
  const start = formatDateTime(item.published_at);
  const end = formatDateTime(item.expires_at);
  if (start === '—' && end === '—') return '—';
  if (start === '—') return `— ${end}`;
  if (end === '—') return `${start} —`;
  return `${start} — ${end}`;
}

/** Состояние строки списка по правилам макета #414. */
function rowState(item: PlatformAnnouncement): {
  label: string;
  flag: 'on' | 'off';
  action: 'unpublish' | 'republish' | null;
} {
  const now = new Date();
  const expired = item.expires_at !== null && new Date(item.expires_at) <= now;
  if (expired) return { label: 'Срок истёк', flag: 'off', action: null };
  if (!item.is_active) return { label: 'Снято с публикации', flag: 'off', action: 'republish' };
  const published = item.published_at !== null && new Date(item.published_at) <= now;
  if (published) return { label: 'Опубликовано', flag: 'on', action: 'unpublish' };
  return { label: 'Запланировано', flag: 'off', action: 'unpublish' };
}

/** ISO-строка сервера → значение `<input type="datetime-local">`. */
function toDateTimeLocal(value: string | null): string | null {
  if (!value) return null;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return null;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Новое объявление: форма, предпросмотр и список. */
export function Announcements(): JSX.Element {
  const [listState, setListState] = useState<ListState>({ status: 'loading' });
  const [formState, setFormState] = useState<FormState>({ status: 'idle' });
  const [form, setForm] = useState<AnnouncementForm>({
    title: '',
    text: '',
    published_at: null,
    expires_at: null,
  });
  const requestId = useRef(0);

  useEffect(() => {
    const id = ++requestId.current;
    setListState({ status: 'loading' });
    listAnnouncements(PAGE_SIZE, 0).then(
      (page) => {
        if (requestId.current !== id) return;
        setListState({ status: 'ready', items: page.items, total: page.total });
      },
      (error: unknown) => {
        if (requestId.current !== id) return;
        setListState({ status: 'error', text: errorMessage(error) });
      },
    );
  }, []);

  async function reloadList(): Promise<void> {
    const id = ++requestId.current;
    setListState({ status: 'loading' });
    try {
      const page = await listAnnouncements(PAGE_SIZE, 0);
      if (requestId.current !== id) return;
      setListState({ status: 'ready', items: page.items, total: page.total });
    } catch (error: unknown) {
      if (requestId.current !== id) return;
      setListState({ status: 'error', text: errorMessage(error) });
    }
  }

  function handleTitleChange(event: ChangeEvent<HTMLInputElement>): void {
    setForm((current) => ({ ...current, title: event.target.value }));
  }

  function handleTextChange(event: ChangeEvent<HTMLTextAreaElement>): void {
    setForm((current) => ({ ...current, text: event.target.value }));
  }

  function handleStartsChange(event: ChangeEvent<HTMLInputElement>): void {
    setForm((current) => ({ ...current, published_at: event.target.value || null }));
  }

  function handleExpiresChange(event: ChangeEvent<HTMLInputElement>): void {
    setForm((current) => ({ ...current, expires_at: event.target.value || null }));
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setFormState({ status: 'saving' });
    try {
      await createAnnouncement({
        title: form.title,
        text: form.text,
        ...(form.published_at !== null ? { published_at: form.published_at } : {}),
        ...(form.expires_at !== null ? { expires_at: form.expires_at } : {}),
      });
      setFormState({ status: 'idle' });
      setForm({ title: '', text: '', published_at: null, expires_at: null });
      await reloadList();
    } catch (error: unknown) {
      setFormState({ status: 'error', text: errorMessage(error) });
    }
  }

  async function handleUnpublish(id: number): Promise<void> {
    try {
      await updateAnnouncement(id, { is_active: false });
      await reloadList();
    } catch (error: unknown) {
      setListState((current) =>
        current.status === 'ready' ? { status: 'error', text: errorMessage(error) } : current,
      );
    }
  }

  async function handleRepublish(id: number): Promise<void> {
    try {
      await updateAnnouncement(id, { is_active: true });
      await reloadList();
    } catch (error: unknown) {
      setListState((current) =>
        current.status === 'ready' ? { status: 'error', text: errorMessage(error) } : current,
      );
    }
  }

  const ready = listState.status === 'ready' ? listState : null;
  const publishedCount = ready ? ready.items.filter((item) => item.is_active).length : 0;

  return (
    <Screen nav={<OperatorNav />} right={<OperatorTopBar />}>
      <main className="screen__main">
        <div className="page page--list" data-testid="operator-announcements">
          <div className="page__head">
            <h1 className="page__title">Объявления</h1>
            {ready && (
              <p className="page__meta" data-testid="operator-announcements-count">
                {ready.total} объявлений · {publishedCount} опубликовано
              </p>
            )}
          </div>

          <section className="panel" aria-labelledby="new-announcement-title">
            <div className="panel__head">
              <h2 className="panel__title" id="new-announcement-title">
                Новое объявление
              </h2>
            </div>
            <form className="form form--panel" noValidate onSubmit={handleSubmit}>
              <div className="form__grid announce-form__grid">
                <div className="field field--wide">
                  <label className="field__label" htmlFor="ann-title">
                    Заголовок
                  </label>
                  <input
                    className="field__input"
                    id="ann-title"
                    type="text"
                    value={form.title}
                    onChange={handleTitleChange}
                    data-testid="operator-announcement-title-input"
                    aria-invalid={formState.status === 'error' ? true : undefined}
                    aria-describedby={formState.status === 'error' ? 'ann-title-msg' : undefined}
                  />
                  {formState.status === 'error' && (
                    <p
                      className="field__error"
                      id="ann-title-msg"
                      data-testid="operator-announcement-title-error"
                    >
                      {formState.text}
                    </p>
                  )}
                </div>
                <div className="field field--wide">
                  <label className="field__label" htmlFor="ann-text">
                    Текст объявления
                  </label>
                  <textarea
                    className="field__input"
                    id="ann-text"
                    rows={3}
                    value={form.text}
                    onChange={handleTextChange}
                    data-testid="operator-announcement-text-input"
                    aria-invalid={formState.status === 'error' ? true : undefined}
                    aria-describedby={formState.status === 'error' ? 'ann-text-msg' : undefined}
                  />
                  <p className="field__hint">
                    Обычный текст: переносы строк сохраняются, разметка и ссылки не поддерживаются.
                  </p>
                  {formState.status === 'error' && (
                    <p
                      className="field__error"
                      id="ann-text-msg"
                      data-testid="operator-announcement-text-error"
                    >
                      {formState.text}
                    </p>
                  )}
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="ann-starts">
                    Начало показа
                  </label>
                  <input
                    className="field__input"
                    id="ann-starts"
                    type="datetime-local"
                    value={toDateTimeLocal(form.published_at) ?? ''}
                    onChange={handleStartsChange}
                    data-testid="operator-announcement-starts-input"
                  />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="ann-expires">
                    Конец показа
                  </label>
                  <input
                    className="field__input"
                    id="ann-expires"
                    type="datetime-local"
                    value={toDateTimeLocal(form.expires_at) ?? ''}
                    onChange={handleExpiresChange}
                    data-testid="operator-announcement-expires-input"
                    aria-invalid={formState.status === 'error' ? true : undefined}
                    aria-describedby={formState.status === 'error' ? 'ann-expires-msg' : undefined}
                  />
                  <p className="field__hint" id="ann-expires-hint">
                    После этого времени объявление исчезнет у всех, кто его не закрыл.
                  </p>
                  {formState.status === 'error' && (
                    <p
                      className="field__error"
                      id="ann-expires-msg"
                      data-testid="operator-announcement-expires-error"
                    >
                      {formState.text}
                    </p>
                  )}
                </div>
              </div>
              <div className="form__actions">
                <button
                  className="btn btn--primary"
                  type="submit"
                  disabled={formState.status === 'saving'}
                  aria-busy={formState.status === 'saving' ? true : undefined}
                  data-testid="operator-announcement-publish"
                >
                  {formState.status === 'saving' ? 'Публикуем…' : 'Опубликовать'}
                </button>
                {formState.status === 'error' && (
                  <p
                    className="alert alert--error"
                    role="alert"
                    data-testid="operator-announcement-form-error"
                  >
                    {formState.text}
                  </p>
                )}
              </div>
            </form>

            <div className="announce-preview" data-testid="operator-announcement-preview">
              <div className="announce-preview__head">
                <h3 className="announce-preview__title">Предпросмотр у пользователя</h3>
                <p className="announce-preview__note">
                  Так объявление увидят в кабинете; кнопка в предпросмотре неактивна.
                </p>
              </div>
              <div className="announce-preview__canvas">
                {(form.title === '' || form.text === '') && (
                  <div className="announce-preview__empty">
                    Заполните заголовок и текст — здесь появится объявление в том виде, в каком его
                    увидят пользователи.
                  </div>
                )}
                {form.title !== '' && form.text !== '' && (
                  <article
                    className="platform-announcement"
                    aria-labelledby="preview-announcement-title"
                  >
                    <span className="platform-announcement__icon" aria-hidden="true">
                      <svg viewBox="0 0 24 24">
                        <circle cx="12" cy="12" r="9" />
                        <path d="M12 11v6M12 7h.01" />
                      </svg>
                    </span>
                    <div className="platform-announcement__body">
                      <h2 className="platform-announcement__title" id="preview-announcement-title">
                        {form.title}
                      </h2>
                      <p className="platform-announcement__text">{form.text}</p>
                    </div>
                    <button
                      className="btn btn--ghost btn--compact platform-announcement__close"
                      type="button"
                      disabled
                      data-testid="platform-announcement-close"
                    >
                      Закрыть
                    </button>
                  </article>
                )}
              </div>
            </div>
          </section>

          {listState.status === 'loading' && (
            <div className="state" role="status" data-testid="operator-announcements-loading">
              <span className="spinner" aria-hidden="true" />
              Загружаем объявления…
            </div>
          )}

          {listState.status === 'error' && (
            <div className="states-retry-line">
              <p
                className="alert alert--error"
                role="alert"
                data-testid="operator-announcements-error"
              >
                {listState.text}
              </p>
              <button
                className="btn btn--ghost btn--compact"
                type="button"
                onClick={reloadList}
                data-testid="operator-announcements-retry"
              >
                Повторить
              </button>
            </div>
          )}

          {ready && ready.items.length === 0 && listState.status === 'ready' && (
            <div className="empty" data-testid="operator-announcements-empty">
              <span className="empty__icon" aria-hidden="true">
                <svg
                  width="26"
                  height="26"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M4 7h16v12H4zM8 7V5h8v2M9 12h6M9 16h4" />
                </svg>
              </span>
              <h2>Объявлений пока нет</h2>
              <p>
                Опубликуйте первое объявление в форме выше — оно появится у пользователей в кабинете
                и в этом списке.
              </p>
            </div>
          )}

          {ready && ready.items.length > 0 && (
            <div className="list" data-testid="operator-announcements-list">
              <table className="list__table announce-table">
                <caption className="visually-hidden">
                  Объявления платформы: заголовок и текст, период показа, состояние, действие
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Объявление</th>
                    <th scope="col">Показ</th>
                    <th scope="col">Состояние</th>
                    <th scope="col">
                      <span className="visually-hidden">Действие</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {ready.items.map((item) => {
                    const state = rowState(item);
                    return (
                      <tr key={item.id} data-testid="operator-announcement-row">
                        <td className="announce__title-cell">
                          <p
                            className="announce__title"
                            data-testid="operator-announcement-row-title"
                          >
                            {item.title}
                          </p>
                          <p
                            className="announce__text"
                            data-testid="operator-announcement-row-text"
                          >
                            {item.text}
                          </p>
                        </td>
                        <td className="announce__period-cell">
                          <span className="cell__label">Показ:</span>
                          <span
                            className="announce__period"
                            data-testid="operator-announcement-row-period"
                          >
                            {formatPeriod(item)}
                          </span>
                        </td>
                        <td className="announce__state-cell">
                          <span
                            className={`flag ${state.flag === 'off' ? 'flag--off' : ''}`}
                            data-testid="operator-announcement-row-state"
                          >
                            <span className="flag__dot" aria-hidden="true" />
                            {state.label}
                          </span>
                        </td>
                        <td className="announce__action-cell list__action">
                          {state.action === 'unpublish' && (
                            <button
                              className="btn btn--ghost btn--compact"
                              type="button"
                              onClick={() => handleUnpublish(item.id)}
                              data-testid="operator-announcement-unpublish"
                            >
                              Снять с публикации
                            </button>
                          )}
                          {state.action === 'republish' && (
                            <button
                              className="btn btn--ghost btn--compact"
                              type="button"
                              onClick={() => handleRepublish(item.id)}
                              data-testid="operator-announcement-republish"
                            >
                              Опубликовать
                            </button>
                          )}
                          {state.action === null && (
                            <span className="none" aria-label="Действий нет">
                              —
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </main>
    </Screen>
  );
}
