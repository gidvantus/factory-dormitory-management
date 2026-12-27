import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';

import { api, ApiError } from '../../api/client';
import type { Dormitory, Resident, ResidentTransferPreview } from '../../api/client';
import { defaultColumns, mockTableFetch } from '../../test/tableColumns';
import { todayDate } from '../dashboard/dates';
import { ResidentsTable } from './ResidentsTable';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const resident: Resident = {
  id: 3,
  gender: null,
  personnel_number: '123',
  full_name: 'Иванов Иван',
  hostel_id: null,
  hostel_name: null,
  shift_start: null,
  shift_count: null,
  shift_end: null,
  phone: null,
  medical_book: null,
  notes: null,
};
const dormitories: Dormitory[] = [7, 8, 9, 10].map((id) => ({
  id,
  name: `Общежитие ${id}`,
  client_name: `Клиент ${id}`,
  is_archived: id === 9,
  created_at: '2026-10-01T00:00:00Z',
}));
const transferResult = { outflow_id: 11, inflow_id: 12 };
const chosenDeparture = '2026-10-20';
const outflowColumns = defaultColumns('outflow');

function plan(target = 8, loss = false): ResidentTransferPreview {
  return {
    target_dormitory_id: target,
    matched_columns: loss ? ['ФИО'] : ['ФИО', 'Т/н'],
    warnings: loss ? [{ column: 'Т/н', reason: 'В новом общежитии нет этого столбца' }] : [],
    empty_columns: [],
    preview_token: String(target).repeat(64),
    outflow: {
      matched_columns: ['ФИО', 'Т/н'],
      warnings: [],
      empty_columns: [],
      departure_date: '2026-10-19',
      payments_to_delete: { advance: 2, settlement: 1 },
      preview_token: 'a'.repeat(64),
      fields: {
        reason_column: outflowColumns.find((column) => column.builtin_key === 'reason')!,
        departure_column: outflowColumns.find((column) => column.builtin_key === 'departure_date')!,
        reasons: [{ value: 'Перевод', label: 'Перевод' }],
      },
    },
  };
}

function setup() {
  mockTableFetch((url) =>
    url.includes('/residents?')
      ? { status: 200, body: { residents: [{ ...resident }], hostels: [] } }
      : { status: 404 },
  );
  vi.spyOn(api, 'dormitories').mockResolvedValue(dormitories);
  const preview = vi
    .spyOn(api, 'previewResidentTransfer')
    .mockImplementation(async (_source, _resident, target) => plan(target, target === 10));
  const transfer = vi.spyOn(api, 'transferResident').mockResolvedValue(transferResult);
  return { preview, transfer };
}

async function chooseReason(dialog: HTMLElement, user: ReturnType<typeof userEvent.setup>) {
  await user.selectOptions(await within(dialog).findByLabelText('Причина оттока'), 'Перевод');
}

it('требует исправить будущую дату, подставленную из исходной строки', async () => {
  const { preview, transfer } = setup();
  const initial = plan(8, false);
  preview.mockResolvedValue({
    ...initial,
    outflow: { ...initial.outflow, departure_date: '2099-12-31' },
  });
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  await user.click(within(row).getByRole('button', { name: 'Перевести' }));
  const dialog = screen.getByRole('dialog', { name: 'Перевести проживающего' });
  await user.selectOptions(
    await within(dialog).findByLabelText('В какое общежитие перевести'),
    '8',
  );
  await chooseReason(dialog, user);
  const input = within(dialog).getByLabelText('Дата оттока');
  const submit = within(dialog).getByRole('button', { name: 'Перевести' });
  expect(input).toHaveValue('2099-12-31');
  expect(submit).toBeDisabled();
  expect(transfer).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: todayDate() } });
  expect(submit).toBeEnabled();
});

it('выбирает другое активное общежитие, переносит строку только после успеха и блокирует повтор во время запроса', async () => {
  const { transfer } = setup();
  let finish!: (value: typeof transferResult) => void;
  transfer.mockImplementation(() => new Promise((resolve) => (finish = resolve)));
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  await user.click(within(row).getByRole('button', { name: 'Перевести' }));
  const dialog = screen.getByRole('dialog', { name: 'Перевести проживающего' });
  const selector = await within(dialog).findByRole('combobox', {
    name: 'В какое общежитие перевести',
  });
  expect(
    within(selector).queryByRole('option', { name: 'Общежитие 7 — Клиент 7' }),
  ).not.toBeInTheDocument();
  expect(
    within(selector).queryByRole('option', { name: 'Общежитие 9 — Клиент 9' }),
  ).not.toBeInTheDocument();
  await user.selectOptions(selector, '8');
  const prior = within(
    await within(dialog).findByRole('region', { name: 'Отток в прежнем общежитии' }),
  );
  expect(prior.getByText('Записи выплат к удалению — аванс 2, расчёт 1.')).toBeInTheDocument();
  expect(within(dialog).getByRole('region', { name: 'Приток в новом общежитии' })).toBeVisible();
  expect(within(dialog).getByText(/статусом «Ожидает»/)).toBeInTheDocument();
  expect(within(dialog).queryByLabelText('Дата заселения')).not.toBeInTheDocument();
  const button = within(dialog).getByRole('button', { name: 'Перевести' });
  const departure = prior.getByLabelText('Дата оттока');
  expect(departure).toHaveAttribute('max', todayDate());
  expect(departure).toHaveValue('2026-10-19');
  expect(button).toBeDisabled();
  await chooseReason(dialog, user);
  fireEvent.change(departure, { target: { value: '2099-12-31' } });
  expect(prior.getByRole('alert')).toHaveTextContent('позже сегодняшнего дня');
  expect(button).toBeDisabled();
  await user.click(button);
  expect(transfer).not.toHaveBeenCalled();
  fireEvent.change(departure, { target: { value: '' } });
  expect(button).toBeDisabled();
  fireEvent.change(departure, { target: { value: chosenDeparture } });
  await user.click(button);
  expect(row).toBeInTheDocument();
  expect(button).toBeDisabled();
  expect(within(dialog).getByRole('button', { name: 'Отмена' })).toBeDisabled();
  await user.click(button);
  expect(transfer).toHaveBeenCalledTimes(1);
  expect(transfer).toHaveBeenCalledWith('7', 3, 8, expect.any(String), '8'.repeat(64), false, {
    reason: 'Перевод',
    departure_date: chosenDeparture,
  });
  await act(async () => finish(transferResult));
  await waitFor(() => expect(screen.queryByTestId('resident-3')).not.toBeInTheDocument());
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent(
    'В общежитии «Общежитие 8» он ожидает заселения в «Притоке».',
  );
});

it('показывает несовпадающие столбцы, требует подтверждения, отменяет перевод и сохраняет строку при ошибке', async () => {
  const { transfer } = setup();
  transfer
    .mockRejectedValueOnce(new ApiError(503, 'Не удалось перевести'))
    .mockResolvedValue(transferResult);
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  const trigger = within(row).getByRole('button', { name: 'Перевести' });
  await user.click(trigger);
  let dialog = screen.getByRole('dialog');
  await user.selectOptions(await within(dialog).findByRole('combobox'), '10');
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    'Т/н — В новом общежитии нет этого столбца',
  );
  expect(within(dialog).getByRole('button', { name: 'Перевести' })).toBeDisabled();
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
  expect(transfer).not.toHaveBeenCalled();
  expect(trigger).toHaveFocus();
  expect(row).toBeInTheDocument();
  await user.click(trigger);
  dialog = screen.getByRole('dialog');
  await user.selectOptions(within(dialog).getByLabelText('В какое общежитие перевести'), '10');
  await chooseReason(dialog, user);
  await user.click(
    await within(dialog).findByRole('checkbox', {
      name: 'Подтверждаю перевод без перечисленных полей',
    }),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Перевести' }));
  expect(await within(dialog).findByText('Не удалось перевести')).toBeInTheDocument();
  expect(within(row).getByRole('cell', { name: '123' })).toBeInTheDocument();
  await user.click(within(dialog).getByRole('button', { name: 'Перевести' }));
  await waitFor(() => expect(screen.queryByTestId('resident-3')).not.toBeInTheDocument());
  expect(transfer.mock.calls[1][5]).toBe(true);
});

it('после изменения данных повторяет сравнение и запрашивает новое подтверждение', async () => {
  const { preview, transfer } = setup();
  preview
    .mockResolvedValueOnce(plan())
    .mockResolvedValue({ ...plan(8, true), preview_token: 'a'.repeat(64) });
  transfer
    .mockRejectedValueOnce(
      new ApiError(409, 'Данные или столбцы изменились. Повторно проверьте перевод'),
    )
    .mockResolvedValue(transferResult);
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  await user.click(
    within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Перевести' }),
  );
  const dialog = screen.getByRole('dialog');
  await user.selectOptions(await within(dialog).findByRole('combobox'), '8');
  await chooseReason(dialog, user);
  const button = within(dialog).getByRole('button', { name: 'Перевести' });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  const checkbox = await within(dialog).findByRole('checkbox');
  expect(checkbox).not.toBeChecked();
  expect(button).toBeDisabled();
  expect(preview).toHaveBeenCalledTimes(2);
  expect(transfer).toHaveBeenCalledTimes(1);
  await user.click(checkbox);
  await user.click(button);
  await waitFor(() => expect(screen.queryByTestId('resident-3')).not.toBeInTheDocument());
  expect(transfer.mock.calls[1][4]).toBe('a'.repeat(64));
  expect(transfer.mock.calls[1][5]).toBe(true);
});

it('сохраняет отдельные соответствия для оттока и будущего заселения, сохраняя введённую дату', async () => {
  const { preview, transfer } = setup();
  const current = plan();
  const source = { id: 45, name: 'Фамилия Имя Отчество' };
  const destination = {
    ...current,
    column_choices: [{ source, targets: [{ id: 82, name: 'ФИО' }], target_id: null }],
  };
  preview
    .mockResolvedValueOnce({
      ...destination,
      outflow: {
        ...current.outflow,
        column_choices: [{ source, targets: [{ id: 81, name: 'ФИО' }], target_id: null }],
        warnings: [{ column: source.name, reason: 'Выберите столбец для Оттока' }],
      },
    })
    .mockResolvedValueOnce({
      ...destination,
      outflow: { ...current.outflow, departure_date: '2026-10-21' },
    })
    .mockResolvedValue({ ...current, preview_token: 'c'.repeat(64) });
  const save = vi.spyOn(api, 'saveTransferColumns').mockResolvedValue(undefined);
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  await user.click(
    within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Перевести' }),
  );
  const dialog = screen.getByRole('dialog');
  await user.selectOptions(within(dialog).getByLabelText('В какое общежитие перевести'), '8');
  await chooseReason(dialog, user);
  const prior = within(within(dialog).getByRole('region', { name: 'Отток в прежнем общежитии' }));
  expect(prior.getByRole('alert')).toHaveTextContent('Выберите столбец для Оттока');
  expect(within(dialog).getByRole('button', { name: 'Перевести' })).toBeDisabled();
  fireEvent.change(prior.getByLabelText('Дата оттока'), { target: { value: chosenDeparture } });
  await user.selectOptions(prior.getByLabelText(`Столбец назначения для «${source.name}»`), '81');
  await user.click(prior.getByRole('button', { name: 'Сохранить соответствия' }));
  expect(save).toHaveBeenNthCalledWith(
    1,
    '7',
    { source: 'residents', target: 'outflow' },
    { 45: 81 },
  );

  const next = within(
    await within(dialog).findByRole('region', { name: 'Приток в новом общежитии' }),
  );
  await user.selectOptions(next.getByLabelText(`Столбец назначения для «${source.name}»`), '82');
  await user.click(next.getByRole('button', { name: 'Сохранить соответствия' }));
  expect(save).toHaveBeenNthCalledWith(
    2,
    '7',
    { source: 'residents', target: 'residents', targetDormitoryId: 8 },
    { 45: 82 },
  );

  const submit = within(dialog).getByRole('button', { name: 'Перевести' });
  await waitFor(() => expect(submit).toBeEnabled());
  expect(within(dialog).getByLabelText('Дата оттока')).toHaveValue(chosenDeparture);
  await user.click(submit);
  expect(transfer).toHaveBeenCalledWith('7', 3, 8, expect.any(String), 'c'.repeat(64), false, {
    reason: 'Перевод',
    departure_date: chosenDeparture,
  });
});

it('не подменяет сравнение устаревшим ответом после смены выбранного общежития', async () => {
  const { preview, transfer } = setup();
  let finish!: (value: ResidentTransferPreview) => void;
  preview.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)));
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  await user.click(
    within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Перевести' }),
  );
  const dialog = screen.getByRole('dialog');
  const selector = await within(dialog).findByRole('combobox');
  await user.selectOptions(selector, '8');
  await user.selectOptions(selector, '10');
  await within(dialog).findByRole('checkbox');
  await act(async () => finish(plan(8)));
  expect(selector).toHaveValue('10');
  expect(within(dialog).getByRole('alert')).toHaveTextContent('Т/н');
  expect(within(dialog).getByRole('button', { name: 'Перевести' })).toBeDisabled();
  expect(transfer).not.toHaveBeenCalled();
});

it('дожидается сохранения последнего ввода перед открытием окна перевода', async () => {
  setup();
  let finish!: (value: Resident) => void;
  vi.spyOn(api, 'updateResident').mockImplementation(
    () => new Promise((resolve) => (finish = resolve)),
  );
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  const notes = within(row).getByRole('textbox', { name: 'Доп. информация, строка 1' });
  await user.type(notes, 'Пометка');
  await user.click(within(row).getByRole('button', { name: 'Перевести' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await act(async () => finish({ ...resident, notes: 'Пометка' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('Иванов Иван')).toBeInTheDocument();
});
