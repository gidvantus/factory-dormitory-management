import { useEffect, useRef, useState } from 'react';
import { useUnsavedChanges } from '../../../components/useUnsavedChanges';
import { personnelApi } from '../../../api/personnel';
import type {
  ArrivalConfiguration,
  ArrivalPlan,
  Employee,
  EmployeeProfileTarget,
  PersonnelData,
} from '../../../api/personnel';
import { EmployeeProfileDialog } from '../EmployeeProfileDialog';
import type { Mutate } from '../Forms';
import { addDays, dateLabel, message } from '../helpers';
import { PersonnelBlockIcon as Icon } from '../PersonnelBlockIcon';
import { DayArrival } from './DayArrival';
import { PersonActionDialog, type PersonAction } from './PersonActionDialog';
import { ArrivalDialog } from './ArrivalDialog';
import { ArrivalDetailsDialog } from './ArrivalDetailsDialog';
import { SettingsDialog } from './SettingsDialog';
import type { ArrivalDraft } from './adapter';
import { defaultConfiguration, draftOf, inputOf, refreshEmployee, viewOf } from './adapter';
import type { Settings, Person } from './data';
import q from './Workflow.module.css';
import { isEmpty, MAX_PEOPLE, newArrival, peopleAtCount, personCount } from './data';
import s from '../Personnel.module.css';
import p from '../ArrivalPlanningBoard.module.css';
import f from '../PersonnelFocus.module.css';
import a from './Arrivals.module.css';

type SettingsEditor = { tab: 'fields' | 'display'; configuration: ArrivalConfiguration };

export function ArrivalPlanningBoard({
  data,
  dormitory,
  mutate,
  onPeriodChange,
  loading = false,
  initialDate,
  initialPlanId,
  currentManager,
  onPlanRemoved,
}: {
  data: Pick<
    PersonnelData,
    'today' | 'dormitories' | 'arrival_plans' | 'arrival_settings' | 'arrival_managers'
  >;
  dormitory: number | null;
  mutate: Mutate;
  onPeriodChange?: (start: string) => void;
  loading?: boolean;
  initialDate?: string;
  initialPlanId?: string;
  currentManager?: string;
  onPlanRemoved?: (id: string) => void;
}): JSX.Element {
  const [start, setStart] = useState(initialDate ?? data.today);
  const [selectedDate, setSelectedDate] = useState(initialDate ?? data.today);
  const [plans, setPlans] = useState(data.arrival_plans);
  const [configuration, setConfiguration] = useState(
    data.arrival_settings ?? defaultConfiguration(),
  );
  const [draft, setDraft] = useState<ArrivalDraft | null>(null);
  const [detailsId, setDetailsId] = useState<string | null>(initialPlanId ?? null);
  const [employeeProfile, setEmployeeProfile] = useState<EmployeeProfileTarget | null>(null);
  const [settingsEditor, setSettingsEditor] = useState<SettingsEditor | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [pending, setPending] = useState<PersonAction | null>(null);
  const [notice, setNotice] = useState('');
  const baseline = useRef<ArrivalDraft | null>(null);
  const confirmDiscard = useUnsavedChanges(
    !!draft &&
      JSON.stringify({ ...draft, settings_revision: 0 }) !== JSON.stringify(baseline.current),
  );
  useEffect(() => onPeriodChange?.(start), [onPeriodChange, start]);
  useEffect(() => setPlans(data.arrival_plans), [data.arrival_plans]);
  useEffect(() => {
    if (data.arrival_settings) setConfiguration(data.arrival_settings);
  }, [data.arrival_settings]);
  const dormitories = data.dormitories.filter(
    (item) => !item.is_archived && (dormitory == null || item.id === dormitory),
  );
  const days = Array.from({ length: 7 }, (_, index) => addDays(start, index));
  const allowed = new Set(dormitories.map((item) => item.id));
  const visiblePlans = plans.filter(
    (plan) => allowed.has(plan.dormitory_id) && plan.date >= start && plan.date <= days[6],
  );
  const activeDay = days.includes(selectedDate) ? selectedDate : start;
  const dayPlans = visiblePlans.filter((plan) => plan.date === activeDay);
  const plansByDorm = new Map(dayPlans.map((plan) => [plan.dormitory_id, plan]));
  const nextDorm =
    dormitories.find((item) => !plansByDorm.get(item.id)?.count) ??
    dormitories.find((item) => (plansByDorm.get(item.id)?.count ?? 0) < MAX_PEOPLE);
  const expected = (plan: ArrivalPlan): number =>
    plan.count -
    Object.values(plan.workflow ?? {}).filter((visit) => visit.status !== 'expected').length;
  const total = visiblePlans.reduce((sum, plan) => sum + expected(plan), 0);
  const dayTotal = dayPlans.reduce((sum, plan) => sum + expected(plan), 0);
  const dayVisits = dayPlans.flatMap((plan) => Object.values(plan.workflow ?? {}));
  const details = plans.find((plan) => plan.id === detailsId);
  const modalOpen = !!draft || !!details || !!settingsEditor || !!pending;
  useEffect(() => {
    if (!modalOpen) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, [modalOpen]);

  function dormName(id: number): string {
    return data.dormitories.find((item) => item.id === id)?.name ?? 'Общежитие';
  }
  function openPerson(plan: ArrivalPlan, person: Person): void {
    if (busy || loading || !person.name.trim()) return;
    setError('');
    const employeeId = plan.employee_ids?.[person.id] ?? plan.workflow?.[person.id]?.employee_id;
    setEmployeeProfile(employeeId ? { employeeId } : { fullName: person.name });
  }
  function open(location: number, plan?: ArrivalPlan, append = false): void {
    const dorm = dormitories.find((item) => item.id === location);
    if (!dorm) return;
    setError('');
    setNotice('');
    const next = draftOf(plan, dorm, activeDay, configuration.revision, append);
    baseline.current = { ...next, settings_revision: 0 };
    setDraft(next);
  }
  function employeeChanged(employee: Employee): void {
    const refresh = refreshEmployee(employee, configuration);
    setPlans(refresh.plans);
    setDraft(refresh.draft);
    baseline.current = refresh.draft(baseline.current);
  }
  function change(values: Partial<ArrivalDraft>): void {
    setError('');
    setDraft((previous) => {
      if (!previous) return previous;
      const count = values.count === undefined ? 0 : personCount(values.count);
      return {
        ...previous,
        ...values,
        ...(count > previous.people.length
          ? { people: peopleAtCount(previous.people, count) }
          : {}),
      };
    });
  }
  async function save(): Promise<void> {
    if (!draft || busy) return;
    setBusy(true);
    setError('');
    try {
      const values = inputOf(draft, configuration);
      await mutate(async () => {
        const saved = draft.id
          ? await personnelApi.updateArrival(draft.id, { ...values, revision: draft.revision })
          : await personnelApi.createArrival(values);
        setPlans((previous) => [...previous.filter((plan) => plan.id !== saved.id), saved]);
      });
      setSelectedDate(draft.date);
      if (!days.includes(draft.date)) setStart(draft.date);
      setDraft(null);
    } catch (caught) {
      setError(message(caught));
    } finally {
      setBusy(false);
    }
  }
  async function remove(): Promise<void> {
    if (!draft?.id || busy) return;
    setBusy(true);
    setError('');
    try {
      await mutate(async () => {
        await personnelApi.deleteArrival(draft.id, draft.revision);
        onPlanRemoved?.(draft.id);
        setPlans((previous) => previous.filter((plan) => plan.id !== draft.id));
      });
      setDetailsId(null);
      setDraft(null);
    } catch (caught) {
      setError(message(caught));
    } finally {
      setBusy(false);
    }
  }
  function chooseAction(next: PersonAction): void {
    setError('');
    setNotice('');
    setPending(next);
  }
  async function changePerson(destination?: { date: string; dormitory_id: number }): Promise<void> {
    if (!pending || busy) return;
    const { plan, person, action } = pending;
    setBusy(true);
    setError('');
    try {
      await mutate(async () => {
        const result = await personnelApi.changeArrivalPerson(plan, person.id, action, destination);
        const affected = new Set([
          ...result.deleted_plan_ids,
          ...result.plans.map((item) => item.id),
        ]);
        setPlans((previous) => [
          ...previous.filter((item) => !affected.has(item.id)),
          ...result.plans,
        ]);
        if (
          result.deleted_plan_ids.includes(plan.id) ||
          result.plans.some((item) => item.id === plan.id && !item.count)
        ) {
          setDetailsId(null);
          onPlanRemoved?.(plan.id);
        }
      });
      setPending(null);
      if (destination) {
        setDetailsId(null);
        setNotice(
          `Приезд перенесён · ${dormName(destination.dormitory_id)} · ${dateLabel(destination.date, true)}`,
        );
        if (allowed.has(destination.dormitory_id)) {
          setSelectedDate(destination.date);
          if (!days.includes(destination.date)) setStart(destination.date);
        }
      } else {
        setNotice(
          action === 'delete' ? 'Строка удалена из плана заездов.' : 'Отмена приезда сохранена.',
        );
      }
    } catch (caught) {
      setError(message(caught));
    } finally {
      setBusy(false);
    }
  }
  function settings(tab: 'fields' | 'display'): void {
    setSettingsEditor({ tab, configuration: structuredClone(configuration) });
  }
  async function saveSettings(next: Settings): Promise<void> {
    if (!settingsEditor) return;
    await mutate(async () => {
      const saved = await personnelApi.saveArrivalSettings({
        fields: next.fields,
        display: next.display,
        revision: settingsEditor.configuration.revision,
      });
      setConfiguration(saved);
      setDraft((previous) =>
        previous ? { ...previous, settings_revision: saved.revision } : previous,
      );
    });
    setSettingsEditor(null);
  }
  const draftUsed = draft
    ? [draft.values, ...draft.people.map((person) => person.values)].flatMap((values) =>
        Object.keys(values).filter((id) => !isEmpty(values[id])),
      )
    : [];

  return (
    <section
      className={`${f.planning} ${a.production}`}
      data-testid="personnel-planning"
      aria-busy={loading}
    >
      {loading && <p role="status">Обновляем план заездов…</p>}
      {error && !draft && !details && !pending && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <fieldset
        disabled={loading || busy}
        style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}
      >
        <div className={s.toolbar}>
          <div>
            <h2>План заездов</h2>
            <p className={s.hint}>Приезд или неявку отмечает комендант в общежитии.</p>
          </div>
          <div className={s.actions}>
            <button className="btn btn--ghost btn--compact" onClick={() => settings('fields')}>
              <Icon name="settings" />
              Настроить вид
            </button>
            <button
              className="btn btn--primary btn--compact"
              disabled={!nextDorm}
              onClick={() => nextDorm && open(nextDorm.id, plansByDorm.get(nextDorm.id), true)}
            >
              Добавить заезд
            </button>
          </div>
        </div>
        <div className={s.toolbar}>
          <div className={s.actions}>
            <button aria-label="Предыдущие 7 дней" onClick={() => setStart(addDays(start, -7))}>
              ←
            </button>
            <label className={p.period}>
              С даты
              <input
                aria-label="Начало периода плана"
                type="date"
                value={start}
                onChange={(event) => {
                  if (event.target.value) setStart(event.target.value);
                }}
              />
            </label>
            <span>по {dateLabel(days[6], true)}</span>
            <button aria-label="Следующие 7 дней" onClick={() => setStart(addDays(start, 7))}>
              →
            </button>
            <button
              onClick={() => {
                setStart(data.today);
                setSelectedDate(data.today);
              }}
            >
              Сегодня
            </button>
          </div>
          <strong>Ожидается за период: {total} чел.</strong>
        </div>
        {dormitories.length ? (
          <div className={`${f.focusLayout} ${a.arrivalLayout}`}>
            <div className={f.days} role="group" aria-label="Даты заездов">
              {days.map((day) => {
                const items = visiblePlans.filter((plan) => plan.date === day);
                const count = items.reduce((sum, plan) => sum + expected(plan), 0);
                const date = new Date(`${day}T00:00:00Z`);
                return (
                  <button
                    type="button"
                    key={day}
                    className={f.dayChoice}
                    aria-label={`Выбрать дату: ${day}`}
                    aria-pressed={activeDay === day}
                    onClick={() => setSelectedDate(day)}
                  >
                    <span className={f.dateTile}>
                      <b>{Number(day.slice(-2))}</b>
                      <small>
                        {new Intl.DateTimeFormat('ru-RU', {
                          month: 'short',
                          timeZone: 'UTC',
                        }).format(date)}
                      </small>
                    </span>
                    <span>
                      <strong>
                        {new Intl.DateTimeFormat('ru-RU', {
                          weekday: 'long',
                          timeZone: 'UTC',
                        }).format(date)}
                        {day === data.today ? ' · сегодня' : ''}
                      </strong>
                      <small>
                        {items.length
                          ? items.map((plan) => dormName(plan.dormitory_id)).join(' · ')
                          : 'Заезды не запланированы'}
                      </small>
                    </span>
                    <b>{count ? `${count} чел.` : '—'}</b>
                  </button>
                );
              })}
            </div>
            <aside className={f.dayDetail} aria-label="Заезды на выбранную дату">
              <div className={a.panelHeading}>
                <div>
                  <span className={s.hint}>Выбранный день</span>
                  <h3>{dateLabel(activeDay, true)}</h3>
                </div>
              </div>
              {configuration.display.summary && (
                <dl className={q.metrics}>
                  <div>
                    <dt>В плане</dt>
                    <dd>{dayPlans.reduce((sum, plan) => sum + plan.count, 0)}</dd>
                  </div>
                  <div>
                    <dt>Ожидаются</dt>
                    <dd>{dayTotal}</dd>
                  </div>
                  <div>
                    <dt>Приехали</dt>
                    <dd>
                      {
                        dayVisits.filter(
                          (visit) => visit.status === 'arrived' || visit.status === 'settled',
                        ).length
                      }
                    </dd>
                  </div>
                  <div>
                    <dt>Не приехали</dt>
                    <dd>{dayVisits.filter((visit) => visit.status === 'no_show').length}</dd>
                  </div>
                  {dayVisits.some((visit) => visit.status === 'cancelled') && (
                    <div>
                      <dt>Отменили</dt>
                      <dd>{dayVisits.filter((visit) => visit.status === 'cancelled').length}</dd>
                    </div>
                  )}
                </dl>
              )}
              {dormitories.map((dorm) => {
                const plan = plansByDorm.get(dorm.id);
                return (
                  <DayArrival
                    key={`${activeDay}-${dorm.id}`}
                    dorm={dorm.name}
                    clientName={dorm.client_name}
                    date={activeDay}
                    plan={plan}
                    settings={configuration}
                    onAdd={() => open(dorm.id, plan, true)}
                    onOpen={(item) => setDetailsId(item.id)}
                    onEdit={(item) => open(dorm.id, item)}
                    busy={busy || loading}
                    onOpenPerson={openPerson}
                    onPersonAction={(person, action) =>
                      plan && chooseAction({ plan, person, action })
                    }
                  />
                );
              })}
            </aside>
          </div>
        ) : (
          <p className={s.empty}>Нет действующих общежитий для планирования заездов.</p>
        )}
        <p className={s.hint}>
          Нажмите на заголовок карточки, чтобы увидеть приезжающих. Кнопка «+ Добавить заезд»
          добавит строку в план на выбранную дату.
        </p>
      </fieldset>
      {pending && (
        <PersonActionDialog
          pending={pending}
          dormitories={data.dormitories}
          busy={busy || loading}
          error={error}
          onConfirm={changePerson}
          onClose={() => {
            setPending(null);
            setError('');
          }}
        />
      )}
      {draft && !settingsEditor && (
        <ArrivalDialog
          draft={draft}
          currentManager={currentManager}
          managers={data.arrival_managers}
          settings={configuration}
          dormitories={dormitories}
          busy={busy}
          error={error}
          onChange={change}
          onEmployeeChange={employeeChanged}
          onClose={() => {
            if (confirmDiscard()) setDraft(null);
          }}
          onSettings={() => settings('fields')}
          onSave={save}
          onDelete={remove}
        />
      )}
      {details && !pending && !draft && !settingsEditor && !employeeProfile && (
        <ArrivalDetailsDialog
          resizeKey="personnel/arrivals/details"
          arrival={viewOf(details, dormName(details.dormitory_id))}
          fields={[...configuration.fields, ...configuration.archived_fields]}
          onClose={() => setDetailsId(null)}
          onEdit={() => open(details.dormitory_id, details)}
          workflow={details.workflow}
          readOnly={
            details.is_archived ||
            data.dormitories.find((dorm) => dorm.id === details.dormitory_id)?.is_archived
          }
          busy={busy || loading}
          error={error}
          onOpenPerson={(person) => openPerson(details, person)}
          onPersonAction={(person, action) => chooseAction({ plan: details, person, action })}
        />
      )}
      {employeeProfile && (
        <EmployeeProfileDialog
          {...employeeProfile}
          onClose={() => setEmployeeProfile(null)}
          onEmployeeChange={employeeChanged}
        />
      )}
      {settingsEditor && (
        <SettingsDialog
          settings={settingsEditor.configuration}
          initialTab={settingsEditor.tab}
          sampleClientName={
            dormitories.find(
              (dorm) =>
                dorm.id ===
                (draft?.dormitory_id ?? dayPlans[0]?.dormitory_id ?? dormitories[0]?.id),
            )?.client_name
          }
          sample={
            draft ??
            (dayPlans[0]
              ? viewOf(dayPlans[0], dormName(dayPlans[0].dormitory_id))
              : newArrival(dormitories[0]?.name ?? 'Общежитие', activeDay))
          }
          preview={false}
          usedFields={[...settingsEditor.configuration.used_fields, ...draftUsed]}
          onClose={() => setSettingsEditor(null)}
          onSave={saveSettings}
        />
      )}
    </section>
  );
}
