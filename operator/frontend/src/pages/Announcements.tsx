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
const TITLE_REQUIRED = 'Укажите заголовок';
const TEXT_REQUIRED = 'Напишите текст объявления';
const PERIOD_INVALID = 'Конец показа должен быть позже начала';

/** Состояние списка. */
type ListState =
  | { status: 'loading' }
  | { status: 'ready'; items: PlatformAnnouncement[]; total: number }
  | { status: 'error'; text: string };

/** Состояние формы создания. */
type FormState = { status: 'idle' } | { status: 'saving' } | { status: 'error'; text: string };

/** Ошибки полей формы: показываются под своим полем, без запроса на сервер. */
type FieldErrors = { title?: string; text?: string; expires?: string };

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
  const published = item.published_at === null || new Date(item.published_at) <= now;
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

/** Значение `<input type="datetime-local">` (местное время) → ISO UTC для сервера. */
function toIso(value: string | null): string | undefined {
  if (!value) return undefined;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return undefined;
  return d.toISOString();
}

/** Новое объявление: форма, предпросмотр и список. */
export function Announcements(): JSX.Element {
  const [listState, setListState] = useState<ListState>({ status: 'loading' });
  const [formState, setFormState] = useState<FormState>({ status: 'idle' });
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState<number | null>(null);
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
    setFieldErrors((current) => ({ ...current, title: undefined }));
  }

  function handleTextChange(event: ChangeEvent<HTMLTextAreaElement>): void {
    setForm((current) => ({ ...current, text: event.target.value }));
    setFieldErrors((current) => ({ ...current, text: undefined }));
  }

  function handleStartsChange(event: ChangeEvent<HTMLInputElement>): void {
    setForm((current) => ({ ...current, published_at: event.target.value || null }));
    setFieldErrors((current) => ({ ...current, expires: undefined }));
  }

  function handleExpiresChange(event: ChangeEvent<HTMLInputElement>): void {
    setForm((current) => ({ ...current, expires_at: event.target.value || null }));
    setFieldErrors((current) => ({ ...current, expires: undefined }));
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();

    const nextErrors: FieldErrors = {};
    if (form.title.trim() === '') nextErrors.title = TITLE_REQUIRED;
    if (form.text.trim() === '') nextErrors.text = TEXT_REQUIRED;
    if (form.published_at !== null && form.expires_at !== null) {
      if (new Date(form.expires_at).getTime() <= new Date(form.published_at).getTime()) {
        nextErrors.expires = PERIOD_INVALID;
      }
    }
    if (Object.keys(nextErrors).length > 0) {
      setFieldErrors(nextErrors);
      setFormState({ status: 'idle' });
      return;
    }

    setFieldErrors({});
    setFormState({ status: 'saving' });
    const publishedAt = toIso(form.published_at);
    const expiresAt = toIso(form.expires_at);
    try {
      await createAnnouncement({
        title: form.title.trim(),
        text: form.text,
        ...(publishedAt !== undefined ? { published_at: publishedAt } : {}),
        ...(expiresAt !== undefined ? { expires_at: expiresAt } : {}),
      });
      setFormState({ status: 'idle' });
      setForm({ title: '', text: '', published_at: null, expires_at: null });
      await reloadList();
    } catch (error: unknown) {
      setFormState({ status: 'error', text: errorMessage(error) });
    }
  }

  async function changePublication(id: number, active: boolean): Promise<void> {
    if (actionBusy !== null) return;
    setActionError(null);
    setActionBusy(id);
    try {
      await updateAnnouncement(id, { is_active: active });
      await reloadList();
    } catch (error: unknown) {
      setActionError(errorMessage(error));
    } finally {
      setActionBusy(null);
    }
  }

  const ready = listState.status === 'ready' ? listState : null;
  const publishedCount = ready
    ? ready.items.filter((item) => rowState(item).label === 'Опубликовано').length
    : 0;
  const showPreview = form.title.trim() !== '' && form.text.trim() !== '';

  return (
    <Screen nav={<OperatorNav />} right={<OperatorTopBar />}>
      <main className="screen__main">
        <div className="page page--list page--announcements" data-testid="operator-announcements">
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
                    aria-invalid={fieldErrors.title !== undefined ? true : undefined}
                    aria-describedby={fieldErrors.title !== undefined ? 'ann-title-msg' : undefined}
                  />
                  {fieldErrors.title !== undefined && (
                    <p
                      className="field__error"
                      id="ann-title-msg"
                      data-testid="operator-announcement-title-error"
                    >
                      {fieldErrors.title}
                    </p>
                  )}
                </div>
                <div className="field field--wide">
                  <label className="field__label" htmlFor="ann-text">
                    Текст объявления
                  </label>
                  <textarea
                    className="field__input field__input--area"
                    id="ann-text"
                    rows={3}
                    value={form.text}
                    onChange={handleTextChange}
                    data-testid="operator-announcement-text-input"
                    aria-invalid={fieldErrors.text !== undefined ? true : undefined}
                    aria-describedby={fieldErrors.text !== undefined ? 'ann-text-msg' : undefined}
                  />
                  <p className="field__hint">
                    Обычный текст: переносы строк сохраняются, разметка и ссылки не поддерживаются.
                  </p>
                  {fieldErrors.text !== undefined && (
                    <p
                      className="field__error"
                      id="ann-text-msg"
                      data-testid="operator-announcement-text-error"
                    >
                      {fieldErrors.text}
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
                    aria-invalid={fieldErrors.expires !== undefined ? true : undefined}
                    aria-describedby={
                      fieldErrors.expires !== undefined ? 'ann-expires-msg' : 'ann-expires-hint'
                    }
                  />
                  <p className="field__hint" id="ann-expires-hint">
                    После этого времени объявление исчезнет у всех, кто его не закрыл.
                  </p>
                  {fieldErrors.expires !== undefined && (
                    <p
                      className="field__error"
                      id="ann-expires-msg"
                      data-testid="operator-announcement-expires-error"
                    >
                      {fieldErrors.expires}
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
                {!showPreview && (
                  <div className="announce-preview__empty">
                    Заполните заголовок и текст — здесь появится объявление в том виде, в каком его
                    увидят пользователи.
                  </div>
                )}
                {showPreview && (
                  <article
                    className="platform-announcement"
                    aria-labelledby="preview-announcement-title"
                    data-testid="platform-announcement"
                  >
                    <span className="platform-announcement__icon" aria-hidden="true">
                      <svg
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <circle cx="12" cy="12" r="9" />
                        <path d="M12 11v6M12 7h.01" />
                      </svg>
                    </span>
                    <div className="platform-announcement__body">
                      <h2
                        className="platform-announcement__title"
                        id="preview-announcement-title"
                        data-testid="platform-announcement-title"
                      >
                        {form.title}
                      </h2>
                      <p
                        className="platform-announcement__text"
                        data-testid="platform-announcement-text"
                      >
                        {form.text}
                      </p>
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

          {actionError !== null && (
            <p
              className="alert alert--error"
              role="alert"
              data-testid="operator-announcement-error"
            >
              {actionError}
            </p>
          )}

          {listState.status === 'loading' && (
            <div className="state" role="status" data-testid="operator-announcements-loading">
              <span className="spinner" aria-hidden="true" />
              Загружаем объявления…
            </div>
          )}

          {listState.status === 'error' && (
            <div className="alert-line">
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
                onClick={() => void reloadList()}
                data-testid="operator-announcements-retry"
              >
                Повторить
              </button>
            </div>
          )}

          {ready && ready.items.length === 0 && (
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
                    const busy = actionBusy === item.id;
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
                              disabled={busy}
                              aria-busy={busy ? true : undefined}
                              onClick={() => void changePublication(item.id, false)}
                              data-testid="operator-announcement-unpublish"
                            >
                              Снять с публикации
                            </button>
                          )}
                          {state.action === 'republish' && (
                            <button
                              className="btn btn--ghost btn--compact"
                              type="button"
                              disabled={busy}
                              aria-busy={busy ? true : undefined}
                              onClick={() => void changePublication(item.id, true)}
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
