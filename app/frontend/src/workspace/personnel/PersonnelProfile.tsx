import { useEffect, useState } from 'react';
import { personnelApi } from '../../api/personnel';
import type {
  CardFieldConflict,
  Employee,
  EmployeeDetail,
  EmployeeProfileContext,
  Source,
} from '../../api/personnel';
import { Modal, ModalCancelButton } from '../../components/Modal';
import { canEdit, canEditCard, useExchangePermissions } from '../../auth/exchangePermissions';
import { EmployeeEditForm, NoteForm } from './Forms';
import { EmployeeArrivalAction } from './EmployeeArrivalAction';
import type { Mutate } from './Forms';
import { dateLabel, dormName, message, personName, value } from './helpers';
import s from './Personnel.module.css';
import exchange from './PersonnelExchange.module.css';

export type ProfileTab = 'overview' | 'history' | 'shifts' | 'notes' | 'actions';
function ResidenceCard({
  source,
  data,
}: {
  source: Source;
  data: EmployeeProfileContext;
}): JSX.Element {
  return (
    <article className={s.source}>
      <strong>
        {dormName(data, source.dormitory_id)} · {source.source_name}
      </strong>
      <p>
        {value(source, 'full_name') || 'ФИО не указано'} · Т/н{' '}
        {value(source, 'personnel_number') || '—'}
      </p>
      {value(source, 'phone') && <p>{value(source, 'phone')}</p>}
      <p>
        {value(source, 'hostel_name') || 'Место не указано'} ·{' '}
        {dateLabel(value(source, 'shift_start'))} — {dateLabel(value(source, 'shift_end'))}
      </p>
    </article>
  );
}
const labels: Record<string, string> = {
  full_name: 'ФИО',
  personnel_number: 'Табельный номер',
  phone: 'Телефон',
  shift_start: 'Начало вахты',
  shift_end: 'Окончание вахты',
  departure_date: 'Дата выезда',
  settlement_date: 'Дата заселения',
  reason: 'Причина / статус',
  notes: 'Примечание',
  additional_info: 'Дополнительные сведения',
  hostel_name: 'Место проживания',
  text: 'Текст',
  comment: 'Комментарий',
};
export function PersonnelProfile({
  employee,
  data,
  loadedDetail,
  tab: initialTab,
  onClose,
  mutate,
  onReload,
  onCardFieldChoice,
  refreshError,
  canCorrectNumber = false,
}: {
  employee: Employee;
  data: EmployeeProfileContext;
  loadedDetail?: EmployeeDetail;
  tab: ProfileTab;
  onClose: () => void;
  mutate: Mutate;
  onReload: () => void;
  onCardFieldChoice?: (field: CardFieldConflict['field'], value: string | null) => void;
  refreshError?: string;
  /** Владелец организации: исправление табельного номера отдельным действием (#339). */
  canCorrectNumber?: boolean;
}): JSX.Element {
  const [tab, setTab] = useState<ProfileTab>(initialTab);
  const permissions = useExchangePermissions();
  const canManage = canEdit(permissions, 'personnel');
  const canCard = canEditCard(permissions);
  const [requestedDetail, setDetail] = useState<EmployeeDetail | null>(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [requestPending, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const [actionBusy, setActionBusy] = useState(false);
  const [fieldChoiceNotice, setFieldChoiceNotice] = useState('');
  const [fieldChoiceError, setFieldChoiceError] = useState('');
  const owner = canCorrectNumber;
  const [numberEdit, setNumberEdit] = useState<string | null>(null);
  const [numberError, setNumberError] = useState('');
  const [numberBusy, setNumberBusy] = useState(false);
  async function saveNumber(): Promise<void> {
    if (numberEdit === null || !numberEdit.trim() || numberBusy) return;
    setNumberBusy(true);
    setNumberError('');
    try {
      await mutate(async () => {
        await personnelApi.correctPersonnelNumber(employee.id, numberEdit.trim());
        onCardFieldChoice?.('personnel_number', numberEdit.trim());
      });
      setNumberEdit(null);
    } catch (caught) {
      setNumberError(message(caught));
    } finally {
      setNumberBusy(false);
    }
  }
  useEffect(() => {
    if (loadedDetail) return;
    const controller = new AbortController();
    setLoading(true);
    setError('');
    void personnelApi
      .detail(employee.id, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) {
          setDetail(result);
          setLoading(false);
        }
      })
      .catch((caught) => {
        if (!controller.signal.aborted) {
          setError(message(caught));
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, [employee.id, data, attempt, loadedDetail]);
  const loading = !loadedDetail && requestPending;
  const detail = loadedDetail ?? requestedDetail;
  const cardFieldConflicts = detail?.card_field_conflicts ?? data.card_field_conflicts ?? [];

  async function chooseField(conflict: CardFieldConflict, value: string | null): Promise<void> {
    if (actionBusy) return;
    setActionBusy(true);
    setFieldChoiceNotice('');
    setFieldChoiceError('');
    try {
      await mutate(async () => {
        await personnelApi.chooseCardField(employee.id, {
          field: conflict.field,
          value,
          token: conflict.token,
        });
        onCardFieldChoice?.(conflict.field, value);
      });
      setFieldChoiceNotice('Выбор сохранён.');
    } catch (caught) {
      setFieldChoiceError(message(caught));
    } finally {
      setActionBusy(false);
    }
  }

  const shifts = new Map<string, EmployeeDetail['events'][number]>();
  for (const event of [...(detail?.events ?? [])].sort((a, b) => a.id - b.id)) {
    if (event.snapshot.shift_start && (event.snapshot.shift_end || event.snapshot.departure_date))
      shifts.set(`${event.source_table}:${event.source_id}:${event.dormitory_id}`, event);
  }
  return (
    <Modal
      title="Карточка сотрудника"
      testId="personnel-profile"
      initialFocus="panel"
      onClose={onClose}
      closeDisabled={actionBusy}
      panelClassName={`${s.modal} ${s.drawer}`}
      containerClassName={s.drawerContainer}
    >
      <div className={s.profileHero}>
        <div>
          <span className={s.badge}>
            {employee.current.length ? 'Проживает' : 'Сейчас не проживает'}
          </span>
          {employee.identity_status === 'pending' && (
            <span className={s.badge}>Личность требует проверки</span>
          )}
          <h3>{personName(employee)}</h3>
          <p>
            Т/н {employee.personnel_number ?? '—'} · {employee.phone ?? 'Телефон не указан'}
          </p>
        </div>
      </div>
      {employee.current.length > 1 && (
        <p className={s.notice}>
          У карточки несколько записей проживания. Проверьте, не относятся ли они к разным людям или
          повторному вводу.
        </p>
      )}
      <div className={s.tabs} role="tablist" aria-label="Карточка сотрудника">
        {(
          [
            ['overview', 'Обзор'],
            ['history', 'История'],
            ['shifts', 'Вахты'],
            ['notes', 'Заметки'],
            ['actions', 'Действия'],
          ] as const
        )
          .filter(([id]) => canManage || id !== 'actions')
          .map(([id, label]) => (
            <ModalCancelButton
              key={id}
              role="tab"
              aria-selected={tab === id}
              disabled={actionBusy}
              when={tab !== id}
              onClick={() => setTab(id)}
            >
              {label}
              {id === 'history' && detail && <b>{detail.events.length}</b>}
            </ModalCancelButton>
          ))}
      </div>
      {refreshError && (
        <p role="alert" className={s.error}>
          {refreshError}
          <button onClick={onReload}>Повторить загрузку карточки</button>
        </p>
      )}
      {error && (
        <p role="alert" className={s.error}>
          {error}
          <button onClick={() => setAttempt((n) => n + 1)}>Повторить загрузку истории</button>
        </p>
      )}
      <div
        className={s.profileBody}
        role="tabpanel"
        aria-label={tab === 'actions' ? 'Действия' : tab}
      >
        {tab === 'overview' && (
          <>
            <section className={s.softCard}>
              <div className={s.cardHead}>
                <h4>Основные данные</h4>
                {canCard && (
                  <ModalCancelButton
                    when={editing}
                    disabled={actionBusy}
                    onClick={() => setEditing((value) => !value)}
                  >
                    {editing ? 'Закрыть редактирование' : 'Уточнить данные'}
                  </ModalCancelButton>
                )}
              </div>
              {editing ? (
                <EmployeeEditForm
                  employee={employee}
                  mutate={mutate}
                  onDone={() => setEditing(false)}
                />
              ) : (
                <>
                  <dl className={s.facts}>
                    <div>
                      <dt>ФИО</dt>
                      <dd>{personName(employee)}</dd>
                    </div>
                    <div>
                      <dt>Табельный номер</dt>
                      <dd>
                        {employee.personnel_number ?? '—'}
                        {!employee.personnel_number && (
                          <span
                            className={exchange.missingNumber}
                            data-testid="personnel-missing-number"
                          >
                            номер не указан
                          </span>
                        )}
                        {owner && numberEdit === null && (
                          <button
                            type="button"
                            className="btn btn--ghost btn--compact"
                            data-testid="personnel-number-edit"
                            onClick={() => {
                              setNumberError('');
                              setNumberEdit(employee.personnel_number ?? '');
                            }}
                          >
                            Исправить номер
                          </button>
                        )}
                        {owner && numberEdit !== null && (
                          <div className={exchange.ownerNumber}>
                            <label>
                              Новый табельный номер
                              <input
                                value={numberEdit}
                                maxLength={40}
                                autoComplete="off"
                                data-testid="personnel-number-input"
                                onChange={(event) => setNumberEdit(event.target.value)}
                              />
                            </label>
                            <button
                              type="button"
                              className="btn btn--primary btn--compact"
                              data-testid="personnel-number-save"
                              disabled={!numberEdit.trim() || numberBusy}
                              onClick={() => void saveNumber()}
                            >
                              Сохранить номер
                            </button>
                            <button
                              type="button"
                              className="btn btn--ghost btn--compact"
                              onClick={() => setNumberEdit(null)}
                              disabled={numberBusy}
                            >
                              Отмена
                            </button>
                            {numberError && (
                              <p role="alert" className={s.error}>
                                {numberError}
                              </p>
                            )}
                          </div>
                        )}
                      </dd>
                    </div>
                    <div>
                      <dt>Телефон</dt>
                      <dd>{employee.phone ?? '—'}</dd>
                    </div>
                    <div>
                      <dt>Проверка личности</dt>
                      <dd>
                        {employee.identity_status === 'confirmed'
                          ? 'Данные проверены'
                          : 'Требует проверки'}
                      </dd>
                    </div>
                  </dl>
                  {Object.entries(employee.variants).some(([, values]) => values.length > 1) && (
                    <details>
                      <summary>Другие варианты данных из источников</summary>
                      {Object.entries(employee.variants).map(([field, values]) => (
                        <p key={field}>
                          <strong>{labels[field]}:</strong> {values.join(' · ')}
                        </p>
                      ))}
                    </details>
                  )}
                </>
              )}
            </section>
            {canCard && !!cardFieldConflicts.length && (
              <section className={s.softCard} aria-label="Расхождения в данных карточки">
                <h4>Расхождения в данных карточки</h4>
                {cardFieldConflicts.map((conflict) => (
                  <div
                    className={s.source}
                    key={conflict.field}
                    role="group"
                    aria-label={labels[conflict.field]}
                  >
                    <strong>{labels[conflict.field]}</strong>
                    <p>Текущее значение — {conflict.current ?? 'не указано'}</p>
                    <button
                      type="button"
                      disabled={actionBusy || editing}
                      onClick={() => void chooseField(conflict, conflict.current)}
                    >
                      Оставить текущее значение
                    </button>
                    {conflict.options
                      .filter((option) => option.value !== conflict.current)
                      .map((option) => (
                        <div className={s.candidate} key={option.value}>
                          <button
                            type="button"
                            disabled={actionBusy || editing}
                            onClick={() => void chooseField(conflict, option.value)}
                          >
                            Использовать «{option.value}»
                          </button>
                          <small>{option.sources.join(', ')}</small>
                        </div>
                      ))}
                  </div>
                ))}
              </section>
            )}
            {fieldChoiceNotice && <p role="status">{fieldChoiceNotice}</p>}
            {fieldChoiceError && (
              <p role="alert" className={s.error}>
                {fieldChoiceError}
              </p>
            )}
            {employee.current.length ? (
              <section>
                <h4>Текущее проживание</h4>
                {employee.current.map((source) => (
                  <ResidenceCard key={source.row_id} source={source} data={data} />
                ))}
              </section>
            ) : (
              <p className={s.notice}>
                Активного проживания нет. Предыдущие события доступны во вкладке «История».
              </p>
            )}
          </>
        )}
        {tab === 'history' && (
          <>
            {loading && <p role="status">Загружаем историю…</p>}
            <div className={s.timeline}>
              {detail?.events.map((event) => (
                <article key={event.id}>
                  <time>{dateLabel(event.date, true)}</time>
                  <strong>{event.title}</strong>
                  <small>
                    {String(
                      event.snapshot.dormitory_name ??
                        (event.dormitory_id ? dormName(data, event.dormitory_id) : ''),
                    )}{' '}
                    · {event.actor}
                  </small>
                  {event.snapshot.reason != null && (
                    <p>Статус / причина: {String(event.snapshot.reason)}</p>
                  )}
                  {event.snapshot.text != null && <p>{String(event.snapshot.text)}</p>}
                  {event.snapshot.comment != null && <p>{String(event.snapshot.comment)}</p>}
                  {Object.keys(event.snapshot).some((key) => labels[key]) && (
                    <details>
                      <summary>Сведения на момент события</summary>
                      {Object.entries(event.snapshot)
                        .filter(
                          ([key, raw]) => labels[key] && raw != null && typeof raw !== 'object',
                        )
                        .map(([key, raw]) => (
                          <p key={key}>
                            <strong style={{ display: 'inline' }}>{labels[key]}:</strong>{' '}
                            {String(raw)}
                          </p>
                        ))}
                    </details>
                  )}
                </article>
              ))}
            </div>
            {!loading && !detail?.events.length && <p className={s.empty}>Событий пока нет.</p>}
            {detail?.merges.length ? (
              <section className={s.softCard}>
                <h4>Связывание карточек</h4>
                {detail.merges.map((merge) => (
                  <article className={s.source} key={merge.id}>
                    <p>
                      {dateLabel(merge.created_at, true)} · {merge.actor}
                    </p>
                    <p>{merge.reason}</p>
                    {merge.undone_at ? (
                      <small>Объединение отменено {dateLabel(merge.undone_at, true)}</small>
                    ) : canManage ? (
                      <button
                        onClick={() =>
                          void mutate(() => personnelApi.undoMerge(merge.id)).catch(() => {})
                        }
                      >
                        Отменить объединение
                      </button>
                    ) : null}
                  </article>
                ))}
                <p className={s.hint}>
                  При отмене исходные записи и заметки вернутся к своим карточкам. Новые записи,
                  добавленные к основной карточке после объединения, останутся у неё.
                </p>
              </section>
            ) : null}
          </>
        )}
        {tab === 'shifts' && (
          <>
            <h4>Периоды проживания и вахт</h4>
            {[...shifts.values()]
              .sort((a, b) =>
                String(b.snapshot.shift_start).localeCompare(String(a.snapshot.shift_start)),
              )
              .map((event) => (
                <article className={s.source} key={event.id}>
                  <strong>
                    {dateLabel(String(event.snapshot.shift_start), true)} —{' '}
                    {dateLabel(
                      String(event.snapshot.departure_date ?? event.snapshot.shift_end),
                      true,
                    )}
                  </strong>
                  <p>
                    {String(event.snapshot.dormitory_name ?? 'Общежитие удалено')} ·{' '}
                    {event.source_table === 'outflow'
                      ? 'Оформлен отток'
                      : 'Период из исходной записи'}
                  </p>
                  {event.snapshot.reason != null && <p>{String(event.snapshot.reason)}</p>}
                </article>
              ))}
            {!loading && !shifts.size && (
              <p className={s.empty}>В источниках пока нет заполненных периодов вахт.</p>
            )}
          </>
        )}
        {tab === 'notes' && (
          <>
            <section className={s.softCard}>
              <h4>Заметки и договорённости</h4>
              {canManage && <NoteForm employeeId={employee.id} mutate={mutate} />}
              <div className={s.notes}>
                {detail?.notes.map((note) => (
                  <article key={note.id}>
                    <strong>{note.author}</strong>
                    <small> · {dateLabel(note.created_at, true)}</small>
                    <p>{note.text}</p>
                  </article>
                ))}
              </div>
            </section>
          </>
        )}
        {tab === 'actions' && canManage && (
          <EmployeeArrivalAction
            employeeId={employee.id}
            dormitories={data.dormitories}
            settings={data.arrival_settings}
            onBusy={setActionBusy}
            onAdded={onReload}
          />
        )}
      </div>
    </Modal>
  );
}
