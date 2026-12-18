import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError, listPersonnelDuplicates, mergePersonnelDuplicates } from '../api/client';
import type {
  PersonnelDuplicateCard,
  PersonnelDuplicateGroup,
  PersonnelDuplicatesResponse,
} from '../api/client';
import { OperatorNav } from '../components/OperatorNav';
import { OperatorTopBar } from '../components/OperatorTopBar';
import { Screen } from '../components/Screen';

/** Текст для сети и неожиданного отказа: `detail` сервера важнее общего текста. */
const LOAD_ERROR = 'Не удалось загрузить дубли';
const MERGE_ERROR = 'Не удалось объединить дубли';

type Tab = 'number' | 'name';

type LoadState =
  | { status: 'loading' }
  | { status: 'ready'; data: PersonnelDuplicatesResponse }
  | { status: 'error'; text: string };

interface MergeError {
  group: string;
  text: string;
}

const SOURCE_LABELS: ReadonlyArray<{
  key: keyof PersonnelDuplicateCard['sources'];
  label: string;
}> = [
  { key: 'residents', label: 'Жильцы' },
  { key: 'inflow', label: 'Приток' },
  { key: 'outflow', label: 'Отток' },
  { key: 'archive', label: 'Архив' },
  { key: 'custom', label: 'Произвольные' },
  { key: 'payments', label: 'Выплаты' },
];

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

function identityLabel(status: PersonnelDuplicateCard['identity_status']): string {
  return status === 'confirmed' ? 'подтверждён' : 'на проверке';
}

/**
 * Раздел «Дубли персонала» операторки (#423).
 *
 * Данные приходят из кабинета-API (`GET /api/personnel-duplicates`), тот читает
 * их в основном API по сервисному токену. Группы не смешивают организации;
 * фильтра по организациям в интерфейсе нет. В группе можно выбрать ровно одну
 * карточку для сохранения, «ОК» отправляет слияние remainder в неё.
 *
 * Состояния: загрузка, пусто («Дублей нет»), ошибка загрузки с «Повторить»,
 * заполненные вкладки, отправка (чекбоксы и кнопка неактивны), ошибка слияния
 * под группой и уведомление «Объединено карточек: N» после успеха.
 */
export function PersonnelDuplicates(): JSX.Element {
  const [tab, setTab] = useState<Tab>('number');
  const [state, setState] = useState<LoadState>({ status: 'loading' });
  const [selected, setSelected] = useState<Record<string, string | undefined>>({});
  const [sending, setSending] = useState<string | null>(null);
  const [mergeError, setMergeError] = useState<MergeError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const requestId = useRef(0);

  const load = useCallback(async (): Promise<void> => {
    const id = ++requestId.current;
    setState({ status: 'loading' });
    setMergeError(null);
    setSelected({});
    try {
      const data = await listPersonnelDuplicates();
      if (requestId.current !== id) return;
      setState({ status: 'ready', data });
    } catch (error: unknown) {
      if (requestId.current !== id) return;
      setState({ status: 'error', text: errorMessage(error, LOAD_ERROR) });
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function selectKey(kind: Tab, group: PersonnelDuplicateGroup): string {
    return `${kind}:${group.key}`;
  }

  function handleToggle(kind: Tab, group: PersonnelDuplicateGroup, cardId: string): void {
    const key = selectKey(kind, group);
    if (sending !== null) return;
    setSelected((current) => ({
      ...current,
      [key]: current[key] === cardId ? undefined : cardId,
    }));
    if (mergeError?.group === key) {
      setMergeError(null);
    }
  }

  async function handleMerge(kind: Tab, group: PersonnelDuplicateGroup): Promise<void> {
    const key = selectKey(kind, group);
    const keepId = selected[key];
    if (!keepId || sending !== null || !group.cards.some((card) => card.id === keepId)) {
      return;
    }
    const removeIds = group.cards.filter((card) => card.id !== keepId).map((card) => card.id);
    if (removeIds.length === 0) return;

    setSending(key);
    setMergeError(null);
    try {
      const result = await mergePersonnelDuplicates({ keep_id: keepId, remove_ids: removeIds });
      setSelected((current) => ({ ...current, [key]: undefined }));
      setNotice(`Объединено карточек: ${result.removed_ids.length + 1}`);
      await load();
    } catch (error: unknown) {
      setMergeError({ group: key, text: errorMessage(error, MERGE_ERROR) });
    } finally {
      setSending(null);
    }
  }

  const ready = state.status === 'ready' ? state.data : null;
  const groups = ready === null ? [] : tab === 'number' ? ready.by_number : ready.by_name;
  const totalGroups = ready === null ? 0 : ready.by_number.length + ready.by_name.length;
  const numberCount = ready === null ? '—' : String(ready.by_number.length);
  const nameCount = ready === null ? '—' : String(ready.by_name.length);

  return (
    <Screen nav={<OperatorNav />} right={<OperatorTopBar />}>
      <main className="screen__main">
        <div className="page page--duplicates" data-testid="personnel-duplicates-page">
          <div className="page__head">
            <h1 className="page__title">Дубли персонала</h1>
          </div>

          <div className="tabs" role="tablist" aria-label="Выбор дублей">
            <button
              className="tab"
              type="button"
              role="tab"
              aria-selected={tab === 'number'}
              aria-current={tab === 'number' ? 'page' : undefined}
              onClick={() => setTab('number')}
              data-testid="duplicates-tab-number"
            >
              По табельному номеру <span className="tab__count">{numberCount}</span>
            </button>
            <button
              className="tab"
              type="button"
              role="tab"
              aria-selected={tab === 'name'}
              aria-current={tab === 'name' ? 'page' : undefined}
              onClick={() => setTab('name')}
              data-testid="duplicates-tab-name"
            >
              По ФИО <span className="tab__count">{nameCount}</span>
            </button>
          </div>

          {notice !== null && (
            <div
              className="merge-ok"
              role="status"
              aria-live="polite"
              data-testid="duplicates-success"
            >
              <span className="merge-ok__dot" aria-hidden="true" />
              {notice}
            </div>
          )}

          {state.status === 'loading' && (
            <div className="state" role="status" aria-live="polite">
              <span className="spinner" aria-hidden="true" />
              Загружаем дубли…
            </div>
          )}

          {state.status === 'error' && (
            <div className="alert-line">
              <p className="alert alert--error" role="alert" data-testid="duplicates-error">
                {state.text}
              </p>
              <button
                className="btn btn--ghost"
                type="button"
                onClick={() => void load()}
                data-testid="duplicates-status"
              >
                Повторить
              </button>
            </div>
          )}

          {state.status === 'ready' && totalGroups === 0 && (
            <div className="empty" data-testid="duplicates-empty">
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
                  <circle cx="12" cy="10" r="4" />
                  <path d="M7 18h10M12 18v-4" />
                </svg>
              </span>
              <h2>Дублей нет</h2>
              <p>
                Карточек с одинаковым табельным номером или ФИО не найдено. Здесь появятся группы,
                когда в организации появятся дубли.
              </p>
            </div>
          )}

          {state.status === 'ready' && totalGroups > 0 && groups.length === 0 && (
            <div className="empty empty--compact" data-testid="duplicates-empty">
              <h2>Дублей нет</h2>
              <p>В этой выборке дублей нет.</p>
            </div>
          )}

          {state.status === 'ready' &&
            groups.map((group) => {
              const key = selectKey(tab, group);
              const rawSelectedId = selected[key];
              const selectedId = group.cards.some((card) => card.id === rawSelectedId)
                ? rawSelectedId
                : undefined;
              const isSending = sending === key;
              const groupError = mergeError?.group === key ? mergeError.text : null;
              return (
                <section
                  className="duplicates-group"
                  data-testid={`duplicates-group-${group.key}`}
                  data-duplicates-status={isSending ? 'sending' : undefined}
                  key={`${tab}:${group.organization_id}:${group.key}`}
                >
                  <div className="duplicates-group__head">
                    <div className="duplicates-group__main">
                      <h2 className="duplicates-group__title">{group.value}</h2>
                      <p className="duplicates-group__meta">
                        {group.cards.length} карточек ·{' '}
                        {tab === 'number' ? 'табельный номер' : 'ФИО'}
                      </p>
                    </div>
                    <div className="duplicates-group__actions">
                      <button
                        className="btn btn--primary"
                        type="button"
                        disabled={!selectedId || sending !== null}
                        aria-busy={isSending ? true : undefined}
                        onClick={() => void handleMerge(tab, group)}
                        data-testid={`duplicates-merge-${group.key}`}
                      >
                        ОК
                      </button>
                    </div>
                  </div>

                  <div className="duplicates-group__cards">
                    {group.cards.map((card) => {
                      const isSelected = selectedId === card.id;
                      return (
                        <label
                          className="duplicates-card"
                          data-testid={`duplicates-card-${card.id}`}
                          key={card.id}
                        >
                          <input
                            type="checkbox"
                            className="duplicates-card__keep"
                            checked={isSelected}
                            disabled={sending !== null}
                            aria-label={`Выбрать карточку ${
                              card.full_name ?? card.id
                            } для сохранения`}
                            onChange={() => handleToggle(tab, group, card.id)}
                            data-testid={`duplicates-keep-${card.id}`}
                          />
                          <div className="duplicates-card__body">
                            <p className="duplicates-card__name">
                              {card.full_name ?? 'ФИО не указано'}
                            </p>
                            <p className="duplicates-card__ids">
                              <span
                                className={
                                  card.personnel_number === null
                                    ? 'duplicates-card__number duplicates-card__number--missing'
                                    : 'duplicates-card__number'
                                }
                              >
                                Т·н в карточке:{' '}
                                {card.personnel_number === null
                                  ? 'не указан'
                                  : card.personnel_number}
                              </span>
                            </p>
                            <p className="duplicates-card__aliases">
                              Алиасы Т·н:{' '}
                              {card.alias_numbers.length > 0 ? card.alias_numbers.join(', ') : '—'}
                            </p>
                            <p
                              className={
                                card.phone === null
                                  ? 'duplicates-card__phone duplicates-card__phone--missing'
                                  : 'duplicates-card__phone'
                              }
                            >
                              {card.phone ?? 'Телефон не указан'}
                            </p>
                            <p className="duplicates-card__meta">
                              Статус проверки: {identityLabel(card.identity_status)}
                            </p>
                          </div>
                          <div className="duplicates-card__aside">
                            <div className="sources">
                              {SOURCE_LABELS.map(({ key: sourceKey, label }) => (
                                <span className="source" key={sourceKey}>
                                  {label}{' '}
                                  <span className="source__value">{card.sources[sourceKey]}</span>
                                </span>
                              ))}
                            </div>
                            {card.is_archived && (
                              <span className="badge badge--archive">Архив</span>
                            )}
                          </div>
                        </label>
                      );
                    })}
                  </div>

                  {groupError !== null && (
                    <p className="alert alert--error" role="alert" data-testid="duplicates-error">
                      {groupError}
                    </p>
                  )}
                </section>
              );
            })}
        </div>
      </main>
    </Screen>
  );
}
