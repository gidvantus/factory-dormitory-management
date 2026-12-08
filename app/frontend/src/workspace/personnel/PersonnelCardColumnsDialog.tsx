import { useEffect, useMemo, useState } from 'react';
import { personnelCardColumnsApi } from '../../api/personnelCardColumns';
import type {
  CardColumn,
  CardColumnFields,
  CardColumnMapping,
  CardField,
  CardSourceDormitory,
  CardSourceTable,
} from '../../api/personnelCardColumns';
import { ModalCancelButton } from '../../components/Modal';
import { message } from './helpers';
import styles from './PersonnelCardColumnsDialog.module.css';
import personnelStyles from './Personnel.module.css';

const fields = [
  ['full_name', 'ФИО'],
  ['personnel_number', 'Табельный номер'],
  ['phone', 'Телефон'],
] as const;
const pageSize = 12;

type Drafts = Record<string, CardColumnMapping>;
type ManualFields = Partial<Record<CardField, true>>;
type Suggested = { column?: CardColumn; warning?: string; hint?: string };

function normalizedName(name: string): string {
  return name.trim().replace(/\s+/g, ' ').toLocaleLowerCase('ru');
}

function sourceKey(table: CardSourceTable): string {
  return table.key.startsWith('custom_') ? 'name:' + normalizedName(table.name) : table.key;
}

function mappingKey(dormitoryId: number, tableKey: string): string {
  return dormitoryId + ':' + tableKey;
}

function compatible(field: CardField, column: CardColumn): boolean {
  return column.kind === 'text' || field !== 'full_name';
}

function suggestions(
  table: CardSourceTable,
  current: CardColumnFields,
  names: Partial<Record<CardField, string>>,
  replaceExisting: boolean,
  manual?: ManualFields,
): Partial<Record<CardField, Suggested>> {
  const result: Partial<Record<CardField, Suggested>> = {};
  const ready: Partial<Record<CardField, CardColumn>> = {};
  for (const [field] of fields) {
    const alternatives = (names[field] ?? '').split('|').map(normalizedName).filter(Boolean);
    if (!alternatives.length) continue;
    if (!replaceExisting && (current[field] !== undefined || manual?.[field])) {
      result[field] = {
        hint: manual?.[field] ? 'Ручной выбор сохранится' : 'Текущее назначение сохранится',
      };
      continue;
    }
    const matches = table.columns.filter(
      (column) => compatible(field, column) && alternatives.includes(normalizedName(column.name)),
    );
    if (matches.length === 0) result[field] = { warning: 'Столбец не найден' };
    else if (matches.length > 1)
      result[field] = { warning: 'Несколько совпадений. Выберите столбец.' };
    else if (current[field] === matches[0].id) result[field] = { hint: 'Столбец уже назначен' };
    else ready[field] = matches[0];
  }
  for (const [field] of fields) {
    const column = ready[field];
    if (!column) continue;
    const used = fields.some(
      ([other]) =>
        other !== field && (current[other] === column.id || ready[other]?.id === column.id),
    );
    result[field] = used ? { warning: 'Столбец выбран для другого поля' } : { column };
  }
  return result;
}

function updateDraft(
  next: Drafts,
  dormitoryId: number,
  table: CardSourceTable,
  values: CardColumnFields,
): void {
  const key = mappingKey(dormitoryId, table.key);
  if (fields.every(([field]) => values[field] === table.fields[field])) delete next[key];
  else next[key] = { dormitory_id: dormitoryId, table_key: table.key, fields: values };
}

export function PersonnelCardColumnsSettings({
  initialDormitory,
  onSaved,
  onStateChange,
}: {
  initialDormitory: number | null;
  onSaved: () => void;
  onStateChange: (state: { dirty: boolean; busy: boolean }) => void;
}): JSX.Element {
  const [catalog, setCatalog] = useState<CardSourceDormitory[] | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [scope, setScope] = useState<'all' | 'selected'>(initialDormitory ? 'selected' : 'all');
  const [selected, setSelected] = useState<number[]>(initialDormitory ? [initialDormitory] : []);
  const [source, setSource] = useState('');
  const [names, setNames] = useState<Partial<Record<CardField, string>>>({});
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [drafts, setDrafts] = useState<Drafts>({});
  const [manual, setManual] = useState<Record<string, ManualFields>>({});
  const [page, setPage] = useState(0);
  const [loadingError, setLoadingError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [updated, setUpdated] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void personnelCardColumnsApi
      .load(controller.signal)
      .then(({ dormitories }) => {
        if (controller.signal.aborted) return;
        setCatalog(dormitories);
        const tables = dormitories.flatMap((dormitory) => dormitory.tables);
        const initialSource = tables.find((table) => table.key === 'inflow') ?? tables[0];
        setSource(initialSource ? sourceKey(initialSource) : '');
        if (initialDormitory && !dormitories.some(({ id }) => id === initialDormitory))
          setScope('all');
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) setLoadingError(message(caught));
      });
    return () => controller.abort();
  }, [attempt, initialDormitory]);

  const sources = useMemo(() => {
    const options = new Map<string, string>();
    for (const dormitory of catalog ?? [])
      for (const table of dormitory.tables) options.set(sourceKey(table), table.name);
    return [...options];
  }, [catalog]);
  const rows = useMemo(
    () =>
      (catalog ?? [])
        .filter((dormitory) => scope === 'all' || selected.includes(dormitory.id))
        .map((dormitory) => {
          const candidates = dormitory.tables.filter((table) => sourceKey(table) === source);
          const selectedKey = overrides[mappingKey(dormitory.id, source)];
          const table =
            candidates.length === 1
              ? candidates[0]
              : candidates.find(({ key }) => key === selectedKey);
          const key = table && mappingKey(dormitory.id, table.key);
          const values = (key && drafts[key]?.fields) || table?.fields || {};
          const proposed =
            table && key ? suggestions(table, values, names, replaceExisting, manual[key]) : {};
          return { dormitory, candidates, table, values, proposed };
        }),
    [catalog, drafts, manual, names, overrides, replaceExisting, scope, selected, source],
  );
  const changes = Object.values(drafts);
  const dirty = changes.length > 0;
  useEffect(() => onStateChange({ dirty, busy }), [dirty, busy, onStateChange]);
  const pages = Math.ceil(rows.length / pageSize);
  const activePage = Math.max(0, Math.min(page, pages - 1));
  const visible = rows.slice(activePage * pageSize, (activePage + 1) * pageSize);
  const matches = rows.reduce(
    (count, row) =>
      count + fields.filter(([field]) => row.proposed[field]?.column !== undefined).length,
    0,
  );
  const hasNames = Object.values(names).some((name) => name.trim());

  function applyMatches(): void {
    setUpdated(null);
    setDrafts((previous) => {
      const next = { ...previous };
      for (const { dormitory, table, values, proposed } of rows) {
        if (!table) continue;
        const picked = { ...values };
        for (const [field] of fields) {
          const column = proposed[field]?.column;
          if (column) picked[field] = column.id;
        }
        updateDraft(next, dormitory.id, table, picked);
      }
      return next;
    });
  }

  async function save(): Promise<void> {
    if (!catalog || !changes.length || busy) return;
    setBusy(true);
    setSaveError('');
    setUpdated(null);
    try {
      const result = await personnelCardColumnsApi.save(changes);
      setCatalog(
        catalog.map((dormitory) => ({
          ...dormitory,
          tables: dormitory.tables.map((table) => ({
            ...table,
            fields: drafts[mappingKey(dormitory.id, table.key)]?.fields ?? table.fields,
          })),
        })),
      );
      setDrafts({});
      setManual({});
      setReplaceExisting(false);
      setUpdated(result.updated_cards);
      onSaved();
    } catch (caught) {
      setSaveError(message(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {loadingError && (
        <p role="alert" className={personnelStyles.error}>
          {loadingError}{' '}
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setLoadingError('');
              setAttempt((value) => value + 1);
            }}
          >
            Повторить
          </button>
        </p>
      )}
      {!catalog && !loadingError && <p role="status">Загружаем таблицы и столбцы…</p>}
      {catalog && !sources.length && <p>Нет доступных таблиц с данными сотрудников.</p>}
      {!!catalog && sources.length > 0 && (
        <fieldset className={`${personnelStyles.form} ${styles.body}`} disabled={busy}>
          <div className={styles.filters}>
            <label>
              Таблица-источник
              <select
                value={source}
                onChange={(event) => {
                  setSource(event.target.value);
                  setNames({});
                  setReplaceExisting(false);
                  setPage(0);
                }}
              >
                {sources.map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Область применения
              <select
                value={scope}
                onChange={(event) => {
                  setScope(event.target.value === 'all' ? 'all' : 'selected');
                  setPage(0);
                }}
              >
                <option value="all">Все общежития</option>
                <option value="selected">Выбранные общежития</option>
              </select>
            </label>
          </div>
          {scope === 'selected' && (
            <fieldset className={styles.dormitoryPicker}>
              <legend>Общежития</legend>
              {catalog.map((dormitory) => (
                <label key={dormitory.id}>
                  <input
                    type="checkbox"
                    checked={selected.includes(dormitory.id)}
                    onChange={(event) => {
                      setSelected(
                        event.target.checked
                          ? [...selected, dormitory.id]
                          : selected.filter((id) => id !== dormitory.id),
                      );
                      setPage(0);
                    }}
                  />
                  {dormitory.name}
                  {dormitory.client_name && ` (${dormitory.client_name})`}
                </label>
              ))}
            </fieldset>
          )}
          <section className={styles.names} aria-labelledby="card-column-alternatives">
            <h4 id="card-column-alternatives">Подбор по названиям столбцов</h4>
            <p className={personnelStyles.hint}>
              Укажите точные названия через знак |, чтобы найти подходящие столбцы сразу в
              нескольких общежитиях.
            </p>
            <div className={styles.fieldGrid}>
              {fields.map(([field, label]) => (
                <label key={field}>
                  {label}
                  <input
                    value={names[field] ?? ''}
                    placeholder={field === 'personnel_number' ? 'Т/Н | Табельный номер' : undefined}
                    onChange={(event) => setNames({ ...names, [field]: event.target.value })}
                  />
                </label>
              ))}
            </div>
            {hasNames && (
              <>
                <div className={personnelStyles.actions}>
                  <label className={personnelStyles.radio}>
                    <input
                      type="checkbox"
                      checked={replaceExisting}
                      onChange={(event) => setReplaceExisting(event.target.checked)}
                    />
                    Заменять существующие назначения
                  </label>
                </div>
                <div className={personnelStyles.actions}>
                  <button
                    type="button"
                    className="btn btn--outline btn--compact"
                    disabled={!matches}
                    onClick={applyMatches}
                  >
                    Применить совпадения
                  </button>
                  <span role="status">Доступно к применению: {matches}</span>
                </div>
              </>
            )}
          </section>
          {rows.length ? (
            <section aria-labelledby="card-column-preview" className={styles.preview}>
              <h4 id="card-column-preview">Предпросмотр по общежитиям</h4>
              {visible.map(({ dormitory, table, candidates, values, proposed }) => (
                <article key={dormitory.id} className={styles.card}>
                  <h5>
                    {dormitory.name}
                    {dormitory.client_name && ` (${dormitory.client_name})`}
                  </h5>
                  {candidates.length > 1 && (
                    <label>
                      Найдено несколько таблиц. Выберите нужную.
                      <select
                        value={table?.key ?? ''}
                        onChange={(event) =>
                          setOverrides({
                            ...overrides,
                            [mappingKey(dormitory.id, source)]: event.target.value,
                          })
                        }
                      >
                        <option value="">Выберите таблицу</option>
                        {candidates.map((item) => (
                          <option key={item.key} value={item.key}>
                            {item.name} ·{' '}
                            {item.columns
                              .slice(0, 3)
                              .map(({ name }) => name)
                              .join(', ') || 'Нет доступных столбцов'}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  {!candidates.length && (
                    <p className={personnelStyles.hint}>Таблица не найдена.</p>
                  )}
                  {table && (
                    <div className={styles.fieldGrid}>
                      {fields.map(([field, label]) => {
                        const columns = table.columns.filter((column) => compatible(field, column));
                        const current = values[field];
                        const proposal = proposed[field];
                        return (
                          <label key={field}>
                            {label}
                            <select
                              aria-label={`${label} для «${dormitory.name}»`}
                              value={current ?? ''}
                              onChange={(event) => {
                                const nextValue = event.target.value;
                                const key = mappingKey(dormitory.id, table.key);
                                setUpdated(null);
                                setManual((previous) => ({
                                  ...previous,
                                  [key]: { ...previous[key], [field]: true },
                                }));
                                setDrafts((previous) => {
                                  const next = { ...previous };
                                  const chosen = { ...values };
                                  if (nextValue) chosen[field] = Number(nextValue);
                                  else delete chosen[field];
                                  updateDraft(next, dormitory.id, table, chosen);
                                  return next;
                                });
                              }}
                            >
                              <option value="">Не назначен</option>
                              {current !== undefined &&
                                !columns.some(({ id }) => id === current) && (
                                  <option value={current} disabled>
                                    Столбец недоступен
                                  </option>
                                )}
                              {columns.map(({ id, name }) => (
                                <option
                                  key={id}
                                  value={id}
                                  disabled={fields.some(
                                    ([other]) => other !== field && values[other] === id,
                                  )}
                                >
                                  {name}
                                </option>
                              ))}
                            </select>
                            {proposal?.column && (
                              <small className={personnelStyles.hint}>
                                Совпадение: {proposal.column.name}
                              </small>
                            )}
                            {proposal?.hint && (
                              <small className={personnelStyles.hint}>{proposal.hint}</small>
                            )}
                            {proposal?.warning && (
                              <small className={personnelStyles.warning}>{proposal.warning}</small>
                            )}
                          </label>
                        );
                      })}
                    </div>
                  )}
                </article>
              ))}
              {pages > 1 && (
                <nav aria-label="Страницы предпросмотра" className={personnelStyles.actions}>
                  <button
                    type="button"
                    className="btn btn--ghost btn--compact"
                    disabled={activePage === 0}
                    onClick={() => setPage(activePage - 1)}
                  >
                    Назад
                  </button>
                  <span>
                    {activePage + 1} из {pages}
                  </span>
                  <button
                    type="button"
                    className="btn btn--ghost btn--compact"
                    disabled={activePage + 1 >= pages}
                    onClick={() => setPage(activePage + 1)}
                  >
                    Далее
                  </button>
                </nav>
              )}
            </section>
          ) : (
            <p>Выберите хотя бы одно общежитие.</p>
          )}
          {saveError && (
            <p role="alert" className={personnelStyles.error}>
              {saveError}
            </p>
          )}
          {updated !== null && (
            <p role="status">Настройки сохранены. Обновлено карточек: {updated}.</p>
          )}
          <div className={personnelStyles.actions}>
            {changes.length > 0 && <span>Изменено таблиц: {changes.length}</span>}
            <ModalCancelButton className="btn btn--ghost btn--compact">Закрыть</ModalCancelButton>
            <button
              type="button"
              className="btn btn--primary btn--compact"
              disabled={!changes.length}
              onClick={() => void save()}
            >
              {busy ? 'Сохраняем…' : 'Сохранить настройки'}
            </button>
          </div>
        </fieldset>
      )}
    </>
  );
}
