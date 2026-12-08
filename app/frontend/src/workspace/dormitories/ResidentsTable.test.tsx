import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';

import { api, ApiError } from '../../api/client';
import type { PaymentKind, Resident, ResidentPaymentResult } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type { Employee, IdentityChoice, PersonnelData, Source } from '../../api/personnel';
import {
  defaultColumns,
  mockTableFetch as mockFetch,
  simpleRowDeletion,
} from '../../test/tableColumns';
import { ResidentsTable } from './ResidentsTable';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const blank: Resident = {
  id: 3,
  gender: null,
  personnel_number: null,
  full_name: null,
  hostel_id: null,
  hostel_name: null,
  shift_start: null,
  shift_count: null,
  shift_end: null,
  phone: null,
  medical_book: null,
  notes: null,
};

it('показывает назначенные пользовательские поля и ищет по актуальному ФИО после правки', async () => {
  const columns = defaultColumns('residents').map((column) =>
    column.builtin_key === 'full_name' || column.builtin_key === 'phone'
      ? { ...column, archived: true }
      : column,
  );
  columns.push(
    { ...columns[3], id: 101, name: 'Фамилия', builtin_key: null, archived: false },
    { ...columns[8], id: 102, name: 'Контакт', builtin_key: null, archived: false },
  );
  const resident: Resident = {
    ...blank,
    full_name: 'Прежнее имя',
    phone: '+79001234567',
    custom_values: { '101': 'Прежнее имя', '102': '+79001234567' },
  };
  vi.spyOn(api, 'tableColumns').mockResolvedValue(columns);
  vi.spyOn(api, 'residents').mockResolvedValue({ residents: [resident], hostels: [] });
  vi.spyOn(personnelApi, 'binding').mockResolvedValue({
    fields: { full_name: 101, phone: 102 },
    columns,
  });
  vi.spyOn(api, 'saveCustomCell').mockImplementation(
    async (_dorm, _table, _row, _column, value) => ({ value }),
  );
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="37" />);
  const row = await screen.findByTestId('resident-3');
  expect(await within(row).findByRole('link', { name: 'Прежнее имя' })).toBeInTheDocument();
  await user.click(within(row).getByRole('button', { name: 'Редактировать Фамилия, строка 3' }));
  const name = within(row).getByRole('textbox', { name: 'Фамилия, строка 3' });
  await user.clear(name);
  await user.type(name, 'Новое имя');
  await user.tab();
  await waitFor(() => expect(api.saveCustomCell).toHaveBeenCalled());
  const search = screen.getByRole('searchbox', { name: 'Поиск по проживающим' });
  await user.type(search, 'Новое имя');
  expect(row).toBeVisible();
  await user.clear(search);
  await user.type(search, 'Прежнее имя');
  expect(row).not.toBeVisible();
});

it('ищет ФИО с ё/е, телефон без форматирования и актуальный табельный номер после сохранения', async () => {
  const user = userEvent.setup();
  const resident = {
    ...blank,
    full_name: 'Семёнов Пётр',
    personnel_number: '0001',
    phone: '+7 (900) 111-22-33',
  };
  vi.spyOn(api, 'tableColumns').mockResolvedValue(defaultColumns('residents'));
  vi.spyOn(api, 'residents').mockResolvedValue({ residents: [resident], hostels: [] });
  vi.spyOn(api, 'updateResident').mockImplementation(async (_dorm, _id, _month, field, value) => ({
    ...resident,
    [field]: value,
  }));
  render(
    <MemoryRouter>
      <ResidentsTable dormitoryId="7" />
    </MemoryRouter>,
  );
  const search = await screen.findByRole('searchbox', { name: 'Поиск по проживающим' });
  await user.type(search, 'семенов петр');
  expect(screen.getByTestId('resident-3')).toBeInTheDocument();
  await user.clear(search);
  await user.type(search, '9001112233');
  expect(screen.getByTestId('resident-3')).toBeInTheDocument();
  await user.clear(search);
  await user.type(search, '0001');
  const number = within(screen.getByTestId('resident-3')).getByLabelText('Т/н, строка 1');
  await user.clear(number);
  await user.type(number, '0002');
  await user.click(search);
  await waitFor(() => expect(screen.getByTestId('resident-3')).not.toBeVisible());
  await user.clear(search);
  await user.type(search, '0002');
  expect(await screen.findByTestId('resident-3')).toBeInTheDocument();
});

describe('Проживающие', () => {
  it('открывает карточку по ФИО поверх таблицы без решений и изменения связи', async () => {
    const resident = { ...blank, full_name: 'Иванов Иван', employee_id: 'first' };
    const record: Source = {
      dormitory_id: 7,
      table_key: 'residents',
      row_id: 3,
      source_name: 'Проживающие',
      values: { full_name: resident.full_name, shift_start: '2026-10-01', shift_end: '2026-10-30' },
    };
    const person = (id: string, name: string, sources: Source[]): Employee => ({
      id,
      member_ids: [id],
      full_name: name,
      personnel_number: null,
      phone: null,
      identity_status: 'confirmed',
      current: sources,
      sources,
      history_dormitory_ids: [7],
      variants: {},
    });
    const data: PersonnelData = {
      today: '2026-10-14',
      dormitories: [{ id: 7, name: 'Северное', client_name: 'Завод', is_archived: false }],
      employees: [person('first', 'Иванов Иван', [record]), person('second', 'Иванов Илья', [])],
      plans: [],
      arrival_plans: [],
      preferences: { revision: 0, blocks: [], lists: [] },
    };
    vi.spyOn(api, 'tableColumns').mockResolvedValue(defaultColumns('residents'));
    vi.spyOn(api, 'residents').mockResolvedValue({ residents: [resident], hostels: [] });
    vi.spyOn(personnelApi, 'workspace').mockImplementation(async () => data);
    vi.spyOn(personnelApi, 'profile').mockImplementation(async ({ employeeId }) => ({
      employee: data.employees.find((item) => item.id === employeeId)!,
      dormitories: data.dormitories,
      detail: { employee_id: employeeId!, events: [], notes: [], merges: [] },
    }));
    function Location(): JSX.Element {
      return <output data-testid="location">{useLocation().pathname}</output>;
    }
    render(
      <MemoryRouter initialEntries={['/cabinet/dormitories/7/residents']}>
        <ResidentsTable dormitoryId="7" />
        <Location />
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    const row = await screen.findByTestId('resident-3');
    expect(
      within(row).queryByText(/Карточка|Изменить связь|Связать с сотрудником/),
    ).not.toBeInTheDocument();
    await user.click(within(row).getByRole('link', { name: 'Иванов Иван' }));
    const dialog = await screen.findByTestId('personnel-profile');
    expect(row).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/dormitories/7/residents');
    expect(
      within(dialog).queryByRole('button', { name: 'Изменить связь' }),
    ).not.toBeInTheDocument();
    expect(
      within(dialog).queryByRole('link', { name: /исходную таблицу/ }),
    ).not.toBeInTheDocument();
    expect(
      within(dialog).queryByText(/Решение по окончанию вахты|Связанные записи/),
    ).not.toBeInTheDocument();
    expect(within(dialog).getByText('Текущее проживание')).toBeInTheDocument();
    await user.click(
      within(screen.getByTestId('personnel-profile')).getByRole('button', { name: /Закрыть/ }),
    );
    expect(within(row).getByRole('link', { name: 'Иванов Иван' })).toHaveAttribute(
      'href',
      '/cabinet/personnel?employee=first',
    );
  });

  it('редактирует ФИО карандашом, сохраняет черновик при ошибке и повторяет сохранение по Enter', async () => {
    const resident = { ...blank, full_name: 'Иванов Иван', employee_id: 'first' };
    vi.spyOn(api, 'tableColumns').mockResolvedValue(defaultColumns('residents'));
    vi.spyOn(api, 'residents').mockResolvedValue({ residents: [resident], hostels: [] });
    const save = vi
      .spyOn(api, 'updateResident')
      .mockRejectedValueOnce(new ApiError(503, 'Ошибка сохранения'))
      .mockResolvedValueOnce({ ...resident, full_name: 'Иванов Илья' });
    render(<ResidentsTable dormitoryId="7" />);
    const user = userEvent.setup();
    const row = await screen.findByTestId('resident-3');
    await user.click(within(row).getByRole('button', { name: 'Редактировать ФИО, строка 1' }));
    const input = within(row).getByRole('textbox', { name: 'ФИО, строка 1' });
    expect(input).toHaveFocus();
    await user.clear(input);
    await user.type(input, 'Иванов Илья');
    await user.tab();
    expect(await within(row).findByRole('alert')).toHaveAttribute('title', 'Ошибка сохранения');
    expect(input).toHaveValue('Иванов Илья');
    await user.click(input);
    await user.keyboard('{Enter}');
    expect(await within(row).findByRole('link', { name: 'Иванов Илья' })).toBeInTheDocument();
    expect(save).toHaveBeenCalledTimes(2);
    expect(save).toHaveBeenLastCalledWith('7', 3, expect.any(String), 'full_name', 'Иванов Илья');
  });

  it('создаёт строку по ФИО и телефону без табельного номера, сохраняет поля и удаляет после подтверждения', async () => {
    let resident: Resident | null = null;
    const created: IdentityChoice[] = [];
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/api/dormitories/7/residents?') && !init?.method) {
        return {
          status: 200,
          body: { residents: resident ? [resident] : [], hostels: [{ id: 9, name: 'Хостел 1' }] },
        };
      }
      if (url.endsWith('/api/personnel/check'))
        return { status: 200, body: { candidates: [], check_token: 'a'.repeat(64) } };
      if (url.endsWith('/api/personnel/records') && init?.method === 'POST') {
        const { identity } = JSON.parse(String(init.body)) as { identity: IdentityChoice };
        created.push(identity);
        resident = {
          ...blank,
          full_name: identity.full_name,
          phone: identity.phone,
          personnel_number: identity.personnel_number,
        };
        return {
          status: 201,
          body: { row_id: 3, employee_id: '00000000-0000-4000-8000-000000000001' },
        };
      }
      if (url.includes('/api/dormitories/7/residents/3?') && init?.method === 'PATCH') {
        const change = JSON.parse(String(init.body)) as Partial<Resident>;
        resident = {
          ...resident!,
          ...change,
          hostel_name: change.hostel_id === 9 ? 'Хостел 1' : resident!.hostel_name,
        };
        return { status: 200, body: resident };
      }
      if (url.endsWith('/tables/residents/rows/3/deletion/preview'))
        return { status: 200, body: simpleRowDeletion('residents') };
      if (url.endsWith('/tables/residents/rows/3/deletion') && init?.method === 'POST') {
        resident = null;
        return { status: 204, body: undefined };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    render(<ResidentsTable dormitoryId="7" />);
    await user.click(await screen.findByRole('button', { name: /Добавить строку/ }));
    const identity = await screen.findByRole('dialog');
    expect(within(identity).queryByLabelText('Табельный номер')).not.toBeInTheDocument();
    await user.type(within(identity).getByLabelText('ФИО'), 'Иванова Мария');
    await user.type(within(identity).getByLabelText('Телефон'), '+7 (900) 123-45-67');
    const saveIdentity = within(identity).getByRole('button', {
      name: 'Создать новую карточку',
    });
    await waitFor(() => expect(saveIdentity).toBeEnabled());
    await user.click(saveIdentity);
    const row = await screen.findByTestId('resident-3');
    expect(created).toEqual([
      expect.objectContaining({
        full_name: 'Иванова Мария',
        phone: '+7 (900) 123-45-67',
        personnel_number: null,
      }),
    ]);
    expect(within(row).getByRole('link', { name: 'Иванова Мария' })).toBeInTheDocument();
    expect(within(row).getByRole('textbox', { name: 'Т/н, строка 1' })).toHaveValue('');
    expect(within(row).getByRole('rowheader')).toHaveTextContent('1');
    await user.selectOptions(within(row).getByRole('combobox', { name: 'Пол, строка 1' }), 'Ж');
    await user.type(within(row).getByRole('textbox', { name: 'Т/н, строка 1' }), '123');
    await user.click(within(row).getByRole('button', { name: 'Редактировать ФИО, строка 1' }));
    await user.clear(within(row).getByRole('textbox', { name: 'ФИО, строка 1' }));
    await user.type(
      within(row).getByRole('textbox', { name: 'ФИО, строка 1' }),
      'Иванова Мария Петровна',
    );
    await user.tab();
    await user.selectOptions(
      within(row).getByRole('combobox', { name: 'Место проживания, строка 1' }),
      '9',
    );
    await waitFor(() => expect(resident?.hostel_id).toBe(9));
    expect((resident as Resident | null)?.full_name).toBe('Иванова Мария Петровна');
    expect((resident as Resident | null)?.personnel_number).toBe('123');
    const headers = screen.getAllByRole('columnheader').map((header) => header.textContent);
    expect(headers.indexOf('Запись на расчёт')).toBe(headers.indexOf('Запись на аванс') + 1);
    const registrationButtons = within(row).getAllByRole('button', { name: /Записать на/ });
    expect(registrationButtons).toHaveLength(2);
    registrationButtons.forEach((button) => expect(button).toBeEnabled());
    await user.click(within(row).getByRole('button', { name: 'Удалить строку' }));
    const dialog = screen.getByRole('dialog', { name: 'Удалить проживающего?' });
    await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
    expect(screen.getByTestId('resident-3')).toBeInTheDocument();
    await user.click(within(row).getByRole('button', { name: 'Удалить строку' }));
    await user.click(
      await within(screen.getByRole('dialog')).findByRole('button', { name: 'Удалить строку' }),
    );
    await waitFor(() => expect(screen.queryByTestId('resident-3')).not.toBeInTheDocument());
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url).endsWith('/tables/residents/rows/3/deletion') && init?.method === 'POST',
      ),
    ).toBe(true);
  });

  it.each(['advance', 'settlement'] as PaymentKind[])(
    'записывает в %s, сообщает о повторе и позволяет повторить после ошибки',
    async (kind) => {
      mockResident();
      const result = paymentResult();
      const registration = vi
        .spyOn(api, 'registerResidentPayment')
        .mockRejectedValueOnce(new ApiError(503, 'Не удалось записать'))
        .mockResolvedValueOnce(result)
        .mockResolvedValueOnce({ ...result, created: false });
      const user = userEvent.setup();
      render(<ResidentsTable dormitoryId="7" />);
      const row = await screen.findByTestId('resident-3');
      const destination = kind === 'advance' ? 'аванс' : 'расчёт';
      const button = within(row).getByRole('button', {
        name: `Записать на ${destination}, строка 1`,
      });
      await user.click(button);
      expect(await within(row).findByRole('alert')).toHaveTextContent('Не удалось записать');
      expect(button).toBeEnabled();
      await user.click(button);
      expect(await within(row).findByRole('status')).toHaveTextContent(
        `Записан на ${destination}.`,
      );
      await user.click(button);
      await waitFor(() =>
        expect(within(row).getByRole('status')).toHaveTextContent(`Уже записан на ${destination}.`),
      );
      expect(registration).toHaveBeenCalledTimes(3);
      expect(registration).toHaveBeenLastCalledWith('7', 3, kind);
      expect(row).toBeInTheDocument();
    },
  );

  it('при записи на аванс предлагает сопоставить заполненное поле и повторяет запись после сохранения', async () => {
    mockResident();
    const registration = vi
      .spyOn(api, 'registerResidentPayment')
      .mockResolvedValueOnce({
        can_continue: false,
        column_choices: [
          {
            source: { id: 10, name: 'Фамилия Имя Отчество' },
            targets: [{ id: 20, name: 'ФИО' }],
            target_id: null,
          },
        ],
      })
      .mockResolvedValueOnce({ can_continue: true, column_choices: [] })
      .mockResolvedValue(paymentResult());
    const save = vi.spyOn(api, 'saveTransferColumns').mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<ResidentsTable dormitoryId="7" />);
    const row = within(await screen.findByTestId('resident-3'));
    await user.click(row.getByRole('button', { name: 'Записать на аванс, строка 1' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Записать на аванс' }));
    expect(dialog.getByRole('button', { name: 'Записать без остальных полей' })).toBeDisabled();
    await user.selectOptions(
      dialog.getByLabelText('Столбец назначения для «Фамилия Имя Отчество»'),
      '20',
    );
    await user.click(dialog.getByRole('button', { name: 'Сохранить соответствия' }));
    expect(save).toHaveBeenCalledWith('7', { source: 'residents', target: 'advance' }, { 10: 20 });
    expect(registration).toHaveBeenNthCalledWith(2, '7', 3, 'advance', true, true);
    expect(row.queryByRole('status')).not.toBeInTheDocument();
    await user.click(await dialog.findByRole('button', { name: 'Записать' }));
    expect(await row.findByRole('status')).toHaveTextContent('Записан на аванс.');
    expect(registration).toHaveBeenCalledTimes(3);
  });

  it('дожидается сохранения ФИО перед записью и блокирует повторное нажатие во время запроса', async () => {
    mockResident();
    let finishSave!: (resident: Resident) => void;
    vi.spyOn(api, 'updateResident').mockImplementation(
      () => new Promise((resolve) => (finishSave = resolve)),
    );
    let finishRegistration!: (result: ResidentPaymentResult) => void;
    const registration = vi
      .spyOn(api, 'registerResidentPayment')
      .mockImplementation(() => new Promise((resolve) => (finishRegistration = resolve)));
    const user = userEvent.setup();
    render(<ResidentsTable dormitoryId="7" />);
    const row = await screen.findByTestId('resident-3');
    await user.type(within(row).getByRole('textbox', { name: 'ФИО, строка 1' }), 'Новое имя');
    const button = within(row).getByRole('button', { name: 'Записать на аванс, строка 1' });
    await user.click(button);
    expect(registration).not.toHaveBeenCalled();
    expect(button).toBeDisabled();
    await act(async () => finishSave({ ...blank, full_name: 'Новое имя' }));
    await waitFor(() => expect(registration).toHaveBeenCalledTimes(1));
    await user.click(button);
    expect(registration).toHaveBeenCalledTimes(1);
    await act(async () => finishRegistration(paymentResult()));
    expect(await within(row).findByRole('status')).toHaveTextContent('Записан на аванс.');
    expect(button).toBeEnabled();
  });

  it('дожидается добавленной ячейки, блокирует запись после ошибки сохранения и сообщает о пропущенных значениях', async () => {
    mockResident();
    vi.spyOn(api, 'tableColumns').mockResolvedValue([
      ...defaultColumns('residents'),
      {
        id: 100,
        table_key: 'residents',
        builtin_key: null,
        name: 'Комментарий',
        kind: 'text',
        position: 11,
        options: [],
        archived: false,
      },
    ]);
    let finishSave!: (result: { value: string }) => void;
    vi.spyOn(api, 'saveCustomCell')
      .mockImplementationOnce(() => new Promise((resolve) => (finishSave = resolve)))
      .mockRejectedValueOnce(new ApiError(503, 'Ошибка ячейки'))
      .mockResolvedValueOnce({ value: 'Сохранено' });
    const registration = vi.spyOn(api, 'registerResidentPayment').mockResolvedValue({
      ...paymentResult(),
      skipped_columns: ['Личный статус'],
    });
    const user = userEvent.setup();
    render(<ResidentsTable dormitoryId="7" />);
    const row = await screen.findByTestId('resident-3');
    const input = within(row).getByRole('textbox', { name: 'Комментарий, строка 3' });
    const button = within(row).getByRole('button', { name: 'Записать на расчёт, строка 1' });
    await user.type(input, 'Сохранено');
    await user.click(button);
    expect(registration).not.toHaveBeenCalled();
    await act(async () => finishSave({ value: 'Сохранено' }));
    await waitFor(() => expect(registration).toHaveBeenCalledTimes(1));
    expect(within(row).getByRole('status')).toHaveTextContent('Личный статус');
    await user.type(input, ' ещё');
    await user.click(button);
    await waitFor(() =>
      expect(
        within(row)
          .getAllByRole('alert')
          .some((alert) => alert.textContent?.includes('Сначала исправьте')),
      ).toBe(true),
    );
    expect(registration).toHaveBeenCalledTimes(1);
    await user.click(within(row).getByRole('button', { name: 'Повторить' }));
    await user.click(button);
    await waitFor(() => expect(registration).toHaveBeenCalledTimes(2));
  });
});

function mockResident(): void {
  mockFetch((url) =>
    url.includes('/residents?')
      ? { status: 200, body: { residents: [{ ...blank }], hostels: [] } }
      : { status: 404 },
  );
}

function paymentResult(): ResidentPaymentResult {
  return {
    payment: {
      id: 10,
      personnel_number: null,
      full_name: 'Новое имя',
      advance_amount: null,
      settlement_date: null,
    },
    created: true,
    copied_columns: ['ФИО'],
    skipped_columns: [],
  };
}
