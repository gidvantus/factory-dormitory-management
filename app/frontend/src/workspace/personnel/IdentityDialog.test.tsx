import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { personnelApi } from '../../api/personnel';
import { IdentityDialog } from './IdentityDialog';

afterEach(() => vi.restoreAllMocks());

const candidates = [
  {
    id: 'existing-person',
    full_name: 'Иванов Иван',
    personnel_number: null,
    phone: '+79001234567',
    identity_status: 'confirmed' as const,
    dormitories: ['Северное'],
    score: 50,
    evidence: ['Совпадает ФИО'],
    differences: [],
  },
];

it('связывает только выбранную существующую карточку', async () => {
  vi.spyOn(personnelApi, 'check').mockResolvedValue({
    check_token: 'a'.repeat(64),
    candidates,
  });
  const create = vi
    .spyOn(personnelApi, 'createRecord')
    .mockResolvedValue({ row_id: 1, employee_id: 'person' });
  const saved = vi.fn();
  render(
    <IdentityDialog
      dormitoryId="7"
      tableKey="inflow"
      initial={{ full_name: 'Иванов Иван' }}
      onClose={vi.fn()}
      onSaved={saved}
    />,
  );
  const user = userEvent.setup();
  const match = await screen.findByRole('radio', { name: /Иванов Иван/ });
  const submit = screen.getByRole('button', { name: 'Использовать карточку' });
  expect(submit).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Создать новую карточку' })).not.toBeInTheDocument();
  await user.click(match);
  expect(submit).toBeEnabled();
  await user.click(submit);
  await waitFor(() => expect(saved).toHaveBeenCalledWith('person'));
  expect(create).toHaveBeenCalledWith(
    7,
    'inflow',
    expect.objectContaining({ mode: 'existing', employee_id: 'existing-person' }),
    {},
  );
});

it('без выбранной карточки не сохраняет и не создаёт сотрудника', async () => {
  vi.spyOn(personnelApi, 'check').mockResolvedValue({
    check_token: 'a'.repeat(64),
    candidates: [],
  });
  const create = vi.spyOn(personnelApi, 'createRecord');
  render(
    <IdentityDialog
      dormitoryId="7"
      tableKey="inflow"
      initial={{ full_name: 'Новый Человек' }}
      onClose={vi.fn()}
      onSaved={vi.fn()}
    />,
  );
  expect(await screen.findByText(/Совпадений по известным данным не найдено/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Использовать карточку' })).toBeDisabled();
  expect(create).not.toHaveBeenCalled();
});

it('системные поля редактируются, пока совпадение не выбрано', async () => {
  vi.spyOn(personnelApi, 'check').mockResolvedValue({
    check_token: 'a'.repeat(64),
    candidates: [],
  });
  render(
    <IdentityDialog
      dormitoryId="7"
      tableKey="outflow"
      initial={{ full_name: 'Новый Человек' }}
      onClose={vi.fn()}
      onSaved={vi.fn()}
    />,
  );
  const name = await screen.findByTestId('identity-field-full_name');
  expect(name).toBeEnabled();
  expect(name).not.toHaveAttribute('readonly');
  expect(screen.getByTestId('identity-field-phone')).toBeEnabled();
});

it('блокирует системные поля после выбора существующей карточки', async () => {
  vi.spyOn(personnelApi, 'check').mockResolvedValue({
    check_token: 'a'.repeat(64),
    candidates,
  });
  render(
    <IdentityDialog
      dormitoryId="7"
      tableKey="outflow"
      initial={{ full_name: 'Иванов', phone: '+7 900 000-00-00' }}
      onClose={vi.fn()}
      onSaved={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  const name = await screen.findByTestId('identity-field-full_name');
  expect(name).toBeEnabled();
  expect(name).toHaveValue('Иванов');
  await user.click(await screen.findByRole('radio', { name: /Иванов Иван/ }));
  expect(screen.getByTestId('identity-field-full_name')).toBeDisabled();
  expect(screen.getByTestId('identity-field-phone')).toBeDisabled();
  expect(screen.getByTestId('identity-field-personnel_number')).toBeDisabled();
  // После выбора поля показывают данные карточки, а не введённое значение.
  expect(screen.getByTestId('identity-field-full_name')).toHaveValue('Иванов Иван');
  expect(screen.getByTestId('identity-field-phone')).toHaveValue('+79001234567');
});
