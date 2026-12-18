import { useState } from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { CustomTabOptionsEditor } from './CustomTabOptionsEditor';
import { defaultTabOptions } from './customTabOptions';
import { mockFetch } from '../../test/mockFetch';

afterEach(() => vi.unstubAllGlobals());
it('выбирает план заездов внутри конструктора, связывает дополнительные поля и выключает ручную правку', async () => {
  mockFetch(() => ({
    status: 200,
    body: [
      { id: 'full_name', label: 'ФИО', kind: 'text' },
      { id: 'person:shifts', label: 'Количество смен', kind: 'number' },
    ],
  }));
  function Example(): JSX.Element {
    const [value, setValue] = useState(defaultTabOptions);
    return (
      <>
        <CustomTabOptionsEditor
          dormitoryId="37"
          value={value}
          onChange={setValue}
          columns={[
            { id: 1, name: 'ФИО', kind: 'text', archived: false },
            { name: 'Смены', kind: 'number', archived: false },
          ]}
        />
        <output aria-label="Настройки">{JSON.stringify(value)}</output>
      </>
    );
  }
  render(<Example />);
  const user = userEvent.setup();
  const setting = screen.getByRole('checkbox', { name: 'Удалить строку через «Действия»' });
  expect(setting).toBeChecked();
  await user.selectOptions(screen.getByRole('combobox', { name: 'Формат таблицы' }), 'calendar');
  await user.click(setting);
  expect(setting).not.toBeChecked();
  fireEvent.change(screen.getByRole('combobox', { name: 'Источник данных' }), {
    target: { value: 'arrival_plan' },
  });
  expect(screen.queryByRole('checkbox', { name: 'Добавить строку' })).not.toBeInTheDocument();
  expect(
    screen.queryByRole('checkbox', { name: 'Удалить строку через «Действия»' }),
  ).not.toBeInTheDocument();
  await within(screen.getByRole('combobox', { name: 'Поле плана заездов: Смены' })).findByRole(
    'option',
    { name: 'Количество смен' },
  );
  await userEvent
    .setup()
    .selectOptions(
      screen.getByRole('combobox', { name: 'Поле плана заездов: Смены' }),
      'person:shifts',
    );
  const settings = JSON.parse(screen.getByLabelText('Настройки').textContent ?? '{}');
  expect(settings.arrival_columns).toEqual({ '1': 'full_name', 'name:Смены': 'person:shifts' });
  expect(settings.import_enabled).toBe(false);
  expect(settings.add_row).toBe(false);
  expect(settings.row_actions).toBe(false);
  expect(settings.period_mode).toBe('month');
});

const arrivalFields = [
  { id: 'full_name', label: 'ФИО', kind: 'text' },
  { id: 'person:shifts', label: 'Количество смен', kind: 'number' },
];

it('фиксирует системное ФИО и убирает его из остальных столбцов', async () => {
  mockFetch(() => ({ status: 200, body: arrivalFields }));
  render(
    <CustomTabOptionsEditor
      dormitoryId="37"
      value={{
        ...defaultTabOptions,
        data_source: 'arrival_plan',
        arrival_columns: { '1': 'full_name', '2': 'person:shifts' },
      }}
      onChange={vi.fn()}
      columns={[
        { id: 1, name: 'ФИО', kind: 'text', archived: false },
        { id: 2, name: 'Смены', kind: 'number', archived: false },
      ]}
    />,
  );
  const fullName = await screen.findByRole('combobox', {
    name: 'Поле плана заездов: ФИО',
  });
  expect(fullName).toBeDisabled();
  expect(fullName).toHaveTextContent('ФИО (системное поле)');
  const shifts = screen.getByRole('combobox', { name: 'Поле плана заездов: Смены' });
  expect(within(shifts).queryByRole('option', { name: 'ФИО' })).not.toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('не блокирует ФИО в не-текстовом столбце и предлагает перенести поле', async () => {
  mockFetch(() => ({ status: 200, body: arrivalFields }));
  render(
    <CustomTabOptionsEditor
      dormitoryId="37"
      value={{
        ...defaultTabOptions,
        data_source: 'arrival_plan',
        arrival_columns: { '1': 'full_name', '2': 'person:shifts' },
      }}
      onChange={vi.fn()}
      columns={[
        { id: 1, name: 'Дата', kind: 'date', archived: false },
        { id: 2, name: 'Смены', kind: 'number', archived: false },
      ]}
    />,
  );
  const dateColumn = await screen.findByRole('combobox', {
    name: 'Поле плана заездов: Дата',
  });
  expect(dateColumn).not.toBeDisabled();
  expect(within(dateColumn).queryByRole('option', { name: 'ФИО' })).not.toBeInTheDocument();
  expect(within(dateColumn).getByRole('option', { name: 'Количество смен' })).toBeInTheDocument();
  expect(
    within(dateColumn).getByRole('option', { name: 'Поле недоступно — выберите другое' }),
  ).toBeInTheDocument();
  expect(dateColumn).toHaveValue('full_name');
  expect(screen.getByRole('alert')).toHaveTextContent('«ФИО»');
});

it('требует назначить ФИО в старой вкладке без системного столбца', async () => {
  mockFetch(() => ({ status: 200, body: arrivalFields }));
  render(
    <CustomTabOptionsEditor
      dormitoryId="37"
      value={{
        ...defaultTabOptions,
        data_source: 'arrival_plan',
        arrival_columns: { '2': 'person:shifts' },
      }}
      onChange={vi.fn()}
      columns={[
        { id: 1, name: 'ФИО', kind: 'text', archived: false },
        { id: 2, name: 'Смены', kind: 'number', archived: false },
      ]}
    />,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent('«ФИО»');
  const nameColumn = screen.getByRole('combobox', { name: 'Поле плана заездов: ФИО' });
  expect(within(nameColumn).getByRole('option', { name: 'ФИО' })).toBeInTheDocument();
});
