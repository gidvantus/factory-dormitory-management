import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { CardFieldConflict, Employee } from '../../api/personnel';
import { mockFetch } from '../../test/mockFetch';
import { EmployeeProfileDialog } from './EmployeeProfileDialog';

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

afterEach(() => vi.unstubAllGlobals());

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
