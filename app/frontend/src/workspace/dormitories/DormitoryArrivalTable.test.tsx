import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ExchangePermissionsContext } from '../../auth/exchangePermissions';
import { personnelApi } from '../../api/personnel';
import { api, ApiError } from '../../api/client';
import { DormitoryArrivalTable } from './DormitoryArrivalTable';
import { ColumnsContext } from './tableColumnsContext';
import { defaultTabOptions } from './customTabOptions';
import { mockFetch } from '../../test/mockFetch';
import type { CustomTab, DormitoryArrivalRow, TableColumn } from '../../api/client';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const tab: CustomTab = {
  id: 2,
  dormitory_id: 37,
  name: 'Заезды',
  table_key: 'custom_2',
  table_created: true,
  is_active: true,
  has_data: false,
  delete_block_reason: null,
  options: {
    ...defaultTabOptions,
    data_source: 'arrival_plan',
    period_mode: 'month',
    arrival_columns: { '1': 'full_name', '2': 'date', '3': 'status' },
  },
};
const columns: TableColumn[] = ['ФИО', 'Дата', 'Статус'].map((name, index) => ({
  id: index + 1,
  table_key: 'custom_2',
  name,
  kind: index === 1 ? 'date' : 'text',
  archived: false,
  position: index,
  options: [],
  builtin_key: null,
}));

it('перечитывает актуальный статус, передаёт выбранные даты и убирает ручной ввод', async () => {
  let status = 'Ожидается';
  const fetch = mockFetch((url) =>
    url.includes('arrival-rows')
      ? {
          status: 200,
          body: [
            {
              id: 'plan:person',
              date: '2026-11-15',
              custom_values: { '1': 'Иван Петров', '2': '2026-11-15', '3': status },
            },
          ],
        }
      : {
          status: 200,
          body: {
            revision: 0,
            state: { rows: [], columns: [], row_colors: {}, column_colors: {} },
          },
        },
  );
  render(
    <ColumnsContext.Provider
      value={{
        dormitoryId: '37',
        table: 'custom_2',
        columns,
        loading: false,
        error: '',
        reload: vi.fn(),
        edit: vi.fn(),
        values: {},
        saved: vi.fn(),
        trackSave: (_key, promise) => promise,
        waitForRowSaves: async () => {},
      }}
    >
      <DormitoryArrivalTable
        dormitoryId="37"
        tab={tab}
        range={{ from: '2026-11-01', to: '2026-11-30' }}
      />
    </ColumnsContext.Provider>,
  );
  expect(await screen.findByText('Иван Петров')).toBeInTheDocument();
  expect(screen.getByText('15.11.2026')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Добавить строку' })).not.toBeInTheDocument();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(
    fetch.mock.calls.some(([url]) =>
      String(url).endsWith('/tabs/2/arrival-rows?from=2026-11-01&to=2026-11-30&page=1'),
    ),
  ).toBe(true);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Обновить' })).toBeEnabled());
  status = 'Не приехал';
  fireEvent.click(screen.getByRole('button', { name: 'Обновить' }));
  expect(await screen.findByText('Не приехал')).toBeInTheDocument();
  expect(screen.queryByText('Ожидается')).not.toBeInTheDocument();
});

function renderArrivalTable(
  rows: DormitoryArrivalRow[],
  personnelEnabled?: boolean,
  tableColumns = columns,
  settingsEnabled = true,
): void {
  mockFetch((url) =>
    url.includes('arrival-rows')
      ? { status: 200, body: rows }
      : {
          status: 200,
          body: {
            revision: 0,
            state: { rows: [], columns: [], row_colors: {}, column_colors: {} },
          },
        },
  );
  const table = (
    <ColumnsContext.Provider
      value={{
        dormitoryId: '37',
        table: 'custom_2',
        columns: tableColumns,
        loading: false,
        error: '',
        reload: vi.fn(),
        edit: vi.fn(),
        values: {},
        saved: vi.fn(),
        trackSave: (_key, promise) => promise,
        waitForRowSaves: async () => {},
      }}
    >
      <DormitoryArrivalTable
        dormitoryId="37"
        tab={tab}
        range={{ from: '2026-11-01', to: '2026-11-30' }}
      />
    </ColumnsContext.Provider>
  );
  render(
    personnelEnabled === undefined ? (
      table
    ) : (
      <ExchangePermissionsContext.Provider
        value={{
          import: 'edit',
          export: 'edit',
          personnel: personnelEnabled === false ? 'none' : 'edit',
          personnel_card: personnelEnabled === false ? 'none' : 'edit',
          table_settings: settingsEnabled ? 'edit' : 'none',
        }}
      >
        {table}
      </ExchangePermissionsContext.Provider>
    ),
  );
}

const linkedRow: DormitoryArrivalRow = {
  id: 'plan:linked',
  plan_id: 'plan',
  person_id: 'linked',
  revision: 3,
  has_name: true,
  status: 'expected',
  date: '2026-11-15',
  employee_id: 'emp-1',
  custom_values: { '1': 'Соколов Алексей Петрович', '2': '2026-11-15', '3': 'Ожидается' },
};
const manualRow: DormitoryArrivalRow = {
  id: 'plan:manual',
  date: '2026-11-16',
  employee_id: null,
  custom_values: { '1': 'Ручной Иван', '2': '2026-11-16', '3': 'Ожидается' },
};

it('показывает Т/н и телефон из карточки без округления в старых числовых столбцах', async () => {
  const extra = ['Т/н', 'Телефон', 'Кол-во смен'].map((name, index) => ({
    ...columns[0],
    id: index + 4,
    name,
    position: index + 3,
    kind: 'number' as const,
  }));
  renderArrivalTable(
    [
      {
        ...linkedRow,
        employee_columns: ['4', '5'],
        custom_values: {
          ...linkedRow.custom_values,
          '4': '00042',
          '5': '+71111111111',
          '6': '11.9',
        },
      },
    ],
    true,
    [...columns, ...extra],
  );
  expect(await screen.findByText('00042')).toBeInTheDocument();
  expect(screen.getByText('+71111111111')).toBeInTheDocument();
  expect(screen.getByText('12')).toBeInTheDocument();
});

it('показывает ссылку на карточку для строки с employee_id и текст для ручной строки', async () => {
  renderArrivalTable([linkedRow, manualRow]);
  const link = await screen.findByTestId('arrival-employee-link-plan:linked');
  expect(link).toHaveTextContent('Соколов Алексей Петрович');
  expect(link.tagName).toBe('A');
  expect(screen.getByTestId('arrival-name-plan:manual')).toHaveTextContent('Ручной Иван');
  expect(screen.queryByTestId('arrival-employee-link-plan:manual')).not.toBeInTheDocument();
});

it('открывает карточку по ссылке на сотрудника', async () => {
  const employee = {
    id: 'emp-1',
    full_name: 'Соколов Алексей Петрович',
    personnel_number: 'Т-1',
    phone: null,
    member_ids: ['emp-1'],
    identity_status: 'confirmed' as const,
    current: [],
    sources: [],
    history_dormitory_ids: [],
    variants: {},
  };
  const profile = vi.spyOn(personnelApi, 'profile').mockResolvedValue({
    employee,
    dormitories: [],
    detail: { employee_id: 'emp-1', notes: [], events: [], merges: [] },
  });
  renderArrivalTable([linkedRow], true);
  const link = await screen.findByTestId('arrival-employee-link-plan:linked');
  fireEvent.click(link);
  expect(await screen.findByTestId('personnel-profile')).toBeInTheDocument();
  expect(profile).toHaveBeenCalledWith({ employeeId: 'emp-1' }, expect.any(AbortSignal));
});

it('не делает ссылку при выключенном разделе персонала', async () => {
  renderArrivalTable([linkedRow], false);
  expect(await screen.findByTestId('arrival-name-plan:linked')).toHaveTextContent(
    'Соколов Алексей Петрович',
  );
  expect(screen.queryByTestId('arrival-employee-link-plan:linked')).not.toBeInTheDocument();
});

it('позволяет коменданту отметить неявку и затем подтвердить поздний приезд', async () => {
  const rows = [linkedRow];
  const mark = vi
    .spyOn(api, 'markDormitoryArrival')
    .mockImplementation(async (_id, _tab, row, status) => {
      rows[0] = {
        ...row,
        status,
        revision: (row.revision ?? 0) + 1,
        custom_values: {
          ...row.custom_values,
          '3': status === 'arrived' ? 'Приехал' : 'Не приехал',
        },
      };
    });
  renderArrivalTable(rows, false, columns, false);
  expect(await screen.findByText('Ожидается')).toBeInTheDocument();
  expect(screen.queryByText('Перенести')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Не приехал' }));
  await waitFor(() =>
    expect(screen.queryByRole('button', { name: 'Не приехал' })).not.toBeInTheDocument(),
  );
  expect(mark).toHaveBeenCalledWith('37', 2, linkedRow, 'no_show');
  expect(screen.getByText('Не приехал')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Приехал' }));
  expect(await screen.findByText(/запись добавлена в «Приток»/)).toBeInTheDocument();
  expect(mark).toHaveBeenCalledWith('37', 2, expect.objectContaining({ revision: 4 }), 'arrived');
  await waitFor(() =>
    expect(screen.queryByRole('button', { name: 'Приехал' })).not.toBeInTheDocument(),
  );
  expect(screen.getByText('Приехал')).toBeInTheDocument();
});

it('показывает отмену из Персонала без действий коменданта', async () => {
  renderArrivalTable([
    {
      ...linkedRow,
      status: 'cancelled',
      custom_values: { ...linkedRow.custom_values, '3': 'Отменил приезд' },
    },
  ]);
  expect(await screen.findByText('Отменил приезд')).toBeVisible();
  expect(screen.queryByRole('button', { name: /^(Приехал|Не приехал)$/ })).toBeNull();
});

it('сохраняет соответствие перед повторной отправкой приезда', async () => {
  const mark = vi
    .spyOn(api, 'markDormitoryArrival')
    .mockRejectedValueOnce(
      new ApiError(409, 'Настройте перенос смен', false, { code: 'arrival_mapping' }),
    )
    .mockResolvedValue(undefined);
  vi.spyOn(api, 'arrivalInflowMap').mockResolvedValue({
    revision: 'mapping-1',
    fields: [
      { id: 'full_name', label: 'ФИО', system: 'ФИО', kind: 'text', target_id: null, targets: [] },
      {
        id: 'person:shifts',
        label: 'Смены',
        system: null,
        kind: 'number',
        target_id: null,
        targets: [{ id: 18, name: 'Смен на вахте', kind: 'number' }],
      },
    ],
  });
  const save = vi.spyOn(api, 'saveArrivalInflowMap').mockResolvedValue(undefined);
  renderArrivalTable([linkedRow]);
  fireEvent.click(await screen.findByRole('button', { name: 'Приехал' }));
  const select = await screen.findByLabelText('Столбец Притока для «Смены»');
  expect(screen.getByText('Ожидается')).toBeInTheDocument();
  fireEvent.change(select, { target: { value: '18' } });
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить и добавить в Приток' }));
  await waitFor(() => expect(mark).toHaveBeenCalledTimes(2));
  expect(save).toHaveBeenCalledWith('37', 2, 'mapping-1', { full_name: null, 'person:shifts': 18 });
  expect(screen.queryByTestId('arrival-inflow-dialog')).not.toBeInTheDocument();
});

it('не даёт менять настройки переноса без соответствующего права', async () => {
  vi.spyOn(api, 'markDormitoryArrival').mockRejectedValue(
    new ApiError(409, 'Проверьте поля.', false, { code: 'arrival_mapping' }),
  );
  renderArrivalTable([linkedRow], false, columns, false);
  fireEvent.click(await screen.findByRole('button', { name: 'Приехал' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Статус не изменился');
  expect(screen.queryByTestId('arrival-inflow-dialog')).not.toBeInTheDocument();
});
