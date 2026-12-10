import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type { CardFieldConflict, Employee, EmployeeDetail } from '../../api/personnel';
import { mockFetch } from '../../test/mockFetch';
import { EmployeeProfileDialog } from './EmployeeProfileDialog';
import { PersonnelProfile } from './PersonnelProfile';

const employee: Employee = {
  id: 'employee-1',
  full_name: 'Иванов Иван',
  personnel_number: null,
  phone: null,
  member_ids: ['employee-1'],
  identity_status: 'confirmed',
  sources: [],
  current: [],
  history_dormitory_ids: [],
  variants: {},
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([
  { current: '110', selected: '502', button: 'Использовать «502»' },
  { current: null, selected: null, button: 'Оставить текущее значение' },
])(
  'сравнивает номер карточки с источником и сохраняет выбор $button',
  async ({ current, selected, button }) => {
    const conflict: CardFieldConflict = {
      field: 'personnel_number',
      current,
      options: [{ value: '502', sources: ['Индилайн · Приток'] }],
      token: 'test-conflict',
    };
    let resolved = false;
    const choose = vi.fn();
    mockFetch((url, init) => {
      if (url === '/api/personnel/employees/employee-1/profile')
        return {
          status: 200,
          body: {
            employee: { ...employee, personnel_number: resolved ? selected : current },
            dormitories: [],
            detail: {
              employee_id: employee.id,
              events: [],
              notes: [],
              merges: [],
              card_field_conflicts: resolved ? [] : [conflict],
            },
          },
        };
      if (
        url === '/api/personnel/employees/employee-1/card-field-choice' &&
        init?.method === 'POST'
      ) {
        choose(JSON.parse(String(init.body)));
        resolved = true;
        return { status: 200, body: { ok: true } };
      }
      return { status: 404 };
    });

    render(<EmployeeProfileDialog employeeId={employee.id} onClose={vi.fn()} />);
    const conflicts = await screen.findByRole('region', { name: 'Расхождения в данных карточки' });
    const field = within(conflicts).getByRole('group', { name: 'Табельный номер' });
    expect(field).toHaveTextContent(`Текущее значение — ${current ?? 'не указано'}`);
    expect(field).toHaveTextContent('Индилайн · Приток');

    await userEvent.setup().click(within(field).getByRole('button', { name: button }));

    expect(choose).toHaveBeenCalledWith({
      field: 'personnel_number',
      value: selected,
      token: conflict.token,
    });
    await waitFor(() => expect(conflicts).not.toBeInTheDocument());
    expect(screen.getByText('Выбор сохранён.')).toHaveAttribute('role', 'status');
  },
);

const detail: EmployeeDetail = { employee_id: employee.id, events: [], notes: [], merges: [] };

function profile(canCorrectNumber: boolean, onCardFieldChoice = vi.fn()): JSX.Element {
  return (
    <PersonnelProfile
      employee={employee}
      data={{ dormitories: [] }}
      loadedDetail={detail}
      tab="overview"
      onClose={vi.fn()}
      onReload={vi.fn()}
      mutate={async (action) => {
        await action();
      }}
      canCorrectNumber={canCorrectNumber}
      onCardFieldChoice={onCardFieldChoice}
    />
  );
}

it('не показывает исправление номера тому, кто не владелец', () => {
  render(profile(false));
  expect(screen.getByTestId('personnel-missing-number')).toHaveTextContent('номер не указан');
  expect(screen.queryByTestId('personnel-number-edit')).not.toBeInTheDocument();
});

it('исправляет номер владельцем и передаёт карточке новое значение', async () => {
  const user = userEvent.setup();
  const correct = vi.spyOn(personnelApi, 'correctPersonnelNumber').mockResolvedValue({ ok: true });
  const onCardFieldChoice = vi.fn();
  render(
    <PersonnelProfile
      employee={{ ...employee, personnel_number: '007' }}
      data={{ dormitories: [] }}
      loadedDetail={detail}
      tab="overview"
      onClose={vi.fn()}
      onReload={vi.fn()}
      mutate={async (action) => {
        await action();
      }}
      canCorrectNumber
      onCardFieldChoice={onCardFieldChoice}
    />,
  );

  await user.click(screen.getByTestId('personnel-number-edit'));
  const input = screen.getByTestId('personnel-number-input');
  expect(input).toHaveValue('007');
  await user.clear(input);
  await user.type(input, '008');
  await user.click(screen.getByTestId('personnel-number-save'));

  await waitFor(() => expect(correct).toHaveBeenCalledWith('employee-1', '008'));
  await waitFor(() => expect(screen.queryByTestId('personnel-number-input')).toBeNull());
  expect(onCardFieldChoice).toHaveBeenCalledWith('personnel_number', '008');
});

it.each([
  { status: 409, text: 'Сотрудник с таким табельным номером уже есть' },
  { status: 403, text: 'Исправлять табельный номер может только владелец организации' },
])('показывает отказ $status при исправлении номера', async ({ status, text }) => {
  const user = userEvent.setup();
  vi.spyOn(personnelApi, 'correctPersonnelNumber').mockRejectedValue(new ApiError(status, text));
  render(profile(true));

  await user.click(screen.getByTestId('personnel-number-edit'));
  await user.type(screen.getByTestId('personnel-number-input'), '009');
  await user.click(screen.getByTestId('personnel-number-save'));

  expect(await screen.findByRole('alert')).toHaveTextContent(text);
  // Форма остаётся открытой: номер можно исправить на другой.
  expect(screen.getByTestId('personnel-number-input')).toBeInTheDocument();
});
