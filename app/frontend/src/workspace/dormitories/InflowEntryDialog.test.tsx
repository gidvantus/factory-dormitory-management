import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '../../api/client';
import type { InflowEntryForm, InflowRow, TableColumn } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import { InflowEntryDialog } from './InflowEntryDialog';

afterEach(() => vi.restoreAllMocks());

const column = (
  id: number,
  name: string,
  kind: TableColumn['kind'],
  builtin_key: string | null = null,
): TableColumn => ({
  id,
  name,
  kind,
  builtin_key,
  table_key: 'residents',
  position: id,
  archived: false,
  options: [],
});
const form: InflowEntryForm = {
  schema_token: 'a'.repeat(64),
  month: '2026-10-01',
  identity_columns: { full_name: 1, phone: 2 },
  hostels: [{ id: 6, name: 'Корпус 1' }],
  columns: [
    column(1, 'Имя сотрудника', 'text', 'full_name'),
    column(2, 'Телефон для связи', 'text', 'phone'),
    column(3, 'Корпус', 'hostel', 'hostel_id'),
    column(4, 'Начало вахты', 'date', 'shift_start'),
    column(5, 'Конец вахты', 'date', 'shift_end'),
    column(6, 'Комната', 'text'),
    column(7, 'Размер', 'number'),
    column(8, 'Допуск', 'checkbox'),
    { ...column(9, 'Отдел', 'select'), options: [{ id: 'shop', label: 'Цех', archived: false }] },
  ],
};
const employee = {
  id: '00000000-0000-4000-8000-000000000001',
  full_name: 'Иванов Иван',
  personnel_number: 'T-1',
  phone: '+79001234567',
  identity_status: 'confirmed' as const,
  member_ids: ['00000000-0000-4000-8000-000000000001'],
  current: [],
  sources: [],
  history_dormitory_ids: [7],
  variants: {},
};
const result: InflowRow = {
  id: 10,
  employee_id: employee.id,
  full_name: 'Иванов Иван',
  personnel_number: null,
  settlement_date: null,
  citizenship: null,
  notes: null,
  shift_count: null,
};

function renderDialog(): ReturnType<typeof render> {
  return render(
    <InflowEntryDialog dormitoryId="7" month="2026-10-01" onClose={vi.fn()} onSaved={vi.fn()} />,
  );
}

async function pickEmployee(): Promise<HTMLElement> {
  const user = userEvent.setup();
  const picker = await screen.findByTestId('employee-picker');
  await user.type(within(picker).getByTestId('employee-picker-search'), 'Иванов');
  await waitFor(() => expect(within(picker).getByText('Иванов Иван')).toBeInTheDocument());
  return picker;
}

it('отправляет действующие поля вместе с выбранной карточкой', async () => {
  vi.spyOn(api, 'inflowEntryForm').mockResolvedValue(form);
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [employee],
    total: 1,
    page: 1,
    per_page: 20,
    pages: 1,
  });
  const create = vi.spyOn(api, 'createInflowEntry').mockResolvedValue(result);
  renderDialog();
  const user = userEvent.setup();
  const picker = await pickEmployee();
  expect(within(picker).queryByLabelText('Табельный номер')).not.toBeInTheDocument();
  expect(within(picker).getByLabelText('Имя сотрудника')).toBeDisabled();
  expect(within(picker).getByLabelText('Телефон для связи')).toBeDisabled();
  await user.selectOptions(within(picker).getByLabelText('Корпус'), '6');
  fireEvent.change(within(picker).getByLabelText('Начало вахты'), {
    target: { value: '2026-10-15' },
  });
  fireEvent.change(within(picker).getByLabelText('Конец вахты'), {
    target: { value: '2026-11-14' },
  });
  await user.type(within(picker).getByLabelText('Комната'), '205');
  await user.type(within(picker).getByLabelText('Размер'), '42.5');
  await user.click(within(picker).getByLabelText('Допуск'));
  await user.selectOptions(within(picker).getByLabelText('Отдел'), 'shop');
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() =>
    expect(create).toHaveBeenCalledWith('7', {
      employee_id: employee.id,
      month: '2026-10-01',
      schema_token: form.schema_token,
      values: {
        '1': 'Иванов Иван',
        '2': '+79001234567',
        '3': 6,
        '4': '2026-10-15',
        '5': '2026-11-14',
        '6': '205',
        '7': '42.5',
        '8': true,
        '9': 'shop',
      },
    }),
  );
});

it('показывает ФИО карточки один раз в пользовательском столбце', async () => {
  vi.spyOn(api, 'inflowEntryForm').mockResolvedValue({
    ...form,
    identity_columns: { full_name: 10 },
    columns: [column(10, 'ФИО', 'text'), column(11, 'Телефон', 'number')],
  });
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [employee],
    total: 1,
    page: 1,
    per_page: 20,
    pages: 1,
  });
  const create = vi.spyOn(api, 'createInflowEntry').mockResolvedValue(result);
  renderDialog();
  const user = userEvent.setup();
  const picker = await pickEmployee();
  expect(within(picker).getAllByLabelText(/^ФИО/)).toHaveLength(1);
  expect(within(picker).getByLabelText('ФИО')).toHaveValue('Иванов Иван');
  expect(within(picker).getByLabelText('ФИО')).toBeDisabled();
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() =>
    expect(create).toHaveBeenCalledWith(
      '7',
      expect.objectContaining({
        employee_id: employee.id,
        values: { '10': 'Иванов Иван', '11': null },
      }),
    ),
  );
});

it('после изменения столбцов обновляет форму и сохраняет введённые значения по ID', async () => {
  vi.spyOn(api, 'inflowEntryForm')
    .mockResolvedValueOnce(form)
    .mockResolvedValue({
      ...form,
      schema_token: 'c'.repeat(64),
      columns: [
        ...form.columns
          .filter((col) => col.id !== 7)
          .map((col) => (col.id === 6 ? { ...col, name: 'Номер комнаты' } : col)),
        column(10, 'Новые сведения', 'text'),
      ],
    });
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [employee],
    total: 1,
    page: 1,
    per_page: 20,
    pages: 1,
  });
  const create = vi
    .spyOn(api, 'createInflowEntry')
    .mockRejectedValueOnce(new ApiError(409, 'Столбцы изменились'))
    .mockResolvedValue(result);
  renderDialog();
  const user = userEvent.setup();
  const picker = await pickEmployee();
  await user.type(within(picker).getByLabelText('Комната'), '205');
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  expect(await within(picker).findByRole('alert')).toHaveTextContent('Столбцы изменились');
  expect(within(picker).getByLabelText('Номер комнаты')).toHaveValue('205');
  expect(within(picker).queryByLabelText('Размер')).not.toBeInTheDocument();
  await user.type(within(picker).getByLabelText('Новые сведения'), 'Новое');
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
  expect(create.mock.calls[1]![1]).toEqual(
    expect.objectContaining({
      employee_id: employee.id,
      schema_token: 'c'.repeat(64),
      values: expect.objectContaining({ '6': '205', '10': 'Новое' }),
    }),
  );
  expect(create.mock.calls[1]![1].values).not.toHaveProperty('7');
});
