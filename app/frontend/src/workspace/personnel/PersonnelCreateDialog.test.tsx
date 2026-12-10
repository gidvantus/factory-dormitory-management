import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type { Employee, EmployeeBrief } from '../../api/personnel';
import { PersonnelCreateDialog } from './PersonnelCreateDialog';
import { renderWithExchangePermissions as render } from '../../test/renderWithExchangePermissions';

const employee = (overrides: Partial<Employee> = {}): Employee => ({
  id: 'new-card',
  member_ids: ['new-card'],
  full_name: 'Иванов Иван',
  personnel_number: '007',
  phone: null,
  identity_status: 'confirmed',
  current: [],
  sources: [],
  history_dormitory_ids: [],
  variants: {},
  ...overrides,
});

const brief: EmployeeBrief = {
  id: 'existing-card',
  full_name: 'Петров Пётр',
  personnel_number: '00417',
  phone: '+7 900 000-00-00',
  dormitories: ['Северное'],
};

afterEach(() => vi.restoreAllMocks());

describe('PersonnelCreateDialog', () => {
  it('создаёт карточку по номеру и сообщает странице об успехе', async () => {
    const user = userEvent.setup();
    const created = vi
      .spyOn(personnelApi, 'createEmployee')
      .mockResolvedValue({ employee_id: 'new-card', employee: employee() });
    const onCreated = vi.fn();
    render(<PersonnelCreateDialog onClose={vi.fn()} onCreated={onCreated} onOpen={vi.fn()} />);

    await user.type(screen.getByTestId('personnel-create-number'), '007');
    await user.click(screen.getByTestId('personnel-create-submit'));

    await waitFor(() => expect(created).toHaveBeenCalled());
    expect(created).toHaveBeenCalledWith({
      full_name: null,
      personnel_number: '007',
      phone: null,
    });
    expect(await screen.findByTestId('personnel-create-success')).toHaveTextContent(
      'Карточка создана',
    );
    expect(onCreated).toHaveBeenCalledTimes(1);
  });

  it('держит кнопку недоступной и показывает ошибку без табельного номера', async () => {
    const user = userEvent.setup();
    const create = vi.spyOn(personnelApi, 'createEmployee');
    render(<PersonnelCreateDialog onClose={vi.fn()} onCreated={vi.fn()} onOpen={vi.fn()} />);

    const submit = screen.getByTestId('personnel-create-submit');
    expect(submit).toBeDisabled();
    await user.click(screen.getByTestId('personnel-create-number'));
    await user.tab();
    expect(await screen.findByTestId('personnel-create-number-error')).toHaveTextContent(
      'Укажите табельный номер',
    );
    expect(create).not.toHaveBeenCalled();
  });

  it('на 409 показывает занятый номер, блокирует сохранение и открывает карточку', async () => {
    const user = userEvent.setup();
    const create = vi.spyOn(personnelApi, 'createEmployee').mockRejectedValue(
      new ApiError(409, 'Сотрудник с таким табельным номером уже есть', false, {
        message: 'Сотрудник с таким табельным номером уже есть',
        employee: brief,
      }),
    );
    const onCreated = vi.fn();
    const onOpen = vi.fn();
    render(<PersonnelCreateDialog onClose={vi.fn()} onCreated={onCreated} onOpen={onOpen} />);

    await user.type(screen.getByTestId('personnel-create-number'), '00417');
    await user.click(screen.getByTestId('personnel-create-submit'));

    const conflict = await screen.findByTestId('personnel-create-conflict');
    expect(conflict).toHaveTextContent('Табельный номер 00417 уже занят');
    expect(conflict).toHaveTextContent('Петров Пётр');
    expect(conflict).toHaveTextContent('Северное');
    expect(screen.getByTestId('personnel-create-submit')).toBeDisabled();
    expect(create).toHaveBeenCalledTimes(1);
    expect(onCreated).not.toHaveBeenCalled();

    // Правка номера снимает конфликт и снова разрешает сохранение.
    await user.clear(screen.getByTestId('personnel-create-number'));
    await user.type(screen.getByTestId('personnel-create-number'), '00418');
    expect(screen.queryByTestId('personnel-create-conflict')).not.toBeInTheDocument();
    expect(screen.getByTestId('personnel-create-submit')).toBeEnabled();

    await user.clear(screen.getByTestId('personnel-create-number'));
    await user.type(screen.getByTestId('personnel-create-number'), '00417');
    await user.click(screen.getByTestId('personnel-create-submit'));
    await screen.findByTestId('personnel-create-conflict');
    await user.click(screen.getByTestId('personnel-create-open-card'));
    expect(onOpen).toHaveBeenCalledWith('existing-card');
  });
});
