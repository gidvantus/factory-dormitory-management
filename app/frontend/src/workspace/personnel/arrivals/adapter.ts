import type {
  ArrivalConfiguration,
  ArrivalInput,
  ArrivalPlan,
  Employee,
  IdentityFields,
} from '../../../api/personnel';
import type { Arrival, Person, Settings, Value } from './data';
import { initialSettings, MAX_PEOPLE, newArrival, peopleAtCount } from './data';

export type ArrivalDraft = Arrival & {
  dormitory_id: number;
  revision: number;
  settings_revision: number;
  appendFrom?: number;
};

export function defaultConfiguration(): ArrivalConfiguration {
  return { ...initialSettings(), revision: 0, used_fields: [], archived_fields: [] };
}

export function viewOf(plan: ArrivalPlan, dorm: string): Arrival {
  return {
    id: plan.id,
    dorm,
    date: plan.date,
    count: String(plan.count),
    people: Array.from({ length: plan.count }, (_, index) => {
      const person = plan.people?.[index];
      const id = person?.id ?? crypto.randomUUID();
      const employeeId = plan.employee_ids?.[id];
      return {
        id,
        name: person?.full_name ?? (plan.people ? '' : (plan.names[index] ?? '')),
        employeeId,
        savedRow: {
          employeeId,
          managerName: plan.manager_names?.[id],
          managerId: plan.manager_ids?.[id],
        },
        values: { ...person?.custom_values },
      };
    }),
    values: { ...(plan.custom_values ?? {}) },
  };
}

export function draftOf(
  plan: ArrivalPlan | undefined,
  dorm: { id: number; name: string },
  date: string,
  revision: number,
  append = false,
): ArrivalDraft {
  const arrival = plan ? viewOf(plan, dorm.name) : newArrival(dorm.name, date);
  const count = plan ? Math.max(1, plan.count + (append && plan.count < MAX_PEOPLE ? 1 : 0)) : 1;
  return {
    ...arrival,
    count: String(count),
    people: count === arrival.people.length ? arrival.people : peopleAtCount(arrival.people, count),
    ...(append && plan ? { appendFrom: plan.count } : {}),
    dormitory_id: dorm.id,
    revision: plan?.revision ?? 0,
    settings_revision: revision,
  };
}

function cardValues(
  values: Person['values'],
  employee: IdentityFields,
  settings: Settings,
): Person['values'] {
  const updated = { ...values };
  for (const field of settings.fields) {
    if (!field.employeeField) continue;
    const value = employee[field.employeeField]?.trim();
    if (value) updated[field.id] = value;
    else delete updated[field.id];
  }
  return updated;
}

export function withEmployee(
  person: Person,
  employee: IdentityFields & { id: string },
  settings: Settings,
): Person {
  return {
    ...person,
    employeeId: employee.id,
    name: employee.full_name ?? '',
    values: cardValues(person.values, employee, settings),
  };
}

export function refreshEmployee(
  employee: Employee,
  settings: Settings,
): {
  draft: (draft: ArrivalDraft | null) => ArrivalDraft | null;
  plans: (plans: ArrivalPlan[]) => ArrivalPlan[];
} {
  const ids = new Set([employee.id, ...employee.member_ids]);
  return {
    draft: (draft: ArrivalDraft | null): ArrivalDraft | null =>
      draft && {
        ...draft,
        people: draft.people.map((person) =>
          person.employeeId && ids.has(person.employeeId)
            ? withEmployee(person, { ...employee, id: person.employeeId }, settings)
            : person,
        ),
      },
    plans: (plans: ArrivalPlan[]): ArrivalPlan[] =>
      plans.map((plan) => {
        if (!plan.people || !Object.values(plan.employee_ids ?? {}).some((id) => ids.has(id)))
          return plan;
        const people = plan.people.map((person) =>
          ids.has(plan.employee_ids?.[person.id] ?? '')
            ? {
                ...person,
                full_name: employee.full_name ?? '',
                custom_values: cardValues(person.custom_values, employee, settings),
              }
            : person,
        );
        return { ...plan, people, names: people.map((person) => person.full_name).filter(Boolean) };
      }),
  };
}

export function inputOf(draft: ArrivalDraft, settings: Settings): ArrivalInput {
  function valuesFor(
    values: Record<string, Value>,
    scope: 'arrival' | 'person',
  ): Record<string, Value> {
    const result = { ...values };
    for (const field of settings.fields) {
      if (field.employeeField) delete result[field.id];
      else if (field.inForm && field.scope === scope && field.type === 'checkbox')
        result[field.id] = values[field.id] === true;
    }
    return result;
  }
  const people = draft.people.slice(0, Number(draft.count)).map((person) => ({
    id: person.id,
    full_name: person.name.trim(),
    ...(person.employeeId ? { employee_id: person.employeeId } : {}),
    ...(person.managerId ? { manager_id: person.managerId } : {}),
    custom_values: valuesFor(person.values, 'person'),
  }));
  return {
    dormitory_id: draft.dormitory_id,
    date: draft.date,
    count: Number(draft.count),
    names: people.map((person) => person.full_name).filter(Boolean),
    people,
    custom_values: valuesFor(draft.values, 'arrival'),
    settings_revision: draft.settings_revision,
  };
}
