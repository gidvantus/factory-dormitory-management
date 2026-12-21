import type { Arrival, Person, Settings } from '../../workspace/personnel/arrivals/data';
import { initialSettings } from '../../workspace/personnel/arrivals/data';
import { addDays } from '../../workspace/personnel/helpers';
import { DORMITORIES, TODAY } from '../arrival-settings-preview/data';

export { DORMITORIES, TODAY };
export type VisitStatus = 'expected' | 'arrived' | 'no_show';
export type PlannedPerson = Person & {
  status: VisitStatus;
  card?: { id: string; number: string; phone: string };
  history: string[];
};
export type PlannedArrival = Omit<Arrival, 'people' | 'count'> & {
  people: PlannedPerson[];
};
export type WorkflowState = { arrivals: PlannedArrival[] };

export const STATUS_LABELS: Record<VisitStatus, string> = {
  expected: 'Ожидается',
  arrived: 'Приехал',
  no_show: 'Не приехал',
};

export function workflowSettings(): Settings {
  const settings = initialSettings();
  settings.fields.push({
    id: 'brigade',
    label: 'Бригада',
    type: 'text',
    scope: 'person',
    inForm: true,
    required: false,
    options: [],
  });
  settings.display.order.push('brigade');
  settings.display.visible.push('brigade');
  settings.display.namesLimit = 4;
  return settings;
}

function demoPerson(
  id: string,
  name: string,
  shifts: string,
  brigade: string,
  status: VisitStatus = 'expected',
): PlannedPerson {
  return {
    id,
    name,
    values: { shifts, brigade, workdate: addDays(TODAY, 1) },
    status,
    history: status === 'expected' ? [] : [`${STATUS_LABELS[status]} · ${TODAY}`],
  };
}

export function initialWorkflow(): WorkflowState {
  const alex = demoPerson('alex', 'Александр Волков', '15', 'Монтажная А', 'arrived');
  alex.card = { id: 'employee-alex', number: '0041', phone: '+7 (900) 000-00-41' };
  return {
    arrivals: [
      {
        id: 'north',
        dorm: 'Северное',
        date: TODAY,
        people: [
          alex,
          demoPerson('mikhail', 'Михаил Соколов', '30', 'Монтажная Б', 'no_show'),
          demoPerson('anna', 'Анна Морозова', '15', 'Отделка'),
          demoPerson('dmitry', 'Дмитрий Орлов', '30', 'Монтажная А'),
        ],
        values: {
          transfer: true,
          transport: 'Автобус',
          comment: 'Встреча у проходной в 09:00. С собой паспорт и направление.',
        },
      },
      {
        id: 'central',
        dorm: 'Центральное',
        date: TODAY,
        people: [
          demoPerson('elena', 'Елена Козлова', '30', 'Упаковка'),
          demoPerson('andrey', 'Андрей Белов', '15', 'Склад'),
        ],
        values: { transfer: false, transport: 'Самостоятельно' },
      },
      {
        id: 'tomorrow',
        dorm: 'Парковое',
        date: addDays(TODAY, 1),
        people: [demoPerson('sergey', 'Сергей Никитин', '30', 'Монтажная Б')],
        values: { transport: 'Поезд', transfer: true },
      },
      {
        id: 'target',
        dorm: 'Северное',
        date: addDays(TODAY, 2),
        people: [demoPerson('pavel', 'Павел Ильин', '30', 'Монтажная А')],
        values: { transport: 'Самостоятельно', comment: 'Заезд после 14:00.' },
      },
    ],
  };
}

export function asArrival(arrival: PlannedArrival): Arrival {
  return { ...arrival, count: String(arrival.people.length) };
}

export function validDate(date: string): boolean {
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(date) &&
    !Number.isNaN(Date.parse(`${date}T00:00:00Z`)) &&
    new Date(`${date}T00:00:00Z`).toISOString().slice(0, 10) === date
  );
}

export function counts(arrivals: PlannedArrival[]): Record<VisitStatus, number> {
  return arrivals
    .flatMap((arrival) => arrival.people)
    .reduce((result, person) => ({ ...result, [person.status]: result[person.status] + 1 }), {
      expected: 0,
      arrived: 0,
      no_show: 0,
    });
}
