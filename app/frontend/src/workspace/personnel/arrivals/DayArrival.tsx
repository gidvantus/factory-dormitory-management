import { useId, useState } from 'react';
import type { ArrivalPlan } from '../../../api/personnel';
import { ArrivalCardContents } from './ArrivalFields';
import type { PersonActionHandler } from './WorkflowPeople';
import { viewOf } from './adapter';
import { MAX_PEOPLE } from './data';
import type { Person, Settings } from './data';
import s from './Arrivals.module.css';

export function DayArrival({
  dorm,
  date,
  plan,
  settings,
  busy,
  onAdd,
  onOpen,
  onEdit,
  onOpenPerson,
  onPersonAction,
}: {
  dorm: string;
  date: string;
  plan?: ArrivalPlan;
  settings: Settings;
  busy: boolean;
  onAdd: () => void;
  onOpen: (plan: ArrivalPlan) => void;
  onEdit: (plan: ArrivalPlan) => void;
  onOpenPerson: (plan: ArrivalPlan, person: Person) => void;
  onPersonAction: PersonActionHandler;
}): JSX.Element {
  const [expanded, setExpanded] = useState(false);
  const contentId = useId();
  const scheduled = plan && plan.count > 0;
  const full = !!plan && plan.count >= MAX_PEOPLE;
  return (
    <article
      className={s.dayArrival}
      data-expanded={scheduled && expanded}
      data-compact={settings.display.compact}
      data-testid={scheduled ? `arrival-card-${plan.id}` : undefined}
    >
      <div className={s.dayArrivalHeader}>
        {scheduled ? (
          <h4>
            <button
              type="button"
              className={`btn btn--quiet ${s.dayArrivalToggle}`}
              aria-expanded={expanded}
              aria-controls={contentId}
              onClick={() => setExpanded((value) => !value)}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="m9 6 6 6-6 6" />
              </svg>
              <span>{dorm}</span>
              <b className={s.peopleCount}>{plan.count} чел.</b>
            </button>
          </h4>
        ) : (
          <div className={s.unscheduled}>
            <h4>{dorm}</h4>
            <span>Заезд не запланирован</span>
          </div>
        )}
        <button
          type="button"
          className="btn btn--ghost btn--compact"
          aria-label={`Добавить заезд: ${dorm}, ${date}`}
          disabled={full}
          title={full ? 'В этом заезде уже 10 000 человек' : undefined}
          onClick={onAdd}
        >
          + Добавить заезд
        </button>
      </div>
      {scheduled && (
        <div id={contentId} hidden={!expanded}>
          {expanded && (
            <ArrivalCardContents
              arrival={viewOf(plan, dorm)}
              settings={settings}
              onOpen={() => onOpen(plan)}
              editLabel={`Изменить заезд: ${dorm}, ${date}`}
              onEdit={() => onEdit(plan)}
              workflow={plan.workflow}
              busy={busy}
              onOpenPerson={(person) => onOpenPerson(plan, person)}
              onPersonAction={onPersonAction}
            />
          )}
        </div>
      )}
    </article>
  );
}
