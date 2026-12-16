import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import * as session from '../../auth/SessionProvider';
import { ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type {
  Employee,
  EmployeeBrief,
  EmployeeProfileData,
  PersonnelData,
} from '../../api/personnel';
import { PersonnelCreateDialog } from './PersonnelCreateDialog';
import personnelStyles from './Personnel.module.css';
import { Personnel } from '../Personnel';
import { UnsavedChangesProvider } from '../../components/UnsavedChanges';
import { renderWithExchangePermissions as render } from '../../test/renderWithExchangePermissions';
import { mockPersonnelServer } from '../../test/personnelServer';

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

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('PersonnelCreateDialog', () => {
  it('вешает на панель и форму классы modal и form из Personnel.module.css', () => {
    render(<PersonnelCreateDialog onClose={vi.fn()} onCreated={vi.fn()} onOpen={vi.fn()} />);

    expect(screen.getByTestId('personnel-create-modal')).toHaveClass(personnelStyles.modal);
    expect(screen.getByTestId('personnel-create-form')).toHaveClass(personnelStyles.form);
  });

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
    // Текст отказа — дословно серверный, а не собранный из номера.
    expect(conflict).toHaveTextContent('Сотрудник с таким табельным номером уже есть');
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

  it('со страницы открывает карточку по id, даже если её нет в загруженном списке', async () => {
    const user = userEvent.setup();
    vi.spyOn(session, 'useSession').mockReturnValue({
      status: 'authenticated',
      user: null,
      setUser: vi.fn(),
      refresh: vi.fn(),
      logout: vi.fn(),
    });
    mockPersonnelServer(emptyPage());
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    vi.spyOn(personnelApi, 'createEmployee').mockRejectedValue(
      new ApiError(409, 'Сотрудник с таким табельным номером уже есть', false, {
        message: 'Сотрудник с таким табельным номером уже есть',
        employee: brief,
      }),
    );
    const profile = vi
      .spyOn(personnelApi, 'profile')
      .mockResolvedValue(profileData('existing-card', 'Петров Пётр', '00417'));

    // Node Request и jsdom AbortSignal несовместимы: data-роутер шлёт signal,
    // поэтому в тесте запрос создаётся без него — маршрут от этого не зависит.
    const NativeRequest = Request;
    vi.stubGlobal(
      'Request',
      class extends NativeRequest {
        constructor(input: RequestInfo | URL, init?: RequestInit) {
          super(input, { ...init, signal: undefined });
        }
      },
    );
    const router = createMemoryRouter(
      [
        {
          path: '/cabinet/personnel',
          element: (
            <UnsavedChangesProvider>
              <Personnel />
            </UnsavedChangesProvider>
          ),
        },
      ],
      { initialEntries: ['/cabinet/personnel?view=list'] },
    );
    render(<RouterProvider router={router} />);

    await user.click(await screen.findByTestId('personnel-add-employee'));
    await user.type(screen.getByTestId('personnel-create-number'), '00417');
    await user.click(screen.getByTestId('personnel-create-submit'));
    await user.click(await screen.findByTestId('personnel-create-open-card'));

    // Это осознанный переход к найденной карточке, а не уход с заполненной формы.
    expect(confirm).not.toHaveBeenCalled();
    const card = within(await screen.findByTestId('personnel-profile'));
    expect(card.getByRole('heading', { name: 'Петров Пётр' })).toBeInTheDocument();
    expect(card.getAllByText(/00417/).length).toBeGreaterThan(0);
    expect(screen.queryByText('Карточка не найдена')).not.toBeInTheDocument();
    // Карточку грузим по id: в загруженной странице списка её нет.
    expect(profile).toHaveBeenCalledWith({ employeeId: 'existing-card' }, expect.anything());

    // Оба владельца блокировки отпускают её: страница снова прокручивается.
    await user.click(screen.getByTestId('personnel-profile-close'));
    await waitFor(() => expect(screen.queryByTestId('personnel-profile')).toBeNull());
    expect(document.body.style.overflow).toBe('');
  });
});

function emptyPage(): PersonnelData {
  return {
    today: '2026-10-10',
    dormitories: [{ id: 1, name: 'Северное', client_name: 'Клиент', is_archived: false }],
    employees: [],
    plans: [],
    arrival_plans: [],
    preferences: { revision: 0, blocks: null, lists: [] },
  };
}

function profileData(id: string, name: string, number: string): EmployeeProfileData {
  return {
    employee: employee({ id, member_ids: [id], full_name: name, personnel_number: number }),
    dormitories: [],
    detail: { employee_id: id, events: [], notes: [], merges: [] },
  };
}
