import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { HostelRow } from '../../api/client';
import { mockFetch } from '../../test/mockFetch';
import { renderApp } from '../../test/renderApp';
import { HostelSettings } from './HostelSettings';
import { ReportLinkEditor } from './ReportLinkEditor';

afterEach(() => vi.unstubAllGlobals());

it('переименовывает убранный хостел и восстанавливает его из настроек', async () => {
  let name = 'Квартира';
  let version = 4;
  let removed = true;
  const changed = vi.fn();
  const rename = vi.fn();
  const restore = vi.fn();
  mockFetch((url, init) => {
    if (url.endsWith('/hostels/settings?month=2026-12-01')) {
      const hostel = { id: 10, name, version };
      return {
        status: 200,
        body: {
          defaults: [],
          templates: [],
          hostels: removed ? [] : [{ ...hostel, rows: [], until: null }],
          removed_hostels: removed ? [{ ...hostel, removed_from_month: '2026-11-01' }] : [],
        },
      };
    }
    if (url.endsWith('/hostels/10/name') && init?.method === 'PATCH') {
      const payload = JSON.parse(String(init.body));
      rename(payload);
      name = payload.name;
      version += 1;
      return { status: 204 };
    }
    if (url.endsWith('/hostels/10/restore?version=5') && init?.method === 'POST') {
      restore();
      removed = false;
      return { status: 204 };
    }
    return { status: 404 };
  });
  render(
    <HostelSettings
      dormitoryId="7"
      month="2026-12-01"
      creating={false}
      onChanged={changed}
      onDirty={vi.fn()}
      onBusy={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  const archive = within(await screen.findByRole('region', { name: 'Убранные хостелы' }));
  expect(archive.getByText('Скрыт с 01.11.2026')).toBeInTheDocument();
  await user.click(archive.getByRole('button', { name: 'Переименовать хостел «Квартира»' }));
  const input = screen.getByLabelText('Название хостела');
  expect(input).toHaveFocus();
  await user.clear(input);
  await user.type(input, 'Квартира на Лесной');
  await user.click(screen.getByRole('button', { name: 'Сохранить название' }));
  expect(rename).toHaveBeenCalledWith({ name: 'Квартира на Лесной', version: 4 });
  await user.click(
    await screen.findByRole('button', { name: 'Восстановить хостел «Квартира на Лесной»' }),
  );
  expect(restore).toHaveBeenCalledOnce();
  expect(
    await screen.findByRole('button', { name: 'Настроить строки хостела «Квартира на Лесной»' }),
  ).toBeInTheDocument();
  expect(screen.queryByRole('region', { name: 'Убранные хостелы' })).not.toBeInTheDocument();
  expect(changed).toHaveBeenCalledTimes(2);
});

it('выбирает пол и пользовательский вариант в составе текущего хостела', async () => {
  mockFetch((url) => {
    if (url.endsWith('/tables/residents/columns')) {
      return {
        status: 200,
        body: [
          {
            id: 42,
            name: 'Пол',
            builtin_key: 'gender',
            kind: 'select',
            archived: false,
            options: [
              { id: 'М', label: 'М', archived: false },
              { id: 'Ж', label: 'Ж', archived: false },
              { id: 'example-option', label: 'Не указан', archived: false },
            ],
          },
        ],
      };
    }
    return { status: 200, body: [] };
  });
  const change = vi.fn();
  const user = userEvent.setup();
  render(
    <ReportLinkEditor dormitoryId="7" hostel disabled={false} initial={null} onChange={change} />,
  );
  await user.selectOptions(screen.getByLabelText('Таблица-источник'), 'residents');
  expect(await screen.findByLabelText('Что считать за день')).toHaveValue('snapshot');
  await user.selectOptions(screen.getByLabelText('Столбец'), '42');
  await user.selectOptions(screen.getByLabelText('Значение для подсчёта'), 'example-option');
  expect(change).toHaveBeenLastCalledWith({
    table_key: 'residents',
    column_id: 42,
    operator: 'equals',
    value: 'example-option',
    date_column_id: null,
    count_mode: 'snapshot',
    scope: 'hostel',
  });
  await user.selectOptions(screen.getByLabelText('Что считать за день'), 'daily');
  expect(screen.getByLabelText(/Распределять по дате/)).toBeInTheDocument();
  expect(change).toHaveBeenLastCalledWith(
    expect.objectContaining({
      count_mode: 'daily',
      scope: 'hostel',
      value: 'example-option',
    }),
  );
});

it('сохраняет выбранное значение из проживающих вместе с двумя источниками дат', async () => {
  mockFetch((url) => {
    if (url.endsWith('/tables/residents/columns'))
      return {
        status: 200,
        body: [
          {
            id: 42,
            name: 'Пол',
            kind: 'select',
            archived: false,
            options: [{ id: 'М', label: 'М', archived: false }],
          },
        ],
      };
    if (url.endsWith('/tables/inflow/columns'))
      return {
        status: 200,
        body: [
          { id: 60, name: 'Дата заселения', kind: 'date', archived: false },
          { id: 61, name: 'Фактический заезд', kind: 'date', archived: false },
          { id: 62, name: 'Старая дата', kind: 'date', archived: true },
          { id: 63, name: 'Примечание', kind: 'text', archived: false },
        ],
      };
    if (url.endsWith('/tables/outflow/columns'))
      return {
        status: 200,
        body: [{ id: 75, name: 'Дата выезда', kind: 'date', archived: false }],
      };
    return { status: 200, body: [] };
  });
  const change = vi.fn();
  const user = userEvent.setup();
  render(
    <ReportLinkEditor
      dormitoryId="7"
      hostel
      disabled={false}
      initial={{
        table_key: 'residents',
        column_id: 42,
        operator: 'equals',
        value: 'М',
        date_column_id: null,
        count_mode: 'snapshot',
        scope: 'hostel',
      }}
      onChange={change}
    />,
  );
  await user.selectOptions(await screen.findByLabelText('Что считать за день'), 'stay');
  expect(change).toHaveBeenLastCalledWith(null);
  await user.selectOptions(screen.getByLabelText('Таблица даты начала'), 'inflow');
  const from = await screen.findByLabelText('Столбец даты начала');
  expect(await within(from).findByRole('option', { name: 'Дата заселения' })).toBeInTheDocument();
  expect(
    within(from)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['Выберите столбец', 'Дата заселения', 'Фактический заезд']);
  await user.selectOptions(from, '61');
  await user.selectOptions(screen.getByLabelText('Таблица даты окончания'), 'outflow');
  await screen.findByRole('option', { name: 'Дата выезда' });
  await user.selectOptions(screen.getByLabelText('Столбец даты окончания'), '75');
  expect(change).toHaveBeenLastCalledWith({
    table_key: 'residents',
    column_id: 42,
    operator: 'equals',
    value: 'М',
    date_column_id: null,
    count_mode: 'stay',
    scope: 'hostel',
    stay_start: { table_key: 'inflow', column_id: 61 },
    stay_end: { table_key: 'outflow', column_id: 75 },
  });
});

it('открывает редактор хостелов в настройках и обновляет рабочую таблицу после сохранения', async () => {
  const initial: HostelRow[] = [
    { key: 'paid_m', name: 'Оплачено мест М', formula: null, link: null, archived: false },
    {
      key: 'free_m',
      name: 'Свободных мест М',
      formula: '=[Оплачено мест М]/0',
      link: null,
      archived: false,
    },
  ];
  let rows = initial;
  const writes = vi.fn();
  const creates = vi.fn();
  mockFetch((url, init) => {
    if (url === '/api/me')
      return {
        status: 200,
        body: { email: 'test@example.com', full_name: 'Тест', is_active: true },
      };
    if (url === '/api/dormitories/7')
      return { status: 200, body: { id: 7, name: 'Северное', client_name: 'Клиент' } };
    if (url.endsWith('/tabs')) return { status: 200, body: [] };
    if (url.includes('/hostels/settings?'))
      return {
        status: 200,
        body: {
          defaults: initial,
          hostels: [{ id: 10, name: 'Корпус', rows, version: 0 }],
          templates: [],
        },
      };
    if (url.endsWith('/hostels/10/settings') && init?.method === 'PUT') {
      const payload = JSON.parse(String(init.body));
      rows = payload.rows;
      writes(payload);
      return { status: 204 };
    }
    if (url === '/api/dormitories/7/hostels' && init?.method === 'POST') {
      const payload = JSON.parse(String(init.body));
      creates(payload);
      return { status: 201, body: { id: 11, name: payload.name } };
    }
    if (url.includes('/hostels?')) {
      const day = new URL(url, 'http://localhost').searchParams.get('from')!;
      const corrected = rows.find((row) => row.key === 'free_m')?.formula === '=3/4';
      return {
        status: 200,
        body: {
          months: [
            {
              month: day,
              days: [day],
              hostels: [
                {
                  id: 10,
                  name: 'Корпус',
                  rows,
                  values: {
                    paid_m: { [day]: 8 },
                    free_m: corrected ? { [day]: 0.75 } : {},
                  },
                  errors: corrected ? {} : { free_m: { [day]: 'Деление на ноль' } },
                },
              ],
            },
          ],
        },
      };
    }
    if (url.endsWith('/settings'))
      return {
        status: 200,
        body: {
          version: 0,
          sections: [
            {
              key: 'places',
              name: 'Размещение персонала',
              status: 'active',
              parent_key: null,
              has_data: true,
            },
          ],
          tabs: [],
          tables: {},
          rules: [],
          exchange_options: {},
          standard_clear_list: {},
        },
      };
    return { status: 404 };
  });
  renderApp('/cabinet/dormitories/7/places');
  const user = userEvent.setup();
  expect(await screen.findByRole('rowheader', { name: /Свободных мест М/ })).toHaveTextContent('ƒ');
  expect(screen.getByTitle('Деление на ноль')).toHaveTextContent(/^—$/);
  await user.click(screen.getByRole('button', { name: 'Настроить' }));
  const dialog = within(await screen.findByRole('dialog', { name: 'Настройки общежития' }));
  await user.click(
    await dialog.findByRole('button', { name: 'Настроить строки хостела «Корпус»' }),
  );
  expect(dialog.queryByLabelText('Месяц и год начала')).not.toBeInTheDocument();
  await user.clear(dialog.getByLabelText('Название строки'));
  await user.type(dialog.getByLabelText('Название строки'), 'Оплачено');
  await user.click(dialog.getByRole('button', { name: /Свободных мест М/ }));
  const formula = dialog.getByRole('textbox', { name: 'Формула' });
  expect(formula).toHaveValue('=[Оплачено]/0');
  await user.clear(formula);
  await user.type(formula, '=3/4');
  await user.selectOptions(dialog.getByLabelText('Формат результата'), 'percent');
  await user.click(dialog.getByRole('button', { name: 'Сохранить хостел' }));
  await waitFor(() =>
    expect(writes).toHaveBeenCalledWith(expect.objectContaining({ version: 0, rows })),
  );
  expect(rows[1]).toEqual(expect.objectContaining({ formula: '=3/4', display_percent: true }));
  await user.click(dialog.getByRole('button', { name: 'Закрыть' }));
  expect(await screen.findByRole('rowheader', { name: 'Оплачено' })).toBeInTheDocument();
  expect(await screen.findByText('75 %')).toBeInTheDocument();
  const period = screen.getByLabelText<HTMLInputElement>('Месяц и год');
  const displayedMonth = period.value;
  await user.click(screen.getByRole('button', { name: '+ Добавить хостел' }));
  const create = within(await screen.findByRole('dialog', { name: 'Настройки общежития' }));
  const name = await create.findByLabelText('Название хостела');
  expect(name).toHaveValue('');
  const start = create.getByLabelText('Месяц и год начала');
  expect(start).toHaveValue(displayedMonth);
  await user.type(name, 'Новый корпус');
  fireEvent.change(start, { target: { value: '' } });
  await user.click(create.getByRole('button', { name: 'Добавить хостел' }));
  expect(create.getByRole('alert')).toHaveTextContent('Укажите месяц и год начала.');
  expect(creates).not.toHaveBeenCalled();
  fireEvent.change(start, { target: { value: '2030-07' } });
  expect(create.getByText('Строки действуют с 07.2030 и в следующих месяцах.')).toBeInTheDocument();
  await user.click(create.getByRole('button', { name: 'Добавить хостел' }));
  expect(await create.findByText('Хостел добавлен с 01.07.2030.')).toBeInTheDocument();
  expect(creates).toHaveBeenCalledWith({
    name: 'Новый корпус',
    month: '2030-07-01',
    rows: initial,
  });
  expect(period).toHaveValue(displayedMonth);
});
