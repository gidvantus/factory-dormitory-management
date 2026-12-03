import { beforeEach, describe, expect, it, vi } from 'vitest';

import { request, requestBlob } from './client';
import type { DateRange } from '../workspace/dashboard/dates';
import { personnelApi } from './personnel';

vi.mock('./client', () => ({
  request: vi.fn(() => Promise.resolve({})),
  requestBlob: vi.fn(() => Promise.resolve(new Blob())),
}));

const requestMock = vi.mocked(request);
const requestBlobMock = vi.mocked(requestBlob);

function lastCall(): { url: string; init: RequestInit | undefined } {
  const [url, init] = requestMock.mock.calls.at(-1)!;
  return { url, init };
}

function lastUrl(): URL {
  return new URL(lastCall().url, 'http://test');
}

beforeEach(() => {
  requestMock.mockClear();
  requestBlobMock.mockClear();
});

describe('personnelApi.arrivals', () => {
  it('передаёт диапазон и общежитие строкой запроса', async () => {
    await personnelApi.arrivals({ from: '2026-11-01', to: '2026-11-30' }, 4);

    const { url, init } = lastCall();
    expect(url).toBe('/personnel/arrivals?from=2026-11-01&to=2026-11-30&dormitory_id=4');
    expect(init?.method).toBeUndefined();
  });

  it('без диапазона и общежития оставляет пустую строку запроса', async () => {
    await personnelApi.arrivals();

    expect(lastCall().url).toBe('/personnel/arrivals?');
  });
});

describe('personnelApi.workspace', () => {
  it('без опций запрашивает полную поверхность', async () => {
    await personnelApi.workspace();

    expect(lastCall().url).toBe('/personnel');
  });

  it('передаёт employees=none, общежитие, срок и период', async () => {
    const period: DateRange = { from: '2026-11-01', to: '2026-11-20' };
    await personnelApi.workspace(undefined, {
      employees: 'none',
      dormitory: 7,
      days: 30,
      period,
    });

    const url = lastUrl();
    expect(url.pathname).toBe('/personnel');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      employees: 'none',
      dormitory: '7',
      days: '30',
      period_from: '2026-11-01',
      period_to: '2026-11-20',
    });
  });

  it('собирает только заданные опции', async () => {
    await personnelApi.workspace(undefined, { days: 0, employees: 'full' });

    const url = lastUrl();
    expect(Object.fromEntries(url.searchParams)).toEqual({ days: '0' });
  });
});

describe('personnelApi.employees', () => {
  it('кодирует условия страницы, повторяет scope и отдельные фильтры', async () => {
    await personnelApi.employees({
      filter: 'ending',
      dormitory: 5,
      scope: [5, 6],
      days: 14,
      period: { from: '2026-11-01', to: '2026-11-15' },
      query: '  Иванов ',
      column_filters: [{ field: 'phone', operator: 'contains', value: '912' }],
      page: 2,
      per_page: 25,
    });

    const url = lastUrl();
    expect(url.pathname).toBe('/personnel/employees');
    expect(url.searchParams.getAll('scope')).toEqual(['5', '6']);
    expect(url.searchParams.get('filter')).toBe('ending');
    expect(url.searchParams.get('dormitory')).toBe('5');
    expect(url.searchParams.get('days')).toBe('14');
    expect(url.searchParams.get('query')).toBe('Иванов');
    expect(url.searchParams.get('period_from')).toBe('2026-11-01');
    expect(url.searchParams.get('period_to')).toBe('2026-11-15');
    expect(JSON.parse(url.searchParams.get('column_filters')!)).toEqual([
      { field: 'phone', operator: 'contains', value: '912' },
    ]);
    expect(url.searchParams.get('page')).toBe('2');
    expect(url.searchParams.get('per_page')).toBe('25');
  });

  it('пропускает пустые необязательные условия', async () => {
    await personnelApi.employees({
      filter: 'all',
      dormitory: null,
      scope: [],
      days: 7,
      query: '   ',
      page: 1,
      per_page: 50,
    });

    const url = lastUrl();
    expect(url.searchParams.has('dormitory')).toBe(false);
    expect(url.searchParams.has('query')).toBe(false);
    expect(url.searchParams.has('period_from')).toBe(false);
    expect(url.searchParams.has('column_filters')).toBe(false);
  });
});

describe('personnelApi.finishedShifts', () => {
  it('передаёт период, общежитие и очищенный поиск', async () => {
    await personnelApi.finishedShifts({
      period: { from: '2026-10-01', to: '2026-10-31' },
      dormitory: 9,
      query: '  Петров ',
      page: 3,
    });

    const url = lastUrl();
    expect(url.pathname).toBe('/personnel/finished-shifts');
    expect(url.searchParams.get('from')).toBe('2026-10-01');
    expect(url.searchParams.get('to')).toBe('2026-10-31');
    expect(url.searchParams.get('page')).toBe('3');
    expect(url.searchParams.get('dormitory')).toBe('9');
    expect(url.searchParams.get('query')).toBe('Петров');
  });

  it('без общежития и поиска их не передаёт', async () => {
    await personnelApi.finishedShifts({
      period: { from: '2026-10-01', to: '2026-10-31' },
      dormitory: null,
      query: '   ',
      page: 1,
    });

    const url = lastUrl();
    expect(url.searchParams.has('dormitory')).toBe(false);
    expect(url.searchParams.has('query')).toBe(false);
  });
});

describe('personnelApi: пути и тела методов', () => {
  it('detail кодирует идентификатор сотрудника', async () => {
    await personnelApi.detail('Ivanov Ivan/1');

    expect(lastCall().url).toBe('/personnel/employees/Ivanov%20Ivan%2F1');
  });

  it('profile по id идёт GET-ом, по имени — POST-ом с телом', async () => {
    await personnelApi.profile({ employeeId: 'e 1' });
    expect(lastCall().url).toBe('/personnel/employees/e%201/profile');

    await personnelApi.profile({ fullName: 'Иванов' });
    const { url, init } = lastCall();
    expect(url).toBe('/personnel/employee-profile/by-name');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({ full_name: 'Иванов' });
  });

  it('check отправляет поля личности POST-ом', async () => {
    const fields = { full_name: 'Иванов', personnel_number: '7', phone: null };
    await personnelApi.check(fields);

    const { url, init } = lastCall();
    expect(url).toBe('/personnel/check');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual(fields);
  });

  it('cards и employeeBySource читают реестр и привязку строки', async () => {
    await personnelApi.cards();
    expect(lastCall().url).toBe('/personnel/cards');

    await personnelApi.employeeBySource(3, 'custom_12', 8);
    const url = lastUrl();
    expect(url.pathname).toBe('/personnel/employees/by-source');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      dormitory_id: '3',
      table_key: 'custom_12',
      row_id: '8',
    });
  });

  it('createRecord собирает тело с entry_columns и без', async () => {
    const identity = {
      mode: 'new' as const,
      employee_id: null,
      check_token: 'token',
      full_name: 'Иванов',
      personnel_number: null,
      phone: null,
    };

    await personnelApi.createRecord(1, 'residents', identity, { '10': 'значение' });
    const first = lastCall();
    expect(first.url).toBe('/personnel/records');
    expect(first.init?.method).toBe('POST');
    expect(JSON.parse(String(first.init?.body))).toEqual({
      dormitory_id: 1,
      table_key: 'residents',
      identity,
      values: { '10': 'значение' },
    });

    await personnelApi.createRecord(1, 'residents', identity, {}, { full_name: 10 });
    const second = lastCall();
    expect(JSON.parse(String(second.init?.body)).entry_columns).toEqual({ full_name: 10 });
  });

  it('link отправляет привязку строки к карточке', async () => {
    await personnelApi.link(2, 'inflow', 44, {
      mode: 'existing',
      employee_id: 'e1',
      check_token: 't',
      full_name: null,
      personnel_number: null,
      phone: null,
    });

    const { url, init } = lastCall();
    expect(url).toBe('/personnel/link');
    expect(JSON.parse(String(init?.body))).toMatchObject({
      dormitory_id: 2,
      table_key: 'inflow',
      row_id: 44,
    });
  });

  it('updateEmployee и addNote правят карточку и заметки', async () => {
    await personnelApi.updateEmployee('e1', {
      full_name: 'Иванов',
      personnel_number: '1',
      phone: null,
      identity_status: 'confirmed',
    });
    expect(lastCall().url).toBe('/personnel/employees/e1');
    expect(lastCall().init?.method).toBe('PATCH');

    await personnelApi.addNote('e1', 'текст');
    expect(lastCall().url).toBe('/personnel/employees/e1/notes');
    expect(lastCall().init?.method).toBe('POST');
    expect(JSON.parse(String(lastCall().init?.body))).toEqual({ text: 'текст' });
  });

  it('arrival-ручки бьют в свои адреса', async () => {
    const arrival = {
      dormitory_id: 1,
      date: '2026-11-24',
      count: 1,
      names: ['Иванов'],
      custom_values: {},
    };

    await personnelApi.createArrival(arrival);
    expect(lastCall().url).toBe('/personnel/arrivals');
    expect(lastCall().init?.method).toBe('POST');

    await personnelApi.arrivalSettings();
    expect(lastCall().url).toBe('/personnel/arrivals/settings');

    await personnelApi.saveArrivalSettings({ fields: [], revision: 2 } as never);
    expect(lastCall().url).toBe('/personnel/arrivals/settings');
    expect(lastCall().init?.method).toBe('PUT');

    await personnelApi.updateArrival('p1', { ...arrival, revision: 3 });
    expect(lastCall().url).toBe('/personnel/arrivals/p1');
    expect(lastCall().init?.method).toBe('PUT');

    await personnelApi.deleteArrival('p1', 3);
    expect(lastCall().url).toBe('/personnel/arrivals/p1?revision=3');
    expect(lastCall().init?.method).toBe('DELETE');

    await personnelApi.arrival('p 1');
    expect(lastCall().url).toBe('/personnel/arrivals/p 1');
  });

  it('addEmployeeToArrival кодирует сотрудника', async () => {
    await personnelApi.addEmployeeToArrival('e/1', { date: '2026-11-24', dormitory_id: 1 });

    const { url, init } = lastCall();
    expect(url).toBe('/personnel/arrivals/from-employee/e%2F1');
    expect(JSON.parse(String(init?.body))).toEqual({ date: '2026-11-24', dormitory_id: 1 });
  });

  it('markArrival и moveArrival меняют статус и дату человека в плане', async () => {
    await personnelApi.markArrival('p1', 'person1', 'arrived', 5);
    let { url, init } = lastCall();
    expect(url).toBe('/personnel/arrivals/p1/people/person1/status');
    expect(JSON.parse(String(init?.body))).toEqual({ status: 'arrived', revision: 5 });

    await personnelApi.moveArrival('p1', 'person1', '2026-11-25', 6);
    ({ url, init } = lastCall());
    expect(url).toBe('/personnel/arrivals/p1/people/person1/move');
    expect(JSON.parse(String(init?.body))).toEqual({ date: '2026-11-25', revision: 6 });
  });

  it('undoMerge, preferences, binding и saveBinding', async () => {
    await personnelApi.undoMerge('m1');
    expect(lastCall().url).toBe('/personnel/merges/m1/undo');

    await personnelApi.preferences({ revision: 1, blocks: null, lists: [] });
    expect(lastCall().url).toBe('/personnel/preferences');
    expect(lastCall().init?.method).toBe('PUT');

    await personnelApi.binding('e1', 'residents');
    expect(lastCall().url).toBe('/personnel/bindings/e1/residents');

    await personnelApi.saveBinding('e1', 'residents', { full_name: 3 });
    expect(lastCall().url).toBe('/personnel/bindings/e1/residents');
    expect(JSON.parse(String(lastCall().init?.body))).toEqual({ fields: { full_name: 3 } });

    await personnelApi.saveBinding('e1', 'residents', {}, true);
    expect(JSON.parse(String(lastCall().init?.body))).toEqual({
      fields: {},
      convert_phone_to_text: true,
    });
  });

  it('exportSelected отдаёт блоб и тело выбранных колонок', async () => {
    await personnelApi.exportSelected('Отчёт', ['e1'], [[1, 2]]);

    expect(requestBlobMock).toHaveBeenCalledWith('/personnel/export', {
      method: 'POST',
      body: JSON.stringify({ name: 'Отчёт', employee_ids: ['e1'], columns: [[1, 2]] }),
    });
  });
});
