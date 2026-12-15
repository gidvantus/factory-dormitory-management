import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import { EmployeePicker } from './EmployeePicker';
import personnelStyles from './Personnel.module.css';

afterEach(() => vi.restoreAllMocks());

it('вешает на панель класс modal из Personnel.module.css', () => {
  render(
    <EmployeePicker dormitoryId="7" tableKey="residents" onClose={vi.fn()} onSaved={vi.fn()} />,
  );
  expect(screen.getByTestId('employee-picker')).toHaveClass(personnelStyles.modal);
});

const lookup = (id: string, name: string) => ({
  id,
  full_name: name,
  personnel_number: `T-${id}`,
  phone: null,
});

it('показывает несколько совпадений и добавляет выбранную карточку', async () => {
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [lookup('one', 'Иванов Иван'), lookup('two', 'Иванов Илья')],
  });
  const create = vi
    .spyOn(personnelApi, 'createRow')
    .mockResolvedValue({ row_id: 5, employee_id: 'two' });
  const saved = vi.fn();
  render(<EmployeePicker dormitoryId="7" tableKey="residents" onClose={vi.fn()} onSaved={saved} />);
  const user = userEvent.setup();
  await user.type(screen.getByTestId('employee-picker-search'), 'Иванов');
  expect(await screen.findByText('Иванов Иван')).toBeInTheDocument();
  expect(screen.getByTestId('employee-picker-option-two')).toBeInTheDocument();
  expect(screen.getByTestId('employee-picker-submit')).toBeDisabled();
  await user.click(screen.getByTestId('employee-picker-option-two'));
  await user.click(screen.getByTestId('employee-picker-submit'));
  await waitFor(() => expect(create).toHaveBeenCalledWith(7, 'residents', 'two'));
  expect(saved).toHaveBeenCalledOnce();
});

it('в режиме выбора отдаёт карточку без создания строки общежития', async () => {
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [lookup('one', 'Иванов Иван')],
  });
  const create = vi.spyOn(personnelApi, 'createRow');
  const select = vi.fn();
  const saved = vi.fn();
  render(
    <EmployeePicker
      title="Выбрать сотрудника"
      onClose={vi.fn()}
      onSaved={saved}
      onSelect={select}
    />,
  );
  const user = userEvent.setup();
  expect(screen.getByTestId('employee-picker-submit')).toHaveTextContent('Выбрать');
  await user.type(screen.getByTestId('employee-picker-search'), 'Иванов');
  expect(await screen.findByTestId('employee-picker-option-one')).toBeInTheDocument();
  expect(screen.getByTestId('employee-picker-submit')).toBeEnabled();
  await user.click(screen.getByTestId('employee-picker-submit'));
  await waitFor(() => expect(select).toHaveBeenCalledWith(expect.objectContaining({ id: 'one' })));
  expect(saved).toHaveBeenCalledOnce();
  expect(create).not.toHaveBeenCalled();
});

it('не ищет по пустому вводу и не показывает ошибку', async () => {
  const search = vi.spyOn(personnelApi, 'searchEmployees');
  render(<EmployeePicker dormitoryId="7" tableKey="inflow" onClose={vi.fn()} onSaved={vi.fn()} />);
  expect(screen.queryByTestId('employee-picker-empty')).not.toBeInTheDocument();
  expect(screen.getByTestId('employee-picker-submit')).toBeDisabled();
  expect(search).not.toHaveBeenCalled();
});

it('показывает ошибку сети', async () => {
  vi.spyOn(personnelApi, 'searchEmployees').mockRejectedValue(
    new ApiError(503, 'Сервер недоступен'),
  );
  render(<EmployeePicker dormitoryId="7" tableKey="outflow" onClose={vi.fn()} onSaved={vi.fn()} />);
  const user = userEvent.setup();
  await user.type(screen.getByTestId('employee-picker-search'), 'Иванов');
  expect(await screen.findByRole('alert')).toHaveTextContent('Сервер недоступен');
});

it('объясняет обрыв соединения при поиске', async () => {
  vi.spyOn(personnelApi, 'searchEmployees').mockRejectedValue(new TypeError('Failed to fetch'));
  render(
    <EmployeePicker dormitoryId="7" tableKey="residents" onClose={vi.fn()} onSaved={vi.fn()} />,
  );
  const user = userEvent.setup();
  await user.type(screen.getByTestId('employee-picker-search'), 'Иванов');
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось найти сотрудника.');
});
