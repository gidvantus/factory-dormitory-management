import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '../../api/client';
import type { InflowActionPreview, InflowRow } from '../../api/client';
import { defaultColumns, mockTableFetch } from '../../test/tableColumns';
import { todayDate } from '../dashboard/dates';
import { InflowActionDialog } from './InflowActionDialog';
import { InflowTable } from './InflowTable';
import { SettingsContext } from './settingsContext';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const row: InflowRow = {
  id: 5,
  full_name: 'Иванов Иван',
  employee_id: 'person',
  personnel_number: null,
  settlement_date: '2026-10-14',
  shift_count: 30,
  citizenship: 'РФ',
  notes: null,
};
const reason = {
  id: 101,
  table_key: 'outflow' as const,
  builtin_key: 'reason',
  name: 'Причина',
  kind: 'text' as const,
  position: 0,
  archived: false,
  options: [],
};
const date = {
  ...reason,
  id: 102,
  builtin_key: 'departure_date',
  name: 'Дата выезда',
  kind: 'date' as const,
};
const plan: InflowActionPreview = {
  destination: 'residents',
  preview_token: 'a'.repeat(64),
  matched_columns: ['ФИО', 'Кол-во смен'],
  warnings: [{ column: 'Гражданство', reason: 'Нет столбца назначения' }],
  empty_columns: ['Телефон'],
  fields: null,
  departure_date: null,
  settlement_date: row.settlement_date,
};

it('после заселения оставляет статус и действие отмены', async () => {
  mockTableFetch((url) =>
    url.includes('/inflow?')
      ? { status: 200, body: { rows: [row], total: 1, page: 1 } }
      : { status: 404 },
  );
  vi.spyOn(api, 'previewInflowAction').mockResolvedValue(plan);
  const process = vi.spyOn(api, 'processInflow').mockResolvedValue({
    destination: 'residents',
    row_id: 8,
    inflow: {
      ...row,
      processed_as: 'residents',
      processed_row_id: 8,
      processed_at: '2026-10-14T10:00:00Z',
    },
  });
  render(
    <SettingsContext.Provider value={{ open: vi.fn(), revision: 0, readOnly: false }}>
      <InflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />
    </SettingsContext.Provider>,
  );
  const user = userEvent.setup();
  const source = await screen.findByTestId('inflow-row-5');
  await user.click(within(source).getByRole('button', { name: 'Действия, строка 5' }));
  const menu = await screen.findByRole('group', { name: 'Действия, строка 5' });
  await user.click(within(menu).getByRole('button', { name: 'Заселить' }));
  const dialog = await screen.findByRole('dialog', { name: 'Заселить из притока' });
  expect(dialog).toHaveTextContent('Заселить сотрудника «Иванов Иван»?');
  expect(await within(dialog).findByText('14.10.2026')).toBeInTheDocument();
  expect(within(dialog).queryByLabelText('Дата заселения')).not.toBeInTheDocument();
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: 'Подтвердить' })).toBeEnabled(),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Подтвердить' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(process).toHaveBeenCalledWith('7', 5, 'settle', plan.preview_token, {});
  const settled = screen.getByTestId('inflow-row-5');
  expect(settled).toHaveTextContent('Заселён');
  expect(within(settled).getByRole('button', { name: 'Действия, строка 5' })).toBeInTheDocument();
  expect(within(settled).queryByRole('button', { name: 'Заселить' })).not.toBeInTheDocument();
  expect(within(settled).queryByRole('button', { name: 'В отток' })).not.toBeInTheDocument();
  expect(within(settled).queryByRole('button', { name: 'Удалить' })).not.toBeInTheDocument();
});

it('при заселении после перевода проверяет дату и предлагает действующие на этот месяц места', async () => {
  vi.spyOn(api, 'previewInflowAction').mockResolvedValue({
    ...plan,
    settlement_date: '2026-09-30',
    transfer_departure_date: '2026-09-28',
    transfer_hostel_id: 11,
    transfer_hostels: [
      {
        id: 11,
        name: 'Старая квартира',
        active_from_month: '2026-09-01',
        active_until_month: '2026-10-01',
      },
      { id: 12, name: 'Новый корпус', active_from_month: '2026-10-01', active_until_month: null },
      { id: 13, name: 'Квартира', active_from_month: '2026-10-01', active_until_month: null },
    ],
  });
  const process = vi.spyOn(api, 'processInflow').mockResolvedValue({
    destination: 'residents',
    row_id: 8,
    inflow: { ...row, processed_as: 'residents' },
  });
  render(
    <InflowActionDialog
      dormitoryId="7"
      row={row}
      action="settle"
      onClose={vi.fn()}
      onProcessed={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  const settlement = await screen.findByLabelText('Дата заселения');
  const submit = screen.getByRole('button', { name: 'Подтвердить' });
  expect(settlement).toHaveAttribute('min', '2026-09-28');
  expect(settlement).toHaveAttribute('max', todayDate());
  expect(settlement).toHaveValue('2026-09-30');
  expect(screen.getByLabelText('Место проживания')).toHaveValue('11');
  fireEvent.change(settlement, { target: { value: '2026-09-27' } });
  expect(submit).toBeDisabled();
  fireEvent.change(settlement, { target: { value: '2026-10-02' } });
  const hostel = screen.getByLabelText('Место проживания');
  expect(hostel).toHaveValue('');
  expect(within(hostel).queryByRole('option', { name: 'Старая квартира' })).not.toBeInTheDocument();
  await user.selectOptions(hostel, '12');
  await user.click(submit);
  expect(process).toHaveBeenCalledWith('7', 5, 'settle', plan.preview_token, {
    settlement_date: '2026-10-02',
    hostel_id: 12,
  });
});

it('при запланированном выезде в будущем объясняет, когда можно заселить после перевода', async () => {
  vi.spyOn(api, 'previewInflowAction').mockResolvedValue({
    ...plan,
    settlement_date: null,
    transfer_departure_date: '2099-01-03',
    can_correct_transfer_departure: false,
  });
  const process = vi.spyOn(api, 'processInflow');
  render(
    <InflowActionDialog
      dormitoryId="7"
      row={row}
      action="settle"
      onClose={vi.fn()}
      onProcessed={vi.fn()}
    />,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Заселение станет доступно с даты выезда из прежнего общежития — 03.01.2099.',
  );
  expect(screen.getByLabelText('Дата заселения')).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Исправить дату выезда' })).not.toBeInTheDocument();
  expect(screen.getByText(/с доступом к обоим/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Подтвердить' })).toBeDisabled();
  expect(process).not.toHaveBeenCalled();
});

it('позволяет исправить будущую дату перевода без автоматического заселения', async () => {
  const initial = {
    ...plan,
    settlement_date: null,
    transfer_departure_date: '2099-12-31',
    can_correct_transfer_departure: true,
  };
  vi.spyOn(api, 'previewInflowAction')
    .mockResolvedValueOnce(initial)
    .mockResolvedValue({
      ...initial,
      transfer_departure_date: todayDate(),
      preview_token: 'b'.repeat(64),
    });
  const correct = vi.spyOn(api, 'correctTransferDeparture').mockResolvedValue(undefined);
  const process = vi.spyOn(api, 'processInflow').mockResolvedValue({
    inflow: row,
    destination: 'residents',
    row_id: 8,
  });
  const user = userEvent.setup();
  render(
    <InflowActionDialog
      dormitoryId="7"
      row={row}
      action="settle"
      onClose={vi.fn()}
      onProcessed={vi.fn()}
    />,
  );
  await user.click(await screen.findByRole('button', { name: 'Исправить дату выезда' }));
  const dateInput = screen.getByLabelText('Фактическая дата выезда');
  const save = screen.getByRole('button', { name: 'Сохранить дату' });
  expect(dateInput).toHaveAttribute('max', todayDate());
  expect(save).toBeDisabled();
  fireEvent.change(dateInput, { target: { value: '2099-01-03' } });
  expect(save).toBeDisabled();
  fireEvent.change(dateInput, { target: { value: todayDate() } });
  await user.click(save);
  expect(correct).toHaveBeenCalledWith('7', row.id, initial.preview_token, todayDate());
  expect(await screen.findByLabelText('Дата заселения')).toBeEnabled();
  expect(process).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: 'Подтвердить' }));
  expect(process).toHaveBeenCalledWith('7', row.id, 'settle', 'b'.repeat(64), {
    settlement_date: todayDate(),
  });
});

it('запрашивает причину и дату, сохраняет черновик после ошибки и обновляет изменённый снимок', async () => {
  const outflow = {
    ...plan,
    destination: 'outflow' as const,
    departure_date: '2026-10-18',
    fields: {
      reason_column: reason,
      departure_column: date,
      reasons: [{ value: 'Уволился', label: 'Уволился' }],
    },
  };
  vi.spyOn(api, 'previewInflowAction')
    .mockResolvedValueOnce(outflow)
    .mockResolvedValue({ ...outflow, preview_token: 'b'.repeat(64), departure_date: '2026-10-22' });
  const process = vi
    .spyOn(api, 'processInflow')
    .mockRejectedValueOnce(new ApiError(409, 'Столбцы изменились'))
    .mockResolvedValue({
      destination: 'outflow',
      row_id: 8,
      inflow: { ...row, processed_as: 'outflow' },
    });
  const saved = vi.fn();
  render(
    <InflowActionDialog
      dormitoryId="7"
      row={row}
      action="outflow"
      onClose={vi.fn()}
      onProcessed={saved}
    />,
  );
  const user = userEvent.setup();
  const reasonInput = await screen.findByLabelText('Причина оттока');
  const button = screen.getByRole('button', { name: 'Подтвердить' });
  expect(button).toBeDisabled();
  expect(screen.getByLabelText('Дата оттока')).toHaveValue('2026-10-18');
  await user.selectOptions(reasonInput, 'Уволился');
  await user.clear(screen.getByLabelText('Дата оттока'));
  await user.type(screen.getByLabelText('Дата оттока'), '2026-10-20');
  await user.click(button);
  await waitFor(() => expect(api.previewInflowAction).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(button).toBeEnabled());
  expect(screen.getByLabelText('Причина оттока')).toHaveValue('Уволился');
  expect(screen.getByLabelText('Дата оттока')).toHaveValue('2026-10-20');
  await user.click(button);
  await waitFor(() => expect(saved).toHaveBeenCalled());
  expect(process).toHaveBeenLastCalledWith('7', 5, 'outflow', 'b'.repeat(64), {
    reason: 'Уволился',
    departure_date: '2026-10-20',
  });
});

it.each([
  ['residents', 'Заселён', false, false],
  ['residents', 'Заселён', true, false],
  ['outflow', 'В оттоке', false, false],
  ['residents', 'В оттоке', false, true],
] as const)(
  'при результате %s показывает «%s», учитывая архив действия (%s) и перевод в отток (%s)',
  async (processed_as, label, archived, moved_to_outflow) => {
    mockTableFetch((url) =>
      url.includes('/inflow?')
        ? {
            status: 200,
            body: { rows: [{ ...row, processed_as, moved_to_outflow }], total: 1, page: 1 },
          }
        : { status: 404 },
    );
    if (archived) {
      vi.spyOn(api, 'tableColumns').mockResolvedValue(
        defaultColumns('inflow').map((column) =>
          column.builtin_key === 'action_cancel_settlement'
            ? { ...column, archived: true }
            : column,
        ),
      );
    }
    render(
      <SettingsContext.Provider value={{ open: vi.fn(), revision: 0, readOnly: false }}>
        <InflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />
      </SettingsContext.Provider>,
    );
    const source = await screen.findByTestId('inflow-row-5');
    expect(source).toHaveTextContent(label);
    expect(
      within(source).queryByRole('button', { name: /Заселить|В отток|Удалить/ }),
    ).not.toBeInTheDocument();
    const actions = within(source).getByRole('button', { name: 'Действия, строка 5' });
    await userEvent.click(actions);
    const menu = within(await screen.findByRole('group', { name: 'Действия, строка 5' }));
    expect(menu.getByRole('button', { name: 'Удалить строку' })).toBeVisible();
    const cancel = menu.queryByRole('button', { name: 'Отменить заселение' });
    if (processed_as === 'residents' && !archived) {
      expect(cancel).toBeInTheDocument();
    } else {
      expect(cancel).not.toBeInTheDocument();
    }
  },
);

it('при отсутствии столбцов скрывает поля оттока и объясняет, что добавить', async () => {
  vi.spyOn(api, 'previewInflowAction').mockResolvedValue({
    ...plan,
    destination: 'outflow',
    fields: { reason_column: null, departure_column: null, reasons: [] },
  });
  render(
    <InflowActionDialog
      dormitoryId="7"
      row={row}
      action="outflow"
      onClose={vi.fn()}
      onProcessed={vi.fn()}
    />,
  );
  expect(await screen.findByText(/Причина недоступна/)).toBeInTheDocument();
  expect(screen.getByText(/Дата оттока недоступна/)).toBeInTheDocument();
  expect(screen.queryByLabelText('Причина оттока')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Дата оттока')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Подтвердить' })).toBeEnabled();
});
