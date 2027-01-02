export const formats = {
  text: 'Текст',
  textarea: 'Многострочный текст',
  number: 'Число',
  date: 'Дата',
  tel: 'Телефон',
  email: 'Email',
  select: 'Выпадающий список',
  checkbox: 'Флажок',
};

export type Field = {
  id: string;
  title: string;
  format: keyof typeof formats;
  options?: string[];
};
export type Values = Record<string, string>;
export type Entry = { at: string; author?: string } & (
  | {
      action: 'created';
    }
  | { action: 'archived' }
  | { action: 'restored' }
  | {
      action: 'message';
      author: string;
      text: string;
    }
  | {
      action: 'changed';
      field: Pick<Field, 'title' | 'format' | 'id'>;
      before: string;
      after: string;
    }
);
export type Contact = {
  id: string;
  values: Values;
  history: Entry[];
  statusId?: number | null;
  statusName?: string | null;
  responsibleUserId?: number | null;
  responsibleName?: string | null;
};
export type CardDraft = {
  values: Values;
  statusId: number | null;
  responsibleUserId: number | null;
  responsibleName: string | null;
};

export function changedFields(fields: Field[], previous: Values, next: Values) {
  return fields.filter(({ id }) => (previous[id] ?? '') !== (next[id] ?? ''));
}

export type CardLayout = { fields: Field[]; contacts: Contact[]; tileFieldIds?: string[] };

export const maxTileExtras = 2;
export const fixedOnTile = (field: Field) => field.id === 'name';

export function tileExtras(fields: Field[], ids: string[] = ['phone', 'email']) {
  return fields
    .filter((field) => !fixedOnTile(field) && ids.includes(field.id))
    .slice(0, maxTileExtras);
}

export const core: Field[] = [
  { id: 'name', title: 'ФИО', format: 'text' },
  { id: 'phone', title: 'Телефон', format: 'tel' },
  { id: 'email', title: 'Email', format: 'email' },
];

export const contactName = (person: Contact) => person.values.name;
export const normal = (value: string) => value.trim().replace(/\s+/g, ' ').toLocaleLowerCase('ru');
export const isCore = (field: Field) => core.some((base) => base.id === field.id);

export function fieldError(field: Field, fields: Field[]) {
  if (!normal(field.title)) return 'Введите название поля';
  if (fields.some((other) => other.id !== field.id && normal(other.title) === normal(field.title)))
    return 'Поле с таким названием уже есть';
  if (field.format === 'select' && !field.options?.length) return 'Добавьте хотя бы один вариант';
  return '';
}

export function displayValue(field: Pick<Field, 'format'>, raw: string | undefined) {
  if (!raw) return '—';
  if (field.format === 'date') return raw.split('-').reverse().join('.');
  if (field.format === 'checkbox') return raw === 'yes' ? 'Да' : 'Нет';
  if (field.format === 'number')
    return Number(raw).toLocaleString('ru-RU', { maximumFractionDigits: 12 });
  return raw;
}
