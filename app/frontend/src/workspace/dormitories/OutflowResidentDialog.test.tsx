import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';

import { api, ApiError } from '../../api/client';
import type { OutflowRow, Resident, ResidentOutflowPreview } from '../../api/client';
import { defaultColumns, mockTableFetch } from '../../test/tableColumns';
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
const outflow: OutflowRow = {
  id: 9,
  departure_date: null,
  personnel_number: '123',
  full_name: 'Иванов Иван',
  shift_start: null,
  reason: null,
  notes: null,
  additional_info: null,
};

function plan(loss = true): ResidentOutflowPreview {
  return {
    matched_columns: ['ФИО', 'Т/н'],
    warnings: loss
      ? [{ column: 'Личный столбец', reason: 'В таблице «Отток» нет этого столбца' }]
      : [],
    empty_columns: ['Дата выезда', 'Причина'],
    departure_date: null,
    payments_to_delete: { advance: 1, settlement: 2 },
    preview_token: 'a'.repeat(64),
    fields: { reason_column: null, departure_column: null, reasons: [] },
  };
}

function setup(loss = true) {
  mockTableFetch((url) =>
    url.includes('/residents?')
      ? { status: 200, body: { residents: [{ ...resident }], hostels: [] } }
      : { status: 404 },
  );
  const preview = vi.spyOn(api, 'previewResidentOutflow').mockResolvedValue(plan(loss));
  const move = vi.spyOn(api, 'moveResidentToOutflow').mockResolvedValue(outflow);
  return { preview, move };
}

it('сохраняет соответствие для ФИО и перед переносом повторно проверяет поля', async () => {
  const { preview, move } = setup();
  preview
    .mockResolvedValueOnce({
      ...plan(),
      column_choices: [
        {
          source: { id: 45, name: 'Фамилия Имя Отчество' },
          targets: [{ id: 81, name: 'ФИО' }],
          target_id: null,
        },
      ],
    })
    .mockResolvedValue({ ...plan(false), preview_token: 'b'.repeat(64) });
  const save = vi.spyOn(api, 'saveTransferColumns').mockResolvedValue(undefined);
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  await user.click(
    within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Отток' }),
  );
  const dialog = within(screen.getByRole('dialog'));
  const select = await dialog.findByLabelText('Столбец назначения для «Фамилия Имя Отчество»');
  const submit = dialog.getByRole('button', { name: 'Перенести в отток' });
  expect(submit).toBeDisabled();
  await user.selectOptions(select, '81');
  await user.click(dialog.getByRole('button', { name: 'Сохранить соответствия' }));
  expect(save).toHaveBeenCalledWith('7', { source: 'residents', target: 'outflow' }, { 45: 81 });
  await waitFor(() => expect(submit).toBeEnabled());
  expect(preview).toHaveBeenCalledTimes(2);
  await user.click(submit);
  await waitFor(() => expect(move).toHaveBeenCalledWith('7', 3, 'b'.repeat(64), true, {}));
});

it.each([
  ['подставляет найденную дату', null, '2026-10-21'],
  ['сохраняет введённую дату', '2026-10-23', '2026-10-23'],
] as const)('после сохранения соответствия %s', async (_title, manualDate, expectedDate) => {
  const { preview, move } = setup();
  const departureColumn = {
    ...defaultColumns('outflow').find((column) => column.builtin_key === 'departure_date')!,
    id: 82,
    builtin_key: null,
    name: 'Дата выселения',
  };
  const initial = {
    ...plan(false),
    fields: { reason_column: null, departure_column: departureColumn, reasons: [] },
  };
  const newToken = 'b'.repeat(64);
  preview
    .mockResolvedValueOnce({
      ...initial,
      column_choices: [
        {
          source: { id: 46, name: 'Конец вахты' },
          targets: [{ id: departureColumn.id, name: departureColumn.name }],
          target_id: null,
        },
      ],
    })
    .mockResolvedValue({ ...initial, departure_date: '2026-10-21', preview_token: newToken });
  const save = vi.spyOn(api, 'saveTransferColumns').mockResolvedValue(undefined);
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  await user.click(
    within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Отток' }),
  );
  const dialog = within(screen.getByRole('dialog'));
  const departure = await dialog.findByLabelText('Дата оттока');
  expect(dialog.getByText('Будет записана в столбец «Дата выселения» в «Оттоке».')).toBeVisible();
  if (manualDate) fireEvent.change(departure, { target: { value: manualDate } });
  await user.selectOptions(
    dialog.getByLabelText('Столбец назначения для «Конец вахты»'),
    String(departureColumn.id),
  );
  await user.click(dialog.getByRole('button', { name: 'Сохранить соответствия' }));

  expect(save).toHaveBeenCalledExactlyOnceWith(
    '7',
    { source: 'residents', target: 'outflow' },
    { 46: departureColumn.id },
  );
  expect(await dialog.findByLabelText('Дата оттока')).toHaveValue(expectedDate);
  await user.click(dialog.getByRole('button', { name: 'Перенести в отток' }));
  expect(move).toHaveBeenCalledExactlyOnceWith('7', 3, newToken, true, {
    departure_date: expectedDate,
  });
});

it.each(['text', 'select'] as const)(
  'требует причину из %s и отправляет выбранную дату выезда',
  async (kind) => {
    const { preview, move } = setup();
    const columns = defaultColumns('outflow');
    const reasonColumn = { ...columns.find((column) => column.builtin_key === 'reason')!, kind };
    preview.mockResolvedValue({
      ...plan(),
      fields: {
        reason_column: reasonColumn,
        departure_column: columns.find((column) => column.builtin_key === 'departure_date')!,
        reasons: kind === 'select' ? [{ value: 'end', label: 'Вахта закончилась' }] : [],
      },
    });
    const user = userEvent.setup();
    render(<ResidentsTable dormitoryId="7" />);
    await user.click(
      within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Отток' }),
    );
    const dialog = screen.getByRole('dialog');
    const reason = await within(dialog).findByLabelText('Причина оттока');
    const submit = within(dialog).getByRole('button', { name: 'Перенести в отток' });
    expect(submit).toBeDisabled();
    if (kind === 'select') await user.selectOptions(reason, 'end');
    else await user.type(reason, 'Уволился');
    fireEvent.change(within(dialog).getByLabelText('Дата оттока'), {
      target: { value: '2026-10-21' },
    });
    await user.click(submit);
    await waitFor(() =>
      expect(move).toHaveBeenCalledWith('7', 3, 'a'.repeat(64), true, {
        reason: kind === 'select' ? 'end' : 'Уволился',
        departure_date: '2026-10-21',
      }),
    );
  },
);

it('выбирает сохранённую текстовую причину и позволяет ввести новую, сохраняя ввод при ошибке', async () => {
  const { preview, move } = setup();
  preview.mockResolvedValue({
    ...plan(),
    fields: {
      reason_column: defaultColumns('outflow').find((column) => column.builtin_key === 'reason')!,
      departure_column: null,
      reasons: [{ value: 'Уволился', label: 'Уволился' }],
    },
  });
  move.mockRejectedValueOnce(new ApiError(503, 'Ошибка переноса'));
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  await user.click(
    within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Отток' }),
  );
  const dialog = screen.getByRole('dialog');
  const select = await within(dialog).findByLabelText('Причина оттока');
  await user.selectOptions(select, 'Уволился');
  expect(within(dialog).getByRole('button', { name: 'Перенести в отток' })).toBeEnabled();
  await user.selectOptions(select, '__new_reason__');
  await user.type(within(dialog).getByRole('textbox'), 'Вахта закончилась');
  await user.click(within(dialog).getByRole('button', { name: 'Перенести в отток' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Ошибка переноса');
  expect(within(dialog).getByRole('textbox')).toHaveValue('Вахта закончилась');
  expect(within(dialog).queryByLabelText('Дата оттока')).not.toBeInTheDocument();
  await user.click(within(dialog).getByRole('button', { name: 'Перенести в отток' }));
  expect(move).toHaveBeenLastCalledWith('7', 3, 'a'.repeat(64), true, {
    reason: 'Вахта закончилась',
  });
});

it('скрывает отсутствующие поля, объясняет как их включить и позволяет перенести без них', async () => {
  const { preview, move } = setup();
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  const trigger = within(row).getByRole('button', { name: 'Отток' });
  await user.click(trigger);
  let dialog = screen.getByRole('dialog', { name: 'Перенести в отток' });
  await waitFor(() => expect(preview).toHaveBeenCalledTimes(1));
  expect(dialog).toHaveTextContent('Перенести «Иванов Иван» в «Отток»?');
  expect(dialog).toHaveTextContent('из «Проживающих» и списков аванса и расчёта');
  expect(dialog).not.toHaveTextContent('Личный столбец');
  expect(within(dialog).queryByLabelText('Дата оттока')).not.toBeInTheDocument();
  expect(within(dialog).queryByLabelText('Причина оттока')).not.toBeInTheDocument();
  expect(dialog).toHaveTextContent('добавьте или восстановите');
  expect(dialog).not.toHaveTextContent('Удалим записей');
  expect(within(dialog).queryByRole('checkbox')).not.toBeInTheDocument();
  expect(within(dialog).queryByRole('list')).not.toBeInTheDocument();
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: 'Перенести в отток' })).toBeEnabled(),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
  expect(move).not.toHaveBeenCalled();
  expect(row).toBeInTheDocument();
  expect(trigger).toHaveFocus();
  await user.click(trigger);
  dialog = screen.getByRole('dialog');
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: 'Перенести в отток' })).toBeEnabled(),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Перенести в отток' }));
  await waitFor(() => expect(screen.queryByTestId('resident-3')).not.toBeInTheDocument());
  expect(move).toHaveBeenCalledWith('7', 3, 'a'.repeat(64), true, {});
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent(
    'Проживающий перенесён в «Отток». Его записи на аванс и расчёт удалены.',
  );
});

it('блокирует повторные нажатия и закрытие до ответа сервера', async () => {
  const { preview, move } = setup(false);
  preview.mockResolvedValue({ ...plan(false), departure_date: '2026-10-15' });
  let finish!: (value: OutflowRow) => void;
  move.mockImplementation(() => new Promise((resolve) => (finish = resolve)));
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  await user.click(within(row).getByRole('button', { name: 'Отток' }));
  const dialog = screen.getByRole('dialog');
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: 'Перенести в отток' })).toBeEnabled(),
  );
  expect(within(dialog).queryByRole('checkbox')).not.toBeInTheDocument();
  const submit = within(dialog).getByRole('button', { name: 'Перенести в отток' });
  await user.click(submit);
  expect(row).toBeInTheDocument();
  expect(submit).toBeDisabled();
  expect(within(dialog).getByRole('button', { name: 'Отмена' })).toBeDisabled();
  await user.click(submit);
  expect(move).toHaveBeenCalledTimes(1);
  expect(move).toHaveBeenCalledWith('7', 3, 'a'.repeat(64), true, {});
  await act(async () => finish(outflow));
  await waitFor(() => expect(screen.queryByTestId('resident-3')).not.toBeInTheDocument());
});

it('при ошибке сохраняет проживающего и позволяет повторить перенос', async () => {
  const { move } = setup(false);
  move.mockRejectedValueOnce(new ApiError(503, 'Не удалось сохранить отток'));
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  await user.click(within(row).getByRole('button', { name: 'Отток' }));
  const dialog = screen.getByRole('dialog');
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: 'Перенести в отток' })).toBeEnabled(),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Перенести в отток' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Не удалось сохранить отток');
  expect(row).toBeInTheDocument();
  await user.click(within(dialog).getByRole('button', { name: 'Перенести в отток' }));
  await waitFor(() => expect(screen.queryByTestId('resident-3')).not.toBeInTheDocument());
});

it('при изменении данных обновляет проверку и ждёт повторного подтверждения кнопкой', async () => {
  const { preview, move } = setup();
  preview.mockResolvedValueOnce(plan()).mockResolvedValue({
    ...plan(),
    payments_to_delete: { advance: 3, settlement: 2 },
    preview_token: 'b'.repeat(64),
  });
  move.mockRejectedValueOnce(new ApiError(409, 'Выплаты изменились. Повторно проверьте отток'));
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  await user.click(
    within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Отток' }),
  );
  const dialog = screen.getByRole('dialog');
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: 'Перенести в отток' })).toBeEnabled(),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Перенести в отток' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    'Данные изменились. Подтвердите перенос ещё раз.',
  );
  await waitFor(() => expect(preview).toHaveBeenCalledTimes(2));
  await waitFor(() =>
    expect(within(dialog).getByRole('button', { name: 'Перенести в отток' })).toBeEnabled(),
  );
  expect(move).toHaveBeenCalledTimes(1);
  expect(screen.getByTestId('resident-3')).toBeInTheDocument();
  await user.click(within(dialog).getByRole('button', { name: 'Перенести в отток' }));
  expect(move.mock.calls[1][2]).toBe('b'.repeat(64));
});

it('дожидается сохранения изменённой ячейки перед сравнением', async () => {
  const { preview } = setup();
  let finish!: (value: Resident) => void;
  vi.spyOn(api, 'updateResident').mockImplementation(
    () => new Promise((resolve) => (finish = resolve)),
  );
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  const notes = within(row).getByRole('textbox', { name: 'Доп. информация, строка 1' });
  await user.type(notes, 'Пометка');
  await user.click(within(row).getByRole('button', { name: 'Отток' }));
  expect(preview).not.toHaveBeenCalled();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await act(async () => finish({ ...resident, notes: 'Пометка' }));
  expect(await screen.findByRole('dialog')).toHaveTextContent('Иванов Иван');
  expect(preview).toHaveBeenCalledTimes(1);
});

it.each(['отсутствует', 'удалён', 'пустой'])(
  'задаёт общий вопрос, когда столбец ФИО %s',
  async (state) => {
    setup();
    const columns = defaultColumns('residents');
    const nameColumn = columns.find((column) => column.builtin_key === 'full_name')!;
    if (state === 'удалён') nameColumn.archived = true;
    vi.spyOn(api, 'tableColumns').mockResolvedValue(
      state === 'отсутствует' ? columns.filter((column) => column !== nameColumn) : columns,
    );
    vi.spyOn(api, 'residents').mockResolvedValue({
      residents: [{ ...resident, full_name: state === 'пустой' ? '   ' : resident.full_name }],
      hostels: [],
    });
    const user = userEvent.setup();
    render(<ResidentsTable dormitoryId="7" />);
    await user.click(
      within(await screen.findByTestId('resident-3')).getByRole('button', { name: 'Отток' }),
    );
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent('Вы уверены, что хотите отправить этого человека в «Отток»?');
    expect(dialog).not.toHaveTextContent('строку №');
    expect(dialog).not.toHaveTextContent('Иванов Иван');
  },
);

it('показывает ФИО из пользовательского столбца после сохранения последнего изменения', async () => {
  const { preview } = setup();
  const columns = defaultColumns('residents');
  columns.find((column) => column.builtin_key === 'full_name')!.archived = true;
  columns.push({
    id: 50,
    table_key: 'residents',
    builtin_key: null,
    name: 'ФИО',
    kind: 'text',
    position: 50,
    options: [],
    archived: false,
  });
  vi.spyOn(api, 'tableColumns').mockResolvedValue(columns);
  vi.spyOn(api, 'residents').mockResolvedValue({
    residents: [{ ...resident, custom_values: { '50': 'Петров Пётр' } }],
    hostels: [],
  });
  let finish!: (value: { value: string }) => void;
  vi.spyOn(api, 'saveCustomCell').mockImplementation(
    () => new Promise((resolve) => (finish = resolve)),
  );
  const user = userEvent.setup();
  render(<ResidentsTable dormitoryId="7" />);
  const row = await screen.findByTestId('resident-3');
  const input = within(row).getByRole('textbox', { name: 'ФИО, строка 3' });
  await user.clear(input);
  await user.type(input, 'Сидоров Сергей');
  await user.click(within(row).getByRole('button', { name: 'Отток' }));
  expect(preview).not.toHaveBeenCalled();
  await act(async () => finish({ value: 'Сидоров Сергей' }));
  const dialog = await screen.findByRole('dialog');
  expect(dialog).toHaveTextContent('Перенести «Сидоров Сергей» в «Отток»?');
  expect(dialog).not.toHaveTextContent('Иванов Иван');
  expect(dialog).not.toHaveTextContent('Петров Пётр');
});
