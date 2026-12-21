import { afterEach, beforeEach, expect, it } from 'vitest';
import { personnelApi } from '../../api/personnel';
import { installSandboxApis } from '../constructor-sandbox/api';
import { installProjectPersonnelApis, PROJECT_DATA_KEY, projectStore } from './projectApi';

let restore = () => {};
beforeEach(() => localStorage.removeItem(PROJECT_DATA_KEY));
afterEach(() => restore());
it('штатные заезды используют изолированную неделю, сохраняют правки и проверяют ревизию', async () => {
  const { store, details } = projectStore();
  const base = installSandboxApis(store);
  const local = installProjectPersonnelApis(store, details);
  restore = () => {
    local();
    base();
  };
  const data = await personnelApi.arrivals({ from: '2026-11-02', to: '2026-11-08' }, 1);
  expect(data.arrival_plans).toHaveLength(1);
  expect(data.arrival_settings?.revision).toBe(0);
  const original = data.arrival_plans[0];
  const saved = await personnelApi.updateArrival(original.id, { ...original, date: '2026-11-04' });
  expect(saved.revision).toBe(original.revision + 1);
  await expect(
    personnelApi.updateArrival(original.id, { ...original, date: '2026-11-05' }),
  ).rejects.toThrow('уже изменилась');
  expect(
    (await personnelApi.arrivals({ from: '2026-11-02', to: '2026-11-03' })).arrival_plans,
  ).toEqual([]);
  const settings = await personnelApi.arrivalSettings();
  expect((await personnelApi.saveArrivalSettings({ ...settings })).revision).toBe(1);
});
it('изменение заезда сохраняет отметку коменданта', async () => {
  const { store, details } = projectStore();
  restore = installProjectPersonnelApis(store, details);
  const original = store.personnel.arrival_plans[0];
  const person = original.people![0];
  original.workflow = {
    [person.id]: {
      status: 'arrived',
      arrived_on: original.date,
      origin: null,
      destination: null,
      resident: null,
      employee_id: null,
      history: [],
      settlement: null,
    },
  };
  const saved = await personnelApi.updateArrival(original.id, {
    dormitory_id: original.dormitory_id,
    revision: original.revision,
    date: original.date,
    names: original.names,
    count: original.count,
    people: original.people,
    custom_values: { comment: 'Встречаем у входа' },
  });
  expect((await personnelApi.arrival(saved.id)).workflow?.[person.id].status).toBe('arrived');
});
