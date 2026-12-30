import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { personnelApi } from '../../api/personnel';
import type { ArrivalPlan, PersonnelData } from '../../api/personnel';
import { ArrivalPlanningBoard } from './ArrivalPlanningBoard';
import { defaultConfiguration } from './arrivals/adapter';
import { ApiError } from '../../api/client';

afterEach(() => vi.restoreAllMocks());
const plan: ArrivalPlan = {
  id: 'plan',
  dormitory_id: 1,
  date: '2026-10-20',
  count: 10,
  names: ['Иванов Иван'],
  revision: 0,
};
const data: PersonnelData = {
  today: '2026-10-20',
  dormitories: [
    { id: 1, name: 'Северное', client_name: 'Клиент', is_archived: false },
    { id: 2, name: 'Южное', client_name: 'Клиент', is_archived: false },
    { id: 3, name: 'Старое', client_name: 'Клиент', is_archived: true },
  ],
  employees: [],
  plans: [],
  arrival_plans: [plan, { ...plan, id: 'archived', dormitory_id: 3, count: 100 }],
  preferences: { revision: 0, blocks: [], lists: [] },
};
const mutate = async (action: () => Promise<unknown>): Promise<void> => {
  await action();
};

it('показывает свёрнутые заезды действующих общежитий и считает людей независимо от ФИО', async () => {
  const user = userEvent.setup();
  render(<ArrivalPlanningBoard data={data} dormitory={null} mutate={mutate} />);
  expect(screen.getByText('Ожидается за период: 10 чел.')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /Северное/ })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: /Южное/ })).toBeInTheDocument();
  expect(screen.queryByText('Старое')).not.toBeInTheDocument();
  const toggle = screen.getByRole('button', { name: /Северное/, expanded: false });
  expect(toggle).toHaveTextContent('10 чел.');
  expect(screen.queryByText('Иванов Иван')).not.toBeInTheDocument();
  await user.click(toggle);
  expect(screen.getByText('Иванов Иван')).toBeInTheDocument();
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  expect(
    within(screen.getByTestId('arrival-card-plan')).queryByText('Дата выхода на работу'),
  ).not.toBeInTheDocument();
  expect(screen.queryByText('Выезды')).not.toBeInTheDocument();
  expect(screen.queryByText('Ожидают подтверждения')).not.toBeInTheDocument();
  await user.keyboard('{Enter}');
  expect(screen.queryByText('Иванов Иван')).not.toBeInTheDocument();
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
});

it('показывает выбранные заголовки в предпросмотре и после сохранения в карточках выбранного дня', async () => {
  const user = userEvent.setup();
  const settings = defaultConfiguration();
  const save = vi.spyOn(personnelApi, 'saveArrivalSettings').mockImplementation(async (values) => ({
    ...settings,
    ...values,
    revision: values.revision + 1,
  }));
  render(<ArrivalPlanningBoard data={data} dormitory={null} mutate={mutate} />);
  const cards = within(screen.getByRole('complementary', { name: 'Заезды на выбранную дату' }));
  async function editTitles() {
    await user.click(screen.getByRole('button', { name: 'Настроить вид' }));
    const editor = within(screen.getByRole('dialog', { name: 'Настройки плана заездов' }));
    await user.click(editor.getByRole('tab', { name: 'Правая панель' }));
    return editor;
  }
  const editor = await editTitles();
  const choice = editor.getByRole('combobox', { name: 'Заголовок карточки' });
  expect(choice).toHaveValue('dormitory');
  await user.selectOptions(choice, 'client');
  expect(editor.getByRole('heading', { name: 'Клиент' })).toBeVisible();
  expect(save).not.toHaveBeenCalled();
  await user.click(editor.getByRole('button', { name: 'Сохранить настройки' }));
  expect(save.mock.calls[0][0].display.titleSource).toBe('client');
  expect(cards.getAllByRole('heading', { name: /Клиент/ })).toHaveLength(2);
  await user.click(cards.getByRole('button', { name: /Клиент/, expanded: false }));
  expect(cards.getByText('Иванов Иван')).toBeVisible();
  const again = await editTitles();
  const savedChoice = again.getByRole('combobox', { name: 'Заголовок карточки' });
  expect(savedChoice).toHaveValue('client');
  await user.selectOptions(savedChoice, 'dormitory');
  await user.click(again.getByRole('button', { name: 'Сохранить настройки' }));
  expect(cards.getByRole('heading', { name: /Северное/ })).toBeVisible();
  expect(cards.getByRole('heading', { name: 'Южное' })).toBeVisible();
});

it('сохраняет привязку к общежитию при показе клиента и заменяет пустое название клиента', async () => {
  const user = userEvent.setup();
  const settings = defaultConfiguration();
  settings.display.titleSource = 'client';
  const dormitories = [
    { ...data.dormitories[0], client_name: '   ' },
    { ...data.dormitories[1], client_name: 'Завод' },
  ];
  render(
    <ArrivalPlanningBoard
      data={{ ...data, dormitories, arrival_settings: settings }}
      dormitory={null}
      mutate={mutate}
    />,
  );
  expect(screen.getByRole('heading', { name: /Северное/ })).toBeVisible();
  expect(screen.getByRole('heading', { name: 'Завод' })).toBeVisible();
  await user.click(screen.getByRole('button', { name: /Добавить заезд: Завод/ }));
  expect(within(screen.getByTestId('arrival-dialog')).getByLabelText('Общежитие')).toHaveValue('2');
});

it('добавляет несколько строк к заезду прямо из свёрнутого блока и показывает авторов последними', async () => {
  const user = userEvent.setup();
  const existing: ArrivalPlan = {
    ...plan,
    count: 2,
    revision: 7,
    people: [
      { id: 'p1', full_name: 'Иванов Иван', custom_values: { shifts: '15' } },
      { id: 'p2', full_name: 'Соколов Сергей', custom_values: {} },
    ],
    employee_ids: { p1: 'first', p2: 'second' },
    manager_names: { p1: 'Крылова Мария' },
    custom_values: { comment: 'Группа' },
  };
  const create = vi.spyOn(personnelApi, 'createArrival');
  const update = vi.spyOn(personnelApi, 'updateArrival').mockImplementation(async (id, values) => ({
    ...values,
    id,
    revision: 8,
  }));
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [
      {
        id: 'third',
        full_name: 'Третий сотрудник',
        personnel_number: '03',
        phone: null,
        occupied: null,
      },
    ],
  });
  render(
    <ArrivalPlanningBoard
      data={{ ...data, arrival_plans: [existing] }}
      dormitory={1}
      mutate={mutate}
      currentManager="Орлов Андрей"
    />,
  );
  const add = screen.getByRole('button', { name: 'Добавить заезд: Северное, 2026-10-20' });
  await user.click(add);
  const dialog = within(screen.getByTestId('arrival-dialog'));
  expect(dialog.getByLabelText('Количество человек')).toHaveValue(3);
  expect(dialog.getByLabelText('Дата заезда')).toBeDisabled();
  expect(dialog.getByLabelText('Общежитие')).toBeDisabled();
  expect(dialog.getAllByRole('columnheader').at(-1)).toHaveTextContent('Менеджер');
  const authors = () =>
    dialog.getAllByTestId('arrival-person-row').map((row) => row.lastElementChild?.textContent);
  expect(authors()).toEqual(['Крылова Мария', '—', 'Орлов Андрей']);
  await user.click(dialog.getByTestId('arrival-person-pick-2'));
  const picker = within(screen.getByTestId('employee-picker'));
  await user.type(picker.getByTestId('employee-picker-search'), 'Третий');
  await picker.findByTestId('employee-picker-option-third');
  await user.click(picker.getByTestId('employee-picker-submit'));
  await user.type(dialog.getByLabelText('Кол-во смен, человек 3'), '22');
  await user.click(dialog.getByRole('button', { name: 'Добавить строку' }));
  expect(dialog.getByLabelText('Количество человек')).toHaveValue(4);
  expect(dialog.getByLabelText('Кол-во смен, человек 3')).toHaveValue(22);
  expect(authors()).toEqual(['Крылова Мария', '—', 'Орлов Андрей', 'Орлов Андрей']);
  await user.click(dialog.getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() => expect(update).toHaveBeenCalledOnce());
  expect(create).not.toHaveBeenCalled();
  const [id, input] = update.mock.calls[0];
  expect(id).toBe('plan');
  expect(input).toMatchObject({ revision: 7, count: 4, custom_values: { comment: 'Группа' } });
  expect(input.people?.map((row) => row.employee_id)).toEqual([
    'first',
    'second',
    'third',
    undefined,
  ]);
  expect(input.people?.[0]).toMatchObject({ id: 'p1', custom_values: { shifts: '15' } });
  expect(JSON.stringify(input)).not.toContain('Орлов Андрей');
  expect(add).toBeEnabled();
  expect(screen.getByRole('button', { expanded: false, name: /Северное/ })).toHaveTextContent(
    '4 чел.',
  );
});

it('назначает менеджера только выбранному человеку и передаёт его ID', async () => {
  const user = userEvent.setup();
  const existing: ArrivalPlan = {
    ...plan,
    count: 2,
    people: [
      { id: 'p1', full_name: 'Иванов Иван', custom_values: {} },
      { id: 'p2', full_name: 'Петров Пётр', custom_values: {} },
    ],
    manager_names: { p1: 'Первый менеджер', p2: 'Первый менеджер' },
    manager_ids: { p1: 5, p2: 5 },
  };
  const save = vi.spyOn(personnelApi, 'updateArrival').mockResolvedValue(existing);
  render(
    <ArrivalPlanningBoard
      data={{
        ...data,
        arrival_plans: [existing],
        arrival_managers: [
          { id: 5, full_name: 'Первый менеджер' },
          { id: 6, full_name: 'Второй менеджер' },
        ],
      }}
      dormitory={1}
      mutate={mutate}
    />,
  );
  await user.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
  await user.click(screen.getByRole('button', { name: /Изменить заезд/ }));
  await user.selectOptions(screen.getByLabelText('Менеджер, человек 2'), '6');
  expect(screen.getByLabelText('Менеджер, человек 1')).toHaveDisplayValue('Первый менеджер');
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  const people = save.mock.calls[0][1].people!;
  expect(people[0]).not.toHaveProperty('manager_id');
  expect(people[1].manager_id).toBe(6);
  expect(JSON.stringify(people)).not.toContain('Второй менеджер');
});

it('возвращает прежнего менеджера при отмене замены сотрудника до сохранения', async () => {
  const user = userEvent.setup();
  const existing: ArrivalPlan = {
    ...plan,
    count: 1,
    people: [{ id: 'p1', full_name: 'Иванов Иван', custom_values: {} }],
    employee_ids: { p1: 'first' },
    manager_names: { p1: 'Крылова Мария' },
  };
  const search = vi.spyOn(personnelApi, 'searchEmployees');
  render(
    <ArrivalPlanningBoard
      data={{ ...data, arrival_plans: [existing] }}
      dormitory={1}
      mutate={mutate}
      currentManager="Орлов Андрей"
    />,
  );
  await user.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
  await user.click(screen.getByRole('button', { name: /Изменить заезд/ }));
  const dialog = within(screen.getByTestId('arrival-dialog'));
  async function replace(id: string, name: string) {
    search.mockResolvedValue({
      items: [{ id, full_name: name, personnel_number: null, phone: null, occupied: null }],
    });
    await user.click(dialog.getByTestId('arrival-person-pick-0'));
    const picker = within(screen.getByTestId('employee-picker'));
    await user.type(picker.getByTestId('employee-picker-search'), name);
    await picker.findByTestId(`employee-picker-option-${id}`);
    await user.click(picker.getByTestId('employee-picker-submit'));
  }
  await replace('second', 'Петров Пётр');
  expect(dialog.getByTestId('arrival-person-row').lastElementChild).toHaveTextContent(
    'Орлов Андрей',
  );
  await replace('first', 'Иванов Иван');
  expect(dialog.getByTestId('arrival-person-row').lastElementChild).toHaveTextContent(
    'Крылова Мария',
  );
});

it('открывает новую строку за границей первой страницы и не теряет предыдущие', async () => {
  const user = userEvent.setup();
  render(
    <ArrivalPlanningBoard
      data={data}
      dormitory={null}
      mutate={mutate}
      currentManager="Орлов Андрей"
    />,
  );
  await user.click(screen.getByRole('button', { name: 'Добавить заезд: Южное, 2026-10-20' }));
  const dialog = within(screen.getByTestId('arrival-dialog'));
  await user.type(dialog.getByLabelText('Кол-во смен, человек 1'), '14');
  await user.clear(dialog.getByLabelText('Количество человек'));
  await user.type(dialog.getByLabelText('Количество человек'), '25');
  await user.click(dialog.getByRole('button', { name: 'Добавить строку' }));
  expect(dialog.getByLabelText('Количество человек')).toHaveValue(26);
  await waitFor(() => expect(dialog.getByTestId('arrival-person-pick-25')).toHaveFocus());
  expect(dialog.getAllByTestId('arrival-person-row')).toHaveLength(1);
  await user.click(dialog.getByRole('button', { name: 'Назад' }));
  expect(dialog.getByLabelText('Кол-во смен, человек 1')).toHaveValue(14);
});

it('выбирает сотрудника в пикере и отправляет employee_id и ФИО из карточки', async () => {
  const user = userEvent.setup();
  const employee = {
    id: 'emp-1',
    full_name: 'Соколов Алексей Петрович',
    personnel_number: 'Т-1',
    phone: null,
    occupied: null,
  };
  const create = vi.spyOn(personnelApi, 'createArrival').mockResolvedValue(plan);
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [
      {
        id: 'emp-2',
        full_name: 'Соколова Анна',
        personnel_number: 'Т-2',
        phone: null,
        occupied: null,
      },
      employee,
    ],
  });
  render(<ArrivalPlanningBoard data={data} dormitory={null} mutate={mutate} />);
  await user.click(screen.getByRole('button', { name: 'Выбрать дату: 2026-10-21' }));
  await user.click(screen.getByRole('button', { name: 'Добавить заезд: Южное, 2026-10-21' }));
  const dialog = screen.getByRole('dialog', { name: 'Добавить заезд' });
  expect(within(dialog).getByText('Сотрудник не выбран')).toBeInTheDocument();
  expect(within(dialog).queryByRole('textbox', { name: 'ФИО, человек 1' })).not.toBeInTheDocument();
  await user.click(within(dialog).getByTestId('arrival-person-pick-0'));
  const picker = screen.getByTestId('employee-picker');
  expect(screen.getByRole('dialog', { name: 'Выбрать сотрудника' })).toBe(picker);
  expect(picker).toHaveTextContent('Человек № 1.');
  await user.type(within(picker).getByTestId('employee-picker-search'), 'сокол');
  expect(await within(picker).findByTestId('employee-picker-option-emp-1')).toBeInTheDocument();
  await user.click(within(picker).getByTestId('employee-picker-option-emp-1'));
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  expect(within(dialog).getByText('Соколов Алексей Петрович')).toBeInTheDocument();
  expect(within(dialog).getByTestId('arrival-person-pick-0')).toHaveTextContent('Заменить');
  await user.clear(within(dialog).getByLabelText('Количество человек'));
  await user.type(within(dialog).getByLabelText('Количество человек'), '10');
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() =>
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({
        dormitory_id: 2,
        date: '2026-10-21',
        count: 10,
        names: ['Соколов Алексей Петрович'],
        people: expect.arrayContaining([
          expect.objectContaining({
            full_name: 'Соколов Алексей Петрович',
            employee_id: 'emp-1',
          }),
        ]),
      }),
    ),
  );
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('показывает Т/н и телефон только из карточки без ручной настройки, обновляет их при замене', async () => {
  const user = userEvent.setup();
  const settings = defaultConfiguration();
  const number = settings.fields.find((item) => item.employeeField === 'personnel_number')!;
  number.id = 'old-tab-id';
  const create = vi
    .spyOn(personnelApi, 'createArrival')
    .mockImplementation(async (values) => ({ ...values, id: 'created', revision: 0 }));
  const employees = [
    {
      id: 'first',
      full_name: 'Первый сотрудник',
      personnel_number: '0001',
      phone: '+7 (999) 123-45-67',
      occupied: null,
    },
    {
      id: 'second',
      full_name: 'Второй сотрудник',
      personnel_number: 'Т-002',
      phone: null,
      occupied: null,
    },
  ];
  vi.spyOn(personnelApi, 'searchEmployees').mockImplementation(async (query) => ({
    items: employees.filter((employee) => employee.full_name.startsWith(query)),
  }));
  render(
    <ArrivalPlanningBoard
      data={{ ...data, arrival_settings: settings }}
      currentManager="Крылов Кирилл Львович"
      dormitory={null}
      mutate={mutate}
    />,
  );
  await user.click(screen.getByRole('button', { name: 'Добавить заезд: Южное, 2026-10-20' }));
  const row = within(screen.getByTestId('arrival-person-row'));
  expect(row.getAllByText('—')).toHaveLength(2);
  expect(row.getByText('Крылов Кирилл Львович')).toBeInTheDocument();
  expect(row.queryByRole('textbox')).not.toBeInTheDocument();

  async function pickEmployee(employee: (typeof employees)[number]): Promise<void> {
    await user.click(screen.getByTestId('arrival-person-pick-0'));
    const picker = within(screen.getByTestId('employee-picker'));
    await user.type(picker.getByTestId('employee-picker-search'), employee.full_name);
    await picker.findByTestId(`employee-picker-option-${employee.id}`);
    await user.click(picker.getByTestId('employee-picker-submit'));
    await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  }

  await pickEmployee(employees[0]);
  expect(row.getByText('0001')).toBeInTheDocument();
  expect(row.getByText('+7 (999) 123-45-67')).toBeInTheDocument();
  expect(row.queryByRole('textbox')).not.toBeInTheDocument();
  await user.type(screen.getByLabelText('Кол-во смен, человек 1'), '14');
  await pickEmployee(employees[1]);
  expect(row.getByText('Т-002')).toBeInTheDocument();
  expect(row.queryByText('+7 (999) 123-45-67')).not.toBeInTheDocument();
  expect(row.getByText('—')).toBeInTheDocument();
  expect(row.queryByRole('textbox')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() => expect(create).toHaveBeenCalledOnce());
  expect(create.mock.calls[0][0].people?.[0].employee_id).toBe('second');
  expect(create.mock.calls[0][0].people?.[0].custom_values).toEqual({ shifts: '14' });
});

it('скрывает поля карточки в форме, сохраняя выбор сотрудника и видимость в правой панели', async () => {
  const user = userEvent.setup();
  const settings = defaultConfiguration();
  const saveSettings = vi
    .spyOn(personnelApi, 'saveArrivalSettings')
    .mockImplementation(async (values) => ({ ...settings, ...values, revision: 1 }));
  render(<ArrivalPlanningBoard data={data} dormitory={null} mutate={mutate} />);
  await user.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
  await user.click(screen.getByRole('button', { name: 'Изменить заезд: Северное, 2026-10-20' }));
  await user.click(screen.getByRole('button', { name: 'Настроить поля' }));
  const editor = within(screen.getByRole('dialog', { name: 'Настройки плана заездов' }));
  const card = within(editor.getByRole('group', { name: 'Данные из карточки сотрудника' }));
  expect(card.queryByRole('button')).not.toBeInTheDocument();
  expect(editor.queryByRole('combobox', { name: /Источник значения/ })).not.toBeInTheDocument();
  for (const name of ['ФИО', 'Т/н', 'Номер телефона']) {
    const toggle = card.getByRole('checkbox', { name });
    expect(toggle).toBeChecked();
    await user.click(toggle);
  }
  await user.click(editor.getByRole('button', { name: 'Сохранить настройки' }));
  await waitFor(() => expect(saveSettings).toHaveBeenCalledOnce());
  const saved = saveSettings.mock.calls[0][0];
  expect(saved.display.namesInForm).toBe(false);
  expect(saved.display.visible).toEqual(settings.display.visible);
  expect(saved.fields.filter((item) => item.employeeField)).toEqual([
    expect.objectContaining({ employeeField: 'personnel_number', inForm: false }),
    expect.objectContaining({ employeeField: 'phone', inForm: false }),
  ]);
  const dialog = within(screen.getByRole('dialog', { name: 'Изменить заезд' }));
  expect(dialog.queryByText('Иванов Иван')).not.toBeInTheDocument();
  expect(
    dialog.queryByRole('columnheader', { name: /ФИО|Т\/н|Номер телефона/ }),
  ).not.toBeInTheDocument();
  expect(dialog.getByTestId('arrival-person-pick-0')).toHaveTextContent('Заменить');
  expect(dialog.getByTestId('arrival-person-pick-1')).toHaveTextContent('Выбрать сотрудника');
});

it('редактирует запись с ревизией и подтверждает удаление', async () => {
  const user = userEvent.setup();
  const update = vi.spyOn(personnelApi, 'updateArrival').mockResolvedValue(plan);
  const remove = vi.spyOn(personnelApi, 'deleteArrival').mockResolvedValue(undefined);
  render(<ArrivalPlanningBoard data={data} dormitory={1} mutate={mutate} />);
  expect(screen.queryByRole('heading', { name: /Южное/ })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
  await user.click(screen.getByRole('button', { name: 'Изменить заезд: Северное, 2026-10-20' }));
  await user.clear(screen.getByLabelText('Количество человек'));
  await user.type(screen.getByLabelText('Количество человек'), '12');
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() =>
    expect(update).toHaveBeenCalledWith(
      'plan',
      expect.objectContaining({
        dormitory_id: 1,
        date: '2026-10-20',
        count: 12,
        names: ['Иванов Иван'],
        revision: 0,
      }),
    ),
  );
  await user.click(screen.getByRole('button', { name: 'Изменить заезд: Северное, 2026-10-20' }));
  await user.click(screen.getByRole('button', { name: 'Удалить заезд' }));
  expect(remove).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: 'Да, удалить' }));
  await waitFor(() => expect(remove).toHaveBeenCalledWith('plan', 0));
});

it('разрешает количество без сотрудника и не теряет строки при уменьшении количества', async () => {
  const user = userEvent.setup();
  const create = vi.spyOn(personnelApi, 'createArrival').mockResolvedValue(plan);
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [
      {
        id: 'emp-2',
        full_name: 'Петров Пётр',
        personnel_number: 'Т-2',
        phone: null,
        occupied: null,
      },
    ],
  });
  render(<ArrivalPlanningBoard data={data} dormitory={null} mutate={mutate} />);
  await user.click(screen.getByRole('button', { name: 'Добавить заезд: Южное, 2026-10-20' }));
  await user.clear(screen.getByLabelText('Количество человек'));
  await user.type(screen.getByLabelText('Количество человек'), '2');
  await user.click(screen.getByTestId('arrival-person-pick-1'));
  const picker = screen.getByTestId('employee-picker');
  await user.type(within(picker).getByTestId('employee-picker-search'), 'Петров');
  expect(await within(picker).findByTestId('employee-picker-option-emp-2')).toBeInTheDocument();
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  await user.clear(screen.getByLabelText('Количество человек'));
  await user.type(screen.getByLabelText('Количество человек'), '1');
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Подтвердите удаление заполненных строк');
  expect(create).not.toHaveBeenCalled();
  await user.clear(screen.getByLabelText('Количество человек'));
  await user.type(screen.getByLabelText('Количество человек'), '2');
  expect(screen.getByText('Петров Пётр')).toBeInTheDocument();
  await user.clear(screen.getByLabelText('Количество человек'));
  await user.type(screen.getByLabelText('Количество человек'), '1');
  await user.click(screen.getByLabelText('Убрать эти строки при сохранении заезда'));
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() =>
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({
        dormitory_id: 2,
        date: '2026-10-20',
        count: 1,
        names: [],
      }),
    ),
  );
});

it('переключает подробности дня, добавляет заезд на выбранную дату и возвращается к сегодня', async () => {
  const user = userEvent.setup();
  render(<ArrivalPlanningBoard data={data} dormitory={null} mutate={mutate} />);
  const detail = screen.getByRole('complementary', { name: 'Заезды на выбранную дату' });
  await user.click(screen.getByRole('button', { name: 'Выбрать дату: 2026-10-22' }));
  expect(detail).toHaveTextContent('22 окт. 2026');
  expect(within(detail).queryByText('Иванов Иван')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Добавить заезд' }));
  expect(screen.getByLabelText('Дата заезда')).toHaveValue('2026-10-22');
  await user.click(screen.getByRole('button', { name: 'Закрыть окно' }));
  await user.click(screen.getByRole('button', { name: 'Следующие 7 дней' }));
  expect(detail).toHaveTextContent('27 окт. 2026');
  expect(screen.getByRole('button', { name: 'Выбрать дату: 2026-10-27' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await user.click(screen.getByRole('button', { name: 'Сегодня' }));
  expect(detail).toHaveTextContent('20 окт. 2026');
  await user.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
  expect(detail).toHaveTextContent('Иванов Иван');
});

it('следует за датой заезда при сохранении за пределами текущей недели', async () => {
  const user = userEvent.setup();
  vi.spyOn(personnelApi, 'createArrival').mockResolvedValue(plan);
  render(<ArrivalPlanningBoard data={data} dormitory={null} mutate={mutate} />);
  await user.click(screen.getByRole('button', { name: 'Добавить заезд' }));
  await user.clear(screen.getByLabelText('Дата заезда'));
  await user.type(screen.getByLabelText('Дата заезда'), '2026-11-02');
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByLabelText('Начало периода плана')).toHaveValue('2026-11-02');
  expect(screen.getByRole('button', { name: 'Выбрать дату: 2026-11-02' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
});

it('открывает все заполненные поля и людей, скрытых в краткой карточке, и обновляет просмотр после правки', async () => {
  const user = userEvent.setup();
  const configuration = defaultConfiguration();
  configuration.display.visible = ['names'];
  configuration.display.namesLimit = 3;
  const removed = configuration.fields.find((field) => field.id === 'comment')!;
  configuration.fields = configuration.fields.filter((field) => field.id !== 'comment');
  configuration.display.order = configuration.display.order.filter((id) => id !== 'comment');
  configuration.archived_fields = [{ ...removed, inForm: false }];
  const rich: ArrivalPlan = {
    ...plan,
    count: 4,
    names: ['Первый', 'Второй', 'Третий', 'Четвёртый'],
    custom_values: { comment: 'Скрытый комментарий' },
    people: Array.from({ length: 4 }, (_, index) => ({
      id: crypto.randomUUID(),
      full_name: ['Первый', 'Второй', 'Третий', 'Четвёртый'][index],
      custom_values: { shifts: String(15 + index * 5) },
    })),
  };
  vi.spyOn(personnelApi, 'updateArrival').mockImplementation(async (_id, values) => ({
    ...values,
    id: plan.id,
    revision: 1,
  }));
  render(
    <ArrivalPlanningBoard
      data={{ ...data, arrival_plans: [rich], arrival_settings: configuration }}
      dormitory={1}
      mutate={mutate}
    />,
  );
  const card = screen.getByTestId('arrival-card-plan');
  await user.click(within(card).getByRole('button', { expanded: false }));
  expect(within(card).queryByText('Скрытый комментарий')).not.toBeInTheDocument();
  expect(within(card).queryByText('Четвёртый')).not.toBeInTheDocument();
  await user.click(within(card).getByRole('button', { name: 'Показать всех (4)' }));
  expect(within(card).getByText('Четвёртый')).toBeInTheDocument();
  await user.click(within(card).getByRole('button', { name: /Полная информация/ }));
  let detail = screen.getByRole('dialog', { name: 'Информация о заезде' });
  expect(within(detail).getByText('Скрытый комментарий')).toBeInTheDocument();
  expect(within(detail).getByText('Четвёртый')).toBeInTheDocument();
  expect(within(detail).getAllByText('Кол-во смен')).toHaveLength(4);
  await user.click(within(detail).getByRole('button', { name: 'Изменить заезд' }));
  await user.clear(screen.getByLabelText('Кол-во смен, человек 1'));
  await user.type(screen.getByLabelText('Кол-во смен, человек 1'), '30');
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  detail = await screen.findByRole('dialog', { name: 'Информация о заезде' });
  expect(within(detail).getByTestId(`arrival-person-${rich.people![0].id}`)).toHaveTextContent(
    '30',
  );
  await user.click(within(detail).getByRole('button', { name: 'Закрыть' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('сохраняет настройку нового личного чекбокса и разные значения людей без потери черновика', async () => {
  const user = userEvent.setup();
  const settingsSave = vi
    .spyOn(personnelApi, 'saveArrivalSettings')
    .mockImplementation(async (values) => ({
      ...values,
      revision: values.revision + 1,
      archived_fields: [],
      used_fields: [],
    }));
  const create = vi
    .spyOn(personnelApi, 'createArrival')
    .mockImplementation(async (values) => ({ ...values, id: 'created', revision: 0 }));
  vi.spyOn(personnelApi, 'searchEmployees').mockImplementation(async (query) => ({
    items: [
      query.includes('Перв')
        ? { id: 'first', full_name: 'Первый', personnel_number: 'Т-1', phone: null, occupied: null }
        : {
            id: 'second',
            full_name: 'Второй',
            personnel_number: 'Т-2',
            phone: null,
            occupied: null,
          },
    ],
  }));
  render(<ArrivalPlanningBoard data={data} dormitory={null} mutate={mutate} />);
  await user.click(screen.getByRole('button', { name: 'Добавить заезд: Южное, 2026-10-20' }));
  await user.clear(screen.getByLabelText('Количество человек'));
  await user.type(screen.getByLabelText('Количество человек'), '2');
  await user.click(screen.getByTestId('arrival-person-pick-0'));
  let picker = screen.getByTestId('employee-picker');
  await user.type(within(picker).getByTestId('employee-picker-search'), 'Первый');
  expect(await within(picker).findByTestId('employee-picker-option-first')).toBeInTheDocument();
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  await user.click(screen.getByRole('button', { name: 'Настроить поля' }));
  await user.click(screen.getByRole('button', { name: 'Добавить поле' }));
  const editor = screen.getByRole('dialog', { name: 'Настройки плана заездов' });
  await user.clear(within(editor).getByLabelText('Название поля'));
  await user.type(within(editor).getByLabelText('Название поля'), 'Допуск');
  await user.selectOptions(
    within(editor).getByRole('combobox', { name: /Где заполнять/ }),
    'person',
  );
  await user.selectOptions(within(editor).getByLabelText('Тип поля'), 'checkbox');
  await user.click(within(editor).getByRole('button', { name: 'Сохранить настройки' }));
  expect(await screen.findByText('Первый')).toBeInTheDocument();
  await user.click(screen.getByLabelText('Допуск, человек 1'));
  await user.click(screen.getByTestId('arrival-person-pick-1'));
  picker = screen.getByTestId('employee-picker');
  await user.type(within(picker).getByTestId('employee-picker-search'), 'Второй');
  expect(await within(picker).findByTestId('employee-picker-option-second')).toBeInTheDocument();
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() => expect(create).toHaveBeenCalledOnce());
  const field = settingsSave.mock.calls[0][0].fields.find((item) => item.label === 'Допуск')!;
  const saved = create.mock.calls[0][0];
  expect(saved.settings_revision).toBe(1);
  expect(saved.people?.map((person) => person.full_name)).toEqual(['Первый', 'Второй']);
  expect(saved.people?.map((person) => person.employee_id)).toEqual(['first', 'second']);
  expect(saved.people?.map((person) => person.custom_values[field.id])).toEqual([true, false]);
});

it('проверяет обязательные личные поля также на следующей странице людей', async () => {
  const user = userEvent.setup();
  const configuration = defaultConfiguration();
  configuration.fields[0].required = true;
  const many: ArrivalPlan = {
    ...plan,
    count: 26,
    people: Array.from({ length: 26 }, (_, index) => ({
      id: crypto.randomUUID(),
      full_name: `Человек ${index + 1}`,
      custom_values: { shifts: index === 25 ? '' : '15' },
    })),
  };
  const update = vi.spyOn(personnelApi, 'updateArrival').mockResolvedValue(many);
  render(
    <ArrivalPlanningBoard
      data={{ ...data, arrival_plans: [many], arrival_settings: configuration }}
      dormitory={1}
      mutate={mutate}
    />,
  );
  await user.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
  await user.click(screen.getByRole('button', { name: 'Изменить заезд: Северное, 2026-10-20' }));
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  expect(update).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent('человека № 26');
  await user.type(screen.getByLabelText('Кол-во смен, человек 26'), '30');
  await user.click(screen.getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() => expect(update).toHaveBeenCalledOnce());
  expect(update.mock.calls[0][1].people).toHaveLength(26);
});

it('заменяет выбранного сотрудника и показывает отказ сервера дословно', async () => {
  const user = userEvent.setup();
  const withEmployee: ArrivalPlan = {
    ...plan,
    count: 1,
    names: ['Соколов Алексей Петрович'],
    people: [{ id: 'alex', full_name: 'Соколов Алексей Петрович', custom_values: {} }],
    employee_ids: { alex: 'emp-old' },
  };
  const update = vi
    .spyOn(personnelApi, 'updateArrival')
    .mockRejectedValue(new ApiError(409, 'Этот сотрудник уже есть в заезде'));
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [
      {
        id: 'emp-new',
        full_name: 'Новиков Иван',
        personnel_number: 'Т-3',
        phone: null,
        occupied: null,
      },
    ],
  });
  render(
    <ArrivalPlanningBoard
      data={{ ...data, arrival_plans: [withEmployee], arrival_settings: defaultConfiguration() }}
      dormitory={1}
      mutate={mutate}
    />,
  );
  await user.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
  await user.click(screen.getByRole('button', { name: 'Изменить заезд: Северное, 2026-10-20' }));
  const dialog = screen.getByRole('dialog', { name: 'Изменить заезд' });
  expect(within(dialog).getByTestId('arrival-person-pick-0')).toHaveTextContent('Заменить');
  await user.click(within(dialog).getByTestId('arrival-person-pick-0'));
  const picker = screen.getByTestId('employee-picker');
  await user.type(within(picker).getByTestId('employee-picker-search'), 'Новиков');
  expect(await within(picker).findByTestId('employee-picker-option-emp-new')).toBeInTheDocument();
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  expect(within(dialog).getByText('Новиков Иван')).toBeInTheDocument();
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить заезд' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    'Этот сотрудник уже есть в заезде',
  );
  expect(update).toHaveBeenCalledWith(
    'plan',
    expect.objectContaining({
      people: [
        expect.objectContaining({
          id: 'alex',
          full_name: 'Новиков Иван',
          employee_id: 'emp-new',
        }),
      ],
    }),
  );
});

it('сохраняет окно и настройки при ошибке сервера и защищает тип заполненного поля', async () => {
  const user = userEvent.setup();
  const configuration = defaultConfiguration();
  configuration.used_fields = ['shifts'];
  vi.spyOn(personnelApi, 'saveArrivalSettings').mockRejectedValue(
    new ApiError(409, 'Настройки уже изменены'),
  );
  render(
    <ArrivalPlanningBoard
      data={{ ...data, arrival_settings: configuration }}
      dormitory={1}
      mutate={mutate}
    />,
  );
  await user.click(screen.getByRole('button', { name: 'Настроить вид' }));
  const editor = screen.getByRole('dialog', { name: 'Настройки плана заездов' });
  expect(within(editor).getByLabelText('Тип поля')).toBeDisabled();
  expect(within(editor).getByRole('combobox', { name: /Где заполнять/ })).toBeDisabled();
  await user.click(within(editor).getByRole('button', { name: 'Сохранить настройки' }));
  expect(await within(editor).findByRole('alert')).toHaveTextContent('Настройки уже изменены');
  expect(within(editor).getByLabelText('Название поля')).toHaveValue('Кол-во смен');
});

it('после изменения карточки из формы заезда обновляет данные сотрудника и сохраняет введённые смены', async () => {
  const user = userEvent.setup();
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
    dormitories: data.dormitories,
    detail: { employee_id: 'emp-1', notes: [], events: [], merges: [] },
  });
  vi.spyOn(personnelApi, 'updateEmployee').mockResolvedValue({ ok: true });
  const bound: ArrivalPlan = {
    ...plan,
    count: 1,
    names: ['Соколов Алексей Петрович'],
    people: [{ id: 'alex', full_name: 'Соколов Алексей Петрович', custom_values: {} }],
    employee_ids: { alex: 'emp-1' },
  };
  render(
    <ArrivalPlanningBoard
      data={{
        ...data,
        arrival_plans: [bound],
        arrival_settings: defaultConfiguration(),
      }}
      dormitory={1}
      mutate={mutate}
    />,
  );
  await user.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
  await user.click(screen.getByRole('button', { name: 'Изменить заезд: Северное, 2026-10-20' }));
  const dialog = screen.getByRole('dialog', { name: 'Изменить заезд' });
  await user.type(within(dialog).getByLabelText('Кол-во смен, человек 1'), '14');
  const link = within(dialog).getByTestId('arrival-person-link-0');
  expect(link).toHaveTextContent('Соколов Алексей Петрович');
  await user.click(link);
  expect(await screen.findByTestId('personnel-profile')).toBeInTheDocument();
  expect(profile).toHaveBeenCalledWith({ employeeId: 'emp-1' }, expect.any(AbortSignal));
  const updated = { full_name: 'Соколов Алексей', personnel_number: '0003', phone: '+71111111111' };
  profile.mockResolvedValue({
    employee: { ...employee, ...updated },
    dormitories: data.dormitories,
    detail: { employee_id: 'emp-1', notes: [], events: [], merges: [] },
  });
  const card = within(screen.getByTestId('personnel-profile'));
  await user.click(card.getByRole('button', { name: 'Уточнить данные' }));
  await user.clear(card.getByTestId('personnel-edit-full-name'));
  await user.type(card.getByTestId('personnel-edit-full-name'), updated.full_name);
  await user.clear(card.getByTestId('personnel-edit-personnel-number'));
  await user.type(card.getByTestId('personnel-edit-personnel-number'), updated.personnel_number);
  await user.type(card.getByTestId('personnel-edit-phone'), updated.phone);
  await user.click(card.getByTestId('personnel-edit-save'));
  expect(await card.findByRole('heading', { name: updated.full_name })).toBeInTheDocument();
  await user.click(card.getByRole('button', { name: 'Закрыть окно' }));
  expect(within(dialog).getByLabelText('Кол-во смен, человек 1')).toHaveValue(14);
  for (const value of Object.values(updated)) {
    expect(within(dialog).getByText(value)).toBeInTheDocument();
    expect(within(screen.getByTestId('arrival-card-plan')).getByText(value)).toBeInTheDocument();
  }
});
