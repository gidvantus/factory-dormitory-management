import {
  type Values,
  type Contact,
  type Entry,
  type Field,
  type CardLayout,
  changedFields,
  core,
} from '../../crm/cards/model';
export const demoManagers = [
  'Орлова Ольга Игоревна',
  'Морозов Павел Сергеевич',
  'Иванова Дарья Олеговна',
];

export const demoStatuses = [
  { id: 1, name: 'Новый' },
  { id: 2, name: 'В работе' },
  { id: 3, name: 'Договор заключён' },
];

export function saveContact(
  fields: Field[],
  values: Values,
  author: string,
  previous?: Contact,
  statusId: number | null = null,
): Contact {
  const at = new Date().toISOString();
  const status = demoStatuses.find((item) => item.id === statusId) ?? null;
  const statusName = status?.name ?? null;
  if (!previous)
    return {
      id: crypto.randomUUID(),
      values,
      history: [{ at, author, action: 'created' }],
      statusId,
      statusName,
    };
  const changes = changedFields(fields, previous.values, values);
  const statusChanged = (previous.statusId ?? null) !== (statusId ?? null);
  if (!changes.length && !statusChanged) return previous;
  // Название на момент правки остаётся в истории и после переименования поля.
  const entries: Entry[] = changes.map(({ id, title, format }) => ({
    at,
    author,
    action: 'changed',
    field: { id, title, format },
    before: previous.values[id] ?? '',
    after: values[id] ?? '',
  }));
  if (statusChanged)
    entries.push({
      at,
      author,
      action: 'changed',
      field: { id: 'status', title: 'Статус', format: 'select' },
      before: previous.statusName ?? '',
      after: statusName ?? '',
    });
  return {
    ...previous,
    values,
    statusId,
    statusName,
    history: [...entries, ...previous.history],
  };
}

export type Demo = CardLayout & { currentManager?: string };
function sampleTime(daysAgo: number, hour: number, minute: number) {
  const date = new Date();
  date.setDate(date.getDate() - daysAgo);
  date.setHours(hour, minute, 0, 0);
  return date.toISOString();
}
function created(daysAgo: number): Entry {
  return { at: sampleTime(daysAgo, 9, 15), author: demoManagers[1], action: 'created' };
}

export const example: Demo = {
  fields: [
    ...core,
    { id: 'manager', title: 'Ответственный', format: 'text' },
    { id: 'beds', title: 'Количество мест', format: 'number' },
    { id: 'meeting', title: 'Дата встречи', format: 'date' },
  ],
  contacts: [
    {
      id: '1',
      history: [
        {
          at: sampleTime(1, 17, 10),
          author: demoManagers[0],
          action: 'message',
          text: 'Встречу подтвердили. Подготовить расчёт на 24 места.',
        },
        {
          at: sampleTime(1, 16, 42),
          author: demoManagers[0],
          action: 'changed',
          field: { id: 'stage', format: 'select', title: 'Статус' },
          before: 'Новый',
          after: 'В работе',
        },
        {
          at: sampleTime(1, 13, 28),
          author: demoManagers[2],
          action: 'changed',
          field: { id: 'phone', format: 'tel', title: 'Телефон' },
          before: '+7 (900) 000-01-02',
          after: '+7 (900) 000-01-03',
        },
        {
          at: sampleTime(2, 11, 45),
          author: demoManagers[0],
          action: 'changed',
          field: { id: 'beds', format: 'number', title: 'Количество мест' },
          before: '16',
          after: '24',
        },
        {
          at: sampleTime(2, 9, 51),
          author: demoManagers[1],
          action: 'changed',
          field: { id: 'manager', format: 'text', title: 'Ответственный' },
          before: '',
          after: 'Ольга Орлова',
        },
        created(2),
      ],
      statusId: 2,
      statusName: 'В работе',
      values: {
        name: 'Соколова Анна Игоревна',
        phone: '+7 (900) 000-01-03',
        email: 'sokolova@example.org',
        manager: 'Ольга Орлова',
        beds: '24',
        meeting: '2026-12-29',
      },
    },
    {
      id: '2',
      history: [created(2)],
      statusId: 3,
      statusName: 'Договор заключён',
      values: {
        name: 'Орлов Михаил Петрович',
        phone: '+7 (900) 000-02-04',
        email: 'orlov@example.org',
        manager: 'Павел Морозов',
        beds: '68',
        meeting: '2026-12-17',
      },
    },
    {
      id: '3',
      history: [created(3)],
      statusId: 1,
      statusName: 'Новый',
      values: {
        name: 'Поляков Максим Олегович',
        phone: '+7 (900) 000-03-05',
        email: 'polyakov@example.org',
        manager: 'Ольга Орлова',
        beds: '15',
      },
    },
    {
      id: '4',
      history: [created(4)],
      statusId: 2,
      statusName: 'В работе',
      values: {
        name: 'Зайцева Елена Николаевна',
        phone: '+7 (900) 000-04-06',
        email: 'zaitseva@example.org',
        manager: 'Павел Морозов',
        beds: '32',
        meeting: '2026-12-27',
      },
    },
    {
      id: '5',
      history: [created(5)],
      statusId: 1,
      statusName: 'Новый',
      values: {
        name: 'Миронова Вера Петровна',
        phone: '+7 (900) 000-05-07',
        email: 'mironova@example.org',
        beds: '8',
      },
    },
  ],
};

// Макет живёт только в этой вкладке браузера, без запросов к CRM.
export const storageKey = 'domovoy.crm-cards-lab.v3';
export function loadDemo(): Demo {
  try {
    const saved = sessionStorage.getItem(storageKey);
    if (saved) return JSON.parse(saved);
    const previous = sessionStorage.getItem('domovoy.crm-cards-lab.v1');
    if (previous) {
      const old = JSON.parse(previous) as Demo;
      const fields = old.fields
        .filter((field) => field.id !== 'inn' && field.id !== 'company' && field.id !== 'stage')
        .map(({ id, title, format, options }) => ({ id, title, format, options }));
      const contacts = old.contacts
        .filter((contact) => contact.values.name)
        .map(({ id, values }) => {
          const rest = { ...values };
          delete rest.stage;
          return { id, values: rest, history: [] };
        });
      if (contacts.length) return { fields, contacts };
    }
  } catch {
    /* В приватном режиме можно работать без хранилища. */
  }
  return example;
}
