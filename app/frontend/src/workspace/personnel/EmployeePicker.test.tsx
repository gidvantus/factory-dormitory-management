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

type Occupied = { dormitories: { id: number; name: string }[]; message: string };

const lookup = (id: string, name: string, occupied: Occupied | null = null) => ({
  id,
  full_name: name,
  personnel_number: `T-${id}`,
  phone: null,
  occupied,
});

const busy = (id: number, name: string): Occupied => ({
  dormitories: [{ id, name }],
  message: `Сотрудник занят: проживает в общежитии «${name}»`,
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
  expect(screen.getByTestId('employee-picker-error')).toBeInTheDocument();
});

it('передаёт целевое общежитие для таблиц размещения и плана заезда', async () => {
  const search = vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({ items: [] });
  const { rerender } = render(
    <EmployeePicker dormitoryId="16" tableKey="inflow" onClose={vi.fn()} onSaved={vi.fn()} />,
  );
  const user = userEvent.setup();
  await user.type(screen.getByTestId('employee-picker-search'), 'Гибадатова');
  await waitFor(() =>
    expect(search).toHaveBeenLastCalledWith('Гибадатова', '16', expect.any(Object)),
  );

  rerender(
    <EmployeePicker dormitoryId="16" tableKey="archive" onClose={vi.fn()} onSaved={vi.fn()} />,
  );
  await user.clear(screen.getByTestId('employee-picker-search'));
  await user.type(screen.getByTestId('employee-picker-search'), 'Гибадатова');
  await waitFor(() =>
    expect(search).toHaveBeenLastCalledWith('Гибадатова', undefined, expect.any(Object)),
  );

  rerender(
    <EmployeePicker dormitoryId="16" onClose={vi.fn()} onSaved={vi.fn()} onSelect={vi.fn()} />,
  );
  await user.clear(screen.getByTestId('employee-picker-search'));
  await user.type(screen.getByTestId('employee-picker-search'), 'Гибадатова');
  await waitFor(() =>
    expect(search).toHaveBeenLastCalledWith('Гибадатова', '16', expect.any(Object)),
  );
});

it('не даёт выбрать и отправить занятого сотрудника', async () => {
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [lookup('busy', 'Гибадатова Линария Ласыновна', busy(31, 'Торбеево'))],
  });
  const create = vi.spyOn(personnelApi, 'createRow');
  render(
    <EmployeePicker dormitoryId="16" tableKey="residents" onClose={vi.fn()} onSaved={vi.fn()} />,
  );
  const user = userEvent.setup();
  await user.type(screen.getByTestId('employee-picker-search'), 'Гибадатова');
  expect(await screen.findByTestId('employee-picker-busy-busy')).toHaveTextContent(
    'Сотрудник занят: проживает в общежитии «Торбеево»',
  );
  const option = screen.getByTestId('employee-picker-option-busy') as HTMLInputElement;
  expect(option).toBeDisabled();
  expect(option.checked).toBe(false);
  expect(screen.getByTestId('employee-picker-submit')).toBeDisabled();
  await user.click(option);
  expect(create).not.toHaveBeenCalled();
});

it('среди нескольких результатов не даёт выбрать занятого, а свободного выбирает', async () => {
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [
      lookup('busy', 'Гибадатова Линария Ласыновна', busy(31, 'Торбеево')),
      lookup('free', 'Гибадатова Анна'),
    ],
  });
  render(
    <EmployeePicker dormitoryId="16" tableKey="residents" onClose={vi.fn()} onSaved={vi.fn()} />,
  );
  const user = userEvent.setup();
  await user.type(screen.getByTestId('employee-picker-search'), 'Гибадатова');
  expect(await screen.findByTestId('employee-picker-option-busy')).toBeDisabled();
  expect(screen.getByTestId('employee-picker-option-free')).toBeEnabled();
  expect(screen.getByTestId('employee-picker-submit')).toBeDisabled();
  await user.click(screen.getByTestId('employee-picker-option-free'));
  expect(screen.getByTestId('employee-picker-submit')).toBeEnabled();
});

it('показывает текст 409 сервера под формой и оставляет пикер открытым', async () => {
  vi.spyOn(personnelApi, 'searchEmployees').mockResolvedValue({
    items: [lookup('one', 'Иванова Анна')],
  });
  vi.spyOn(personnelApi, 'createRow').mockRejectedValue(
    new ApiError(409, 'Сотрудник занят: проживает в общежитии «Торбеево»'),
  );
  render(
    <EmployeePicker dormitoryId="16" tableKey="residents" onClose={vi.fn()} onSaved={vi.fn()} />,
  );
  const user = userEvent.setup();
  await user.type(screen.getByTestId('employee-picker-search'), 'Иванова');
  expect(await screen.findByTestId('employee-picker-option-one')).toBeEnabled();
  await user.click(screen.getByTestId('employee-picker-submit'));
  expect(await screen.findByTestId('employee-picker-error')).toHaveTextContent(
    'Сотрудник занят: проживает в общежитии «Торбеево»',
  );
  expect(screen.getByTestId('employee-picker')).toBeInTheDocument();
});
