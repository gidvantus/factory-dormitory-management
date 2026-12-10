import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type { Binding } from '../../api/personnel';
import { IdentityDialog } from './IdentityDialog';

afterEach(() => vi.restoreAllMocks());
const columns: Binding['columns'] = [
  { id: 12, name: 'Фамилия', kind: 'text', builtin_key: null },
  { id: 13, name: 'Контакт', kind: 'number', builtin_key: null, can_convert_to_text: true },
  { id: 14, name: 'Другой столбец', kind: 'text', builtin_key: null },
  { id: 15, name: 'Связанный', kind: 'text', builtin_key: null, has_fill: true },
];
const candidate = {
  id: 'employee',
  full_name: 'Петров Пётр',
  personnel_number: null,
  phone: '+79001234567',
  identity_status: 'confirmed' as const,
  dormitories: ['Северное'],
  score: 50,
  evidence: ['Совпадает ФИО'],
  differences: [],
};
function mockCheck(): void {
  vi.spyOn(personnelApi, 'check').mockResolvedValue({
    candidates: [candidate],
    check_token: 'a'.repeat(64),
  });
}

it('выбирает назначения в модальном окне, сохраняет один раз и использует их при добавлении', async () => {
  mockCheck();
  let fields: Record<string, number> = {};
  let items = structuredClone(columns);
  vi.spyOn(personnelApi, 'binding').mockImplementation(async () => ({ fields, columns: items }));
  const save = vi
    .spyOn(personnelApi, 'saveBinding')
    .mockImplementation(async (_dorm, _table, next) => {
      fields = next;
      items = items.map((column) => (column.id === 13 ? { ...column, kind: 'text' } : column));
      return { ok: true };
    });
  const create = vi
    .spyOn(personnelApi, 'createRecord')
    .mockResolvedValue({ row_id: 1, employee_id: 'employee' });
  const onSaved = vi.fn();
  const user = userEvent.setup();
  render(
    <IdentityDialog dormitoryId="37" tableKey="residents" onClose={vi.fn()} onSaved={onSaved} />,
  );
  await user.type(await screen.findByLabelText('ФИО'), 'Петров Пётр');
  await user.type(screen.getByLabelText('Телефон', { exact: true }), '+79001234567');
  const submit = await screen.findByRole('button', { name: 'Использовать карточку' });
  expect(submit).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Создать новую карточку' })).not.toBeInTheDocument();
  expect(screen.queryByRole('option', { name: 'Связанный' })).not.toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Столбец для ФИО'), '12');
  await user.selectOptions(screen.getByLabelText('Столбец для телефона'), '13');
  expect(screen.getByText(/числовой столбец телефона будет переведён/)).toBeInTheDocument();
  expect(submit).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Сохранить назначение столбцов' }));
  expect(save).toHaveBeenCalledWith('37', 'residents', { full_name: 12, phone: 13 }, true);
  await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
  await user.click(await screen.findByRole('radio', { name: /Петров Пётр/ }));
  expect(submit).toBeEnabled();
  await user.click(submit);
  expect(create).toHaveBeenCalledWith(
    37,
    'residents',
    expect.objectContaining({
      full_name: 'Петров Пётр',
      phone: '+79001234567',
      mode: 'existing',
      employee_id: 'employee',
    }),
    {},
    { full_name: 12, phone: 13 },
  );
  expect(onSaved).toHaveBeenCalledWith('employee');
});

it('не создаёт скрытую запись при недоступном столбце и повторяет загрузку после ошибки', async () => {
  mockCheck();
  vi.spyOn(personnelApi, 'binding')
    .mockRejectedValueOnce(new ApiError(503, 'Не удалось загрузить столбцы'))
    .mockResolvedValue({ fields: { full_name: 99 }, columns });
  const create = vi.spyOn(personnelApi, 'createRecord');
  const user = userEvent.setup();
  render(
    <IdentityDialog
      dormitoryId="37"
      tableKey="residents"
      initial={{ full_name: 'Петров Пётр' }}
      onClose={vi.fn()}
      onSaved={vi.fn()}
    />,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить столбцы');
  expect(screen.getByRole('button', { name: 'Использовать карточку' })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Повторить загрузку' }));
  expect(
    await screen.findByRole('option', { name: 'Столбец убран или недоступен' }),
  ).toBeInTheDocument();
  expect(screen.getByLabelText('ФИО')).toHaveValue('Петров Пётр');
  expect(screen.getByRole('button', { name: 'Использовать карточку' })).toBeDisabled();
  expect(create).not.toHaveBeenCalled();
});
