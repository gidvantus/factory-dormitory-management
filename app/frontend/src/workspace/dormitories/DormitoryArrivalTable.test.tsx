import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ExchangePermissionsContext } from '../../auth/exchangePermissions';
import { personnelApi } from '../../api/personnel';
import { DormitoryArrivalTable } from './DormitoryArrivalTable';
import { ColumnsContext } from './tableColumnsContext';
import { defaultTabOptions } from './customTabOptions';
import { mockFetch } from '../../test/mockFetch';
import type { CustomTab, DormitoryArrivalRow, TableColumn } from '../../api/client';

afterEach(() => vi.unstubAllGlobals());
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

function renderArrivalTable(rows: DormitoryArrivalRow[], personnelEnabled?: boolean): void {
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
    </ColumnsContext.Provider>
  );
  render(
    personnelEnabled === undefined ? (
      table
    ) : (
      <ExchangePermissionsContext.Provider
        value={{
          import_enabled: true,
          export_enabled: true,
          personnel_enabled: personnelEnabled,
        }}
      >
        {table}
      </ExchangePermissionsContext.Provider>
    ),
  );
}

const linkedRow: DormitoryArrivalRow = {
  id: 'plan:linked',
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
