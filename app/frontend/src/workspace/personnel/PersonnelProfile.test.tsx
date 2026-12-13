import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { CardFieldConflict, Employee, EmployeeDetail } from '../../api/personnel';
import { mockFetch } from '../../test/mockFetch';
import { EmployeeProfileDialog } from './EmployeeProfileDialog';
import styles from './Personnel.module.css';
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

function profile(person: Employee = employee): JSX.Element {
  return (
    <PersonnelProfile
      employee={person}
      data={{ dormitories: [] }}
      loadedDetail={detail}
      tab="overview"
      onClose={vi.fn()}
      onReload={vi.fn()}
      mutate={async (action) => {
        await action();
      }}
    />
  );
}

it('правит табельный номер в форме «Уточнить данные», отдельной кнопки нет', async () => {
  const user = userEvent.setup();
  let body: unknown;
  mockFetch((url, init) => {
    if (url.endsWith('/api/personnel/employees/employee-1') && init?.method === 'PATCH') {
      body = JSON.parse(String(init.body));
      return { status: 200, body: { ok: true } };
    }
    return { status: 404 };
  });
  render(profile({ ...employee, personnel_number: '007' }));

  expect(screen.queryByTestId('personnel-number-edit')).not.toBeInTheDocument();
  expect(screen.queryByTestId('personnel-number-input')).not.toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'Уточнить данные' }));
  const number = screen.getByTestId('personnel-edit-personnel-number');
  expect(number).toHaveValue('007');
  expect(number).not.toHaveAttribute('readonly');

  await user.clear(number);
  await user.type(number, '008');
  await user.click(screen.getByTestId('personnel-edit-save'));

  await waitFor(() => expect(body).toMatchObject({ personnel_number: '008' }));
  // Успешное сохранение закрывает форму.
  await waitFor(() =>
    expect(screen.queryByTestId('personnel-edit-personnel-number')).not.toBeInTheDocument(),
  );
});

it('показывает 409 под формой и оставляет её открытой', async () => {
  const user = userEvent.setup();
  mockFetch((url, init) => {
    if (url.endsWith('/api/personnel/employees/employee-1') && init?.method === 'PATCH') {
      return {
        status: 409,
        body: { detail: { message: 'Сотрудник с таким табельным номером уже есть' } },
      };
    }
    return { status: 404 };
  });
  render(profile({ ...employee, personnel_number: '007' }));

  await user.click(screen.getByRole('button', { name: 'Уточнить данные' }));
  const number = screen.getByTestId('personnel-edit-personnel-number');
  await user.clear(number);
  await user.type(number, '001');
  await user.click(screen.getByTestId('personnel-edit-save'));

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Сотрудник с таким табельным номером уже есть',
  );
  // Форма остаётся открытой, введённое не теряется: номер можно исправить.
  expect(screen.getByTestId('personnel-edit-personnel-number')).toHaveValue('001');
});

it('делает все поля формы карточки одной высоты, включая ФИО', async () => {
  const user = userEvent.setup();
  mockFetch(() => ({ status: 404 }));
  render(profile(employee));

  await user.click(screen.getByRole('button', { name: 'Уточнить данные' }));

  const form = screen.getByTestId('personnel-edit-full-name').closest('form');
  expect(form).not.toBeNull();
  // ФИО стоит вне `.formGrid`, поэтому одинаковую высоту полей задаёт класс формы.
  expect(form).toHaveClass(styles.editForm);

  // jsdom не считает CSS модулей: правило высоты проверяем по файлу стилей.
  const css = readFileSync(
    resolve(process.cwd(), 'src/workspace/personnel/Personnel.module.css'),
    'utf8',
  );
  const rule =
    /\.editForm input:not\(\[type='checkbox'\]\):not\(\[type='radio'\]\),\s*\.editForm select \{([^}]*)\}/.exec(
      css,
    )?.[1] ?? '';
  expect(rule).toContain('height: 44px');
  expect(rule).toContain('font-size: 14px');
  expect(rule).toContain('padding: 0 11px');

  // `.formGrid` берут ещё шесть диалогов раздела: оформление формы карточки
  // не должно перестилизовать их сетки и поля (#368).
  expect(css).not.toMatch(/\.formGrid input/);
  expect(css).not.toMatch(/\.formGrid select/);
  expect(css).not.toMatch(/(?:^|\n)\.formGrid \{[^}]*align-items/m);
});
