import type { Field } from '../../workspace/personnel/arrivals/data';
import { isEmpty, printable } from '../../workspace/personnel/arrivals/data';
import type { PlannedPerson, VisitStatus } from './model';
import { STATUS_LABELS } from './model';
import s from './ArrivalWorkflowPreview.module.css';

export function StatusBadge({ status }: { status: VisitStatus }): JSX.Element {
  return (
    <span className={s.status} data-state={status}>
      {STATUS_LABELS[status]}
    </span>
  );
}

export function FilledFields({
  fields,
  values,
  hideEmpty = true,
}: {
  fields: Field[];
  values: Record<string, string | boolean>;
  hideEmpty?: boolean;
}): JSX.Element {
  return (
    <dl className={s.fields}>
      {fields
        .filter(
          (field) => !hideEmpty || (!isEmpty(values[field.id]) && String(values[field.id]).trim()),
        )
        .map((field) => (
          <div key={field.id}>
            <dt>{field.label}</dt>
            <dd>{printable(field, values[field.id])}</dd>
          </div>
        ))}
    </dl>
  );
}

export function PersonRow({
  person,
  fields,
  full = false,
  onDetails,
  hideEmpty = true,
}: {
  person: PlannedPerson;
  fields: Field[];
  full?: boolean;
  onDetails: () => void;
  hideEmpty?: boolean;
}): JSX.Element {
  return (
    <li
      className={s.person}
      data-testid={`workflow-person-${person.id}`}
      data-status={person.status}
    >
      <div className={s.personTop}>
        <button
          type="button"
          className="link-button"
          onClick={onDetails}
          aria-label={`Полная информация: ${person.name}`}
        >
          {person.name || 'ФИО не указано'}
        </button>
        <StatusBadge status={person.status} />
      </div>
      <FilledFields
        fields={fields.filter((field) => field.scope === 'person')}
        values={person.values}
        hideEmpty={hideEmpty}
      />
      {person.card && full && (
        <p className={s.subtle}>Карточка сотрудника · Т/н {person.card.number}</p>
      )}
      {full && person.history.length > 0 && (
        <details className={s.history}>
          <summary>История отметок · {person.history.length}</summary>
          <ul>
            {person.history.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}
