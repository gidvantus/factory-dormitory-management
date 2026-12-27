import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../../api/client';
import { personnelApi } from '../../../api/personnel';
import type { ArrivalPlan, ArrivalVisit, Employee } from '../../../api/personnel';
import { ArrivalPlanningBoard } from './ArrivalPlanningBoard';
import { defaultConfiguration } from './adapter';

afterEach(() => vi.restoreAllMocks());
const plan: ArrivalPlan = {
  id: 'plan',
  dormitory_id: 1,
  date: '2026-10-27',
  count: 2,
  names: ['Александр Волков', 'Михаил Соколов'],
  people: [
    {
      id: 'alex',
      full_name: 'Александр Волков',
      custom_values: { shifts: '15', workdate: '2026-10-28' },
    },
    { id: 'mikhail', full_name: 'Михаил Соколов', custom_values: { shifts: '30' } },
  ],
  custom_values: { comment: 'Встреча в 09:00' },
  revision: 4,
};
const state = (status: ArrivalVisit['status']): ArrivalVisit => ({
  status,
  arrived_on: '2026-10-27',
  origin: null,
  destination: null,
  history: [],
  settlement: null,
  resident: null,
  employee_id: null,
});
const mutate = async (action: () => Promise<unknown>): Promise<void> => {
  await action();
};
function show(arrival = plan): void {
  render(
    <MemoryRouter>
      <ArrivalPlanningBoard
        data={{
          today: '2026-10-27',
          dormitories: [
            { id: 1, name: 'Северное', client_name: 'Клиент', is_archived: false },
            { id: 2, name: 'Южное', client_name: 'Завод', is_archived: false },
            { id: 3, name: 'Закрыто', client_name: '', is_archived: true },
          ],
          arrival_plans: [arrival],
          arrival_settings: defaultConfiguration(),
        }}
        dormitory={1}
        mutate={mutate}
      />
    </MemoryRouter>,
  );
  if (arrival.count)
    fireEvent.click(screen.getByRole('button', { name: /Северное/, expanded: false }));
}

it('показывает всех по умолчанию и открывает карточку по ФИО в плане и полной информации', async () => {
  const user = userEvent.setup();
  const employee = (id: string, fullName: string, memberIds = [id]): Employee => ({
    id,
    full_name: fullName,
    phone: null,
    personnel_number: null,
    member_ids: memberIds,
    identity_status: 'confirmed',
    current: [],
    sources: [],
    history_dormitory_ids: [],
    variants: {},
  });
  const people = [
    ...plan.people!,
    { id: 'third', full_name: 'Иван Смирнов', custom_values: {} },
    { id: 'fourth', full_name: 'Виктор Петров', custom_values: {} },
    { id: 'fifth', full_name: 'Мария Кузнецова', custom_values: {} },
  ];
  const workspace = vi.spyOn(personnelApi, 'workspace');
  const detail = vi.spyOn(personnelApi, 'detail');
  const response = (match: Employee) => ({
    employee: match,
    dormitories: [],
    detail: { employee_id: match.id, events: [], notes: [], merges: [] },
  });
  const load = vi
    .spyOn(personnelApi, 'profile')
    .mockResolvedValueOnce(
      response(employee('victor', 'Виктор Петров (уточнено)', ['victor', 'old-victor'])),
    )
    .mockResolvedValueOnce(response(employee('mikhail', 'Михаил  Соколов')))
    .mockRejectedValueOnce(new ApiError(409, 'Найдено несколько карточек с таким ФИО.'));
  show({ ...plan, people, count: people.length, employee_ids: { fourth: 'old-victor' } });
  const card = within(screen.getByTestId('arrival-card-plan'));
  expect(card.getAllByRole('listitem')).toHaveLength(5);
  await user.click(card.getByRole('button', { name: 'Виктор Петров' }));
  let profile = await screen.findByTestId('personnel-profile');
  expect(profile).toHaveTextContent('Виктор Петров (уточнено)');
  expect(load).toHaveBeenNthCalledWith(1, { employeeId: 'old-victor' }, expect.any(AbortSignal));
  await user.click(within(profile).getByRole('button', { name: 'Закрыть окно' }));

  await user.click(card.getByRole('button', { name: /Полная информация/ }));
  let details = within(screen.getByRole('dialog', { name: 'Информация о заезде' }));
  await user.click(details.getByRole('button', { name: 'Михаил Соколов' }));
  profile = await screen.findByTestId('personnel-profile');
  expect(load).toHaveBeenNthCalledWith(2, { fullName: 'Михаил Соколов' }, expect.any(AbortSignal));
  expect(screen.queryByRole('dialog', { name: 'Информация о заезде' })).not.toBeInTheDocument();
  await user.keyboard('{Escape}');
  expect(profile).not.toBeInTheDocument();
  details = within(screen.getByRole('dialog', { name: 'Информация о заезде' }));
  await user.click(details.getByRole('button', { name: 'Иван Смирнов' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Найдено несколько карточек');
  expect(load).toHaveBeenNthCalledWith(3, { fullName: 'Иван Смирнов' }, expect.any(AbortSignal));
  expect(workspace).not.toHaveBeenCalled();
  expect(detail).not.toHaveBeenCalled();
});

it.each([
  ['expected', 'Ожидается'],
  ['arrived', 'Приехал'],
  ['no_show', 'Не приехал'],
] as const)(
  'показывает «%s» и разрешённые действия в обоих представлениях',
  async (status, label) => {
    const user = userEvent.setup();
    show({
      ...plan,
      workflow: {
        alex: {
          ...state(status),
          history: [{ action: status, at: '2026-10-27T09:00:00Z', date: plan.date }],
        },
      },
    });
    const assertActions = (row: HTMLElement) => {
      expect(row).toHaveAttribute('data-status', status);
      expect(within(row).getByText(label)).toBeInTheDocument();
      const actions = within(row);
      expect(actions.getByRole('button', { name: 'Александр Волков' })).toBeEnabled();
      expect(actions.queryByRole('button', { name: /^(Приехал|Не приехал)$/ })).toBeNull();
      for (const name of [/Удалить из плана/, 'Отменил приезд', 'Перенес приезд']) {
        expect(!!actions.queryByRole('button', { name })).toBe(status !== 'arrived');
      }
    };
    const card = within(screen.getByTestId('arrival-card-plan'));
    assertActions(card.getByTestId('arrival-person-alex'));
    expect(
      screen.getByText(`Ожидается за период: ${status === 'expected' ? 2 : 1} чел.`),
    ).toBeInTheDocument();
    await user.click(card.getByRole('button', { name: /Полная информация/ }));
    const dialog = within(screen.getByTestId('arrival-details-dialog'));
    assertActions(dialog.getByTestId('arrival-person-alex'));
    await user.click(dialog.getByText('История отметок · 1'));
    expect(dialog.getByText(new RegExp(`^${label} · 27 окт`))).toBeVisible();
    expect(dialog.getByRole('button', { name: 'Изменить заезд' })).toBeEnabled();
  },
);

it('удаляет только выбранную строку после подтверждения из полной информации', async () => {
  const user = userEvent.setup();
  const change = vi.spyOn(personnelApi, 'changeArrivalPerson').mockResolvedValue({
    plans: [
      { ...plan, revision: 5, count: 1, people: plan.people?.slice(1), names: plan.names.slice(1) },
    ],
    deleted_plan_ids: [],
  });
  show();
  await user.click(screen.getByRole('button', { name: 'Полная информация о заезде: Северное' }));
  const remove = () =>
    within(screen.getByTestId('arrival-details-dialog')).getByRole('button', {
      name: 'Удалить из плана: Александр Волков',
    });
  await user.click(remove());
  await user.click(screen.getByRole('button', { name: 'Назад' }));
  expect(change).not.toHaveBeenCalled();
  await user.click(remove());
  await user.click(screen.getByRole('button', { name: 'Удалить из плана' }));
  expect(change).toHaveBeenCalledWith(plan, 'alex', 'delete', undefined);
  const details = within(await screen.findByTestId('arrival-details-dialog'));
  expect(details.queryByText('Александр Волков')).toBeNull();
  expect(details.getByText('Михаил Соколов')).toBeVisible();
});

it('показывает отмену отдельно от неявки и исключает её из ожидаемых', async () => {
  const user = userEvent.setup();
  const change = vi.spyOn(personnelApi, 'changeArrivalPerson').mockResolvedValue({
    plans: [{ ...plan, revision: 5, workflow: { alex: state('cancelled') } }],
    deleted_plan_ids: [],
  });
  show();
  const alex = () => within(screen.getByTestId('arrival-person-alex'));
  await user.click(alex().getByRole('button', { name: 'Отменил приезд' }));
  await user.click(screen.getByRole('button', { name: 'Подтвердить отмену' }));
  expect(change).toHaveBeenCalledWith(plan, 'alex', 'cancel', undefined);
  expect(alex().getByText('Отменил')).toBeVisible();
  expect(alex().queryByText('Отменил приезд')).toBeNull();
  expect(alex().getByRole('button', { name: 'Перенес приезд' })).toBeEnabled();
  expect(screen.getByText('Отменили').nextElementSibling).toHaveTextContent('1');
  expect(screen.getByText('Не приехали').nextElementSibling).toHaveTextContent('0');
  expect(screen.getByText('Ожидается за период: 1 чел.')).toBeInTheDocument();
});

it('переносит в другое общежитие даже при фильтре и не теряет выбор при ошибке', async () => {
  const user = userEvent.setup();
  const one = {
    ...plan,
    people: plan.people?.slice(0, 1),
    count: 1,
    names: plan.names.slice(0, 1),
  };
  const target = { ...one, id: 'new-plan', dormitory_id: 2, date: '2026-11-17' };
  const change = vi
    .spyOn(personnelApi, 'changeArrivalPerson')
    .mockRejectedValueOnce(new ApiError(409, 'Этот сотрудник уже есть в выбранном заезде.'))
    .mockResolvedValueOnce({ plans: [target], deleted_plan_ids: [one.id] });
  show(one);
  await user.click(screen.getByRole('button', { name: 'Перенес приезд' }));
  const modal = within(screen.getByTestId('arrival-person-action'));
  const save = modal.getByRole('button', { name: 'Перенести приезд' });
  expect(save).toBeDisabled();
  expect(modal.queryByRole('option', { name: 'Закрыто' })).toBeNull();
  await user.selectOptions(modal.getByLabelText('Общежитие'), '2');
  expect(save).toBeEnabled();
  await user.click(save);
  expect(await modal.findByRole('alert')).toHaveTextContent('уже есть');
  expect(modal.getByLabelText('Общежитие')).toHaveValue('2');
  fireEvent.change(modal.getByLabelText('Дата заезда'), { target: { value: target.date } });
  await user.click(save);
  expect(change).toHaveBeenLastCalledWith(one, 'alex', 'reschedule', {
    dormitory_id: 2,
    date: target.date,
  });
  expect(screen.queryByTestId('arrival-card-plan')).toBeNull();
  expect(screen.getByText(/Приезд перенесён · Южное/)).toBeVisible();
});

it('показывает прежнюю отметку заселения как прибытие без переходов в проживающие', () => {
  show({
    ...plan,
    workflow: { alex: { ...state('settled'), resident: { id: 42, dormitory_id: 1 } } },
  });
  const alex = screen.getByTestId('arrival-person-alex');
  expect(alex).toHaveAttribute('data-status', 'arrived');
  expect(within(alex).getByText('Приехал')).toBeInTheDocument();
  expect(within(alex).queryByRole('link')).not.toBeInTheDocument();
  expect(within(alex).queryByRole('button', { name: 'Изменить статус' })).not.toBeInTheDocument();
});

it('Escape в пикере закрывает только пикер, форму заезда не трогает', async () => {
  const user = userEvent.setup();
  show({ ...plan, count: 0, people: [], names: [], workflow: {} });
  await user.click(screen.getByRole('button', { name: 'Добавить заезд: Северное, 2026-10-27' }));
  const dialog = screen.getByRole('dialog');
  await user.click(within(dialog).getByTestId('arrival-person-pick-0'));
  expect(screen.getByTestId('employee-picker')).toBeInTheDocument();
  await user.keyboard('{Escape}');
  await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  expect(screen.getByTestId('arrival-dialog')).toBeInTheDocument();
});

it('Escape в пикере при фокусе на body закрывает только пикер', async () => {
  const user = userEvent.setup();
  show({ ...plan, count: 0, people: [], names: [], workflow: {} });
  await user.click(screen.getByRole('button', { name: 'Добавить заезд: Северное, 2026-10-27' }));
  const dialog = screen.getByRole('dialog');
  await user.click(within(dialog).getByTestId('arrival-person-pick-0'));
  expect(screen.getByTestId('employee-picker')).toBeInTheDocument();
  // Клик по неинтерактивному тексту пикера в браузере уводит фокус на body.
  const active = document.activeElement;
  expect(active).toBeInstanceOf(HTMLElement);
  (active as HTMLElement).blur();
  expect(document.activeElement).toBe(document.body);
  await user.keyboard('{Escape}');
  await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  expect(screen.getByTestId('arrival-dialog')).toBeInTheDocument();
});

it('позволяет добавить человека в освободившийся день без перенесённых строк в форме', async () => {
  const user = userEvent.setup();
  const update = vi
    .spyOn(personnelApi, 'updateArrival')
    .mockResolvedValue({ ...plan, revision: 6 });
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [
      {
        id: 'new',
        full_name: 'Новый человек',
        personnel_number: 'Т-9',
        phone: null,
        occupied: null,
      },
    ],
  });
  show({ ...plan, count: 0, people: [], names: [], workflow: {} });
  expect(screen.queryByTestId('arrival-person-alex')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Добавить заезд: Северное, 2026-10-27' }));
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).queryByRole('textbox', { name: 'ФИО, человек 1' })).not.toBeInTheDocument();
  await user.click(within(dialog).getByTestId('arrival-person-pick-0'));
  const picker = screen.getByTestId('employee-picker');
  await user.type(within(picker).getByTestId('employee-picker-search'), 'Новый');
  expect(await within(picker).findByTestId('employee-picker-option-new')).toBeInTheDocument();
  await user.click(within(picker).getByTestId('employee-picker-submit'));
  await waitFor(() => expect(screen.queryByTestId('employee-picker')).not.toBeInTheDocument());
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить заезд' }));
  await waitFor(() => expect(update).toHaveBeenCalled());
  expect(update).toHaveBeenCalledWith(
    'plan',
    expect.objectContaining({
      count: 1,
      revision: 4,
      people: [expect.objectContaining({ full_name: 'Новый человек', employee_id: 'new' })],
    }),
  );
});
