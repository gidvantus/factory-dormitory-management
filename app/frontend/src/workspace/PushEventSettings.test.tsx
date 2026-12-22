import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockFetch } from '../test/mockFetch';
import type { MockHandler, MockResponse } from '../test/mockFetch';
import {
  PUSH_EMPLOYEES_ERROR_TEXT,
  PUSH_SETTINGS_ERROR_TEXT,
  PushEventSettings,
} from './PushEventSettings';

const EMPLOYEES = [
  {
    user_id: 1,
    full_name: 'Кузнецов Антон Вячеславович',
    email: 'owner@example.com',
    role: 'owner',
    is_subscribed: true,
  },
  {
    user_id: 2,
    full_name: 'Гибадатова Линария Ласыновна',
    email: 'manager@example.com',
    role: 'manager',
    is_subscribed: false,
  },
];

const EVENTS = [
  {
    code: 'owner_subscription_expiring',
    title: 'Пробный период или тариф заканчивается',
    description: 'Пробный период или тариф организации заканчивается в ближайшие 14 дней',
    roles: ['owner'],
  },
  {
    code: 'admin_manager_reports_ready',
    title: 'Все отчёты готовы',
    description: 'Все отчёты за сегодня подтверждены',
    roles: ['admin', 'manager'],
  },
  {
    code: 'manager_commandant_arrival_plan',
    title: 'План заездов на сегодня и завтра',
    description: 'В плане заездов есть сотрудник на сегодня или завтра',
    roles: ['manager', 'commandant'],
  },
];

const OWNER_SETTINGS = {
  employee_id: 1,
  full_name: 'Кузнецов Антон Вячеславович',
  role: 'owner',
  is_subscribed: true,
  events: [
    {
      event_code: 'owner_subscription_expiring',
      title: 'Пробный период или тариф заканчивается',
      description: 'Пробный период или тариф организации заканчивается в ближайшие 14 дней',
      is_enabled: true,
      notify_time: '09:00',
    },
  ],
};

const MANAGER_SETTINGS = {
  employee_id: 2,
  full_name: 'Гибадатова Линария Ласыновна',
  role: 'manager',
  is_subscribed: false,
  events: [
    {
      event_code: 'admin_manager_reports_ready',
      title: 'Все отчёты готовы',
      description: 'Все отчёты за сегодня подтверждены',
      is_enabled: false,
      notify_time: '09:00',
    },
    {
      event_code: 'manager_commandant_arrival_plan',
      title: 'План заездов на сегодня и завтра',
      description: 'В плане заездов есть сотрудник на сегодня или завтра',
      is_enabled: true,
      notify_time: '08:00',
    },
  ],
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function defaultRoutes(
  override: (url: string, init?: RequestInit) => MockResponse | undefined = () => undefined,
): MockHandler {
  return (url, init) => {
    const custom = override(url, init);
    if (custom) return custom;
    if (url.endsWith('/api/push/employees')) return { status: 200, body: EMPLOYEES };
    if (url.endsWith('/api/push/events')) return { status: 200, body: EVENTS };
    if (url.endsWith('/api/push/settings?employee_id=1')) {
      return { status: 200, body: OWNER_SETTINGS };
    }
    if (url.endsWith('/api/push/settings?employee_id=2')) {
      return { status: 200, body: MANAGER_SETTINGS };
    }
    return { status: 404, body: { detail: 'Не найдено' } };
  };
}

function mount(handler: MockHandler): ReturnType<typeof vi.fn> {
  const fetchMock = mockFetch(handler);
  render(
    <MemoryRouter>
      <PushEventSettings />
    </MemoryRouter>,
  );
  return fetchMock;
}

async function selectManager(): Promise<void> {
  const select = await screen.findByTestId('push-employee-select');
  await userEvent.setup().selectOptions(select, '2');
  await screen.findByTestId('push-event-row-admin_manager_reports_ready');
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Матрица push-событий сотрудника', () => {
  it('загружает первого сотрудника, его роль, статус подписки и события', async () => {
    const fetchMock = mount(defaultRoutes());

    expect(await screen.findByTestId('push-employee-select')).toHaveValue('1');
    expect(await screen.findByTestId('push-events-list')).toBeInTheDocument();
    expect(screen.getByTestId('push-employee-subscribed')).toHaveTextContent('Подписан');
    expect(
      screen.getByRole('heading', { name: 'События для роли «Владелец»' }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('push-event-row-owner_subscription_expiring')).toBeInTheDocument();
    expect(
      screen.queryByTestId('push-event-row-admin_manager_reports_ready'),
    ).not.toBeInTheDocument();
    expect(screen.getByTestId('push-event-toggle-owner_subscription_expiring')).toBeChecked();
    expect(screen.getByTestId('push-event-time-owner_subscription_expiring')).toHaveValue('09:00');
    expect(fetchMock.mock.calls.some((call) => String(call[0]).endsWith('/api/push/events'))).toBe(
      true,
    );
  });

  it('при смене сотрудника перезапрашивает настройки и показывает только события его роли', async () => {
    const fetchMock = mount(defaultRoutes());

    await selectManager();

    expect(screen.getByTestId('push-employee-subscribed')).toHaveTextContent('Не подписан');
    expect(screen.getByText(/Браузер сотрудника не подписан на пуши/)).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: 'События для роли «Менеджер»' }),
    ).toBeInTheDocument();
    const list = screen.getByTestId('push-events-list');
    expect(
      within(list).getByTestId('push-event-row-admin_manager_reports_ready'),
    ).toBeInTheDocument();
    expect(
      within(list).getByTestId('push-event-row-manager_commandant_arrival_plan'),
    ).toBeInTheDocument();
    expect(
      within(list).queryByTestId('push-event-row-owner_subscription_expiring'),
    ).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some((call) =>
        String(call[0]).endsWith('/api/push/settings?employee_id=2'),
      ),
    ).toBe(true);
  });

  it('переключатель сразу отправляет PUT с текущим временем и сохраняет ответ', async () => {
    let sentBody: unknown;
    const fetchMock = mount(
      defaultRoutes((url, init) => {
        if (
          url.endsWith('/api/push/settings/2/admin_manager_reports_ready') &&
          init?.method === 'PUT'
        ) {
          sentBody = JSON.parse(String(init.body));
          const input = sentBody as { is_enabled: boolean; notify_time: string };
          return {
            status: 200,
            body: { event_code: 'admin_manager_reports_ready', ...input },
          };
        }
        return undefined;
      }),
    );
    await selectManager();
    const toggle = screen.getByTestId('push-event-toggle-admin_manager_reports_ready');

    await userEvent.setup().click(toggle);

    await waitFor(() => expect(toggle).toBeChecked());
    expect(sentBody).toEqual({ is_enabled: true, notify_time: '09:00' });
    expect(
      fetchMock.mock.calls.some(
        (call) =>
          String(call[0]).endsWith('/api/push/settings/2/admin_manager_reports_ready') &&
          (call[1] as RequestInit | undefined)?.method === 'PUT',
      ),
    ).toBe(true);
  });

  it('изменение времени сразу отправляет PUT с текущим включением', async () => {
    let sentBody: unknown;
    mount(
      defaultRoutes((url, init) => {
        if (
          url.endsWith('/api/push/settings/2/manager_commandant_arrival_plan') &&
          init?.method === 'PUT'
        ) {
          sentBody = JSON.parse(String(init.body));
          const input = sentBody as { is_enabled: boolean; notify_time: string };
          return {
            status: 200,
            body: { event_code: 'manager_commandant_arrival_plan', ...input },
          };
        }
        return undefined;
      }),
    );
    await selectManager();
    const time = screen.getByTestId('push-event-time-manager_commandant_arrival_plan');

    fireEvent.change(time, { target: { value: '08:15' } });

    await waitFor(() => expect(time).toHaveValue('08:15'));
    expect(sentBody).toEqual({ is_enabled: true, notify_time: '08:15' });
  });

  it('ошибка PUT показывает detail дословно и возвращает контролы к прежним значениям', async () => {
    mount(
      defaultRoutes((url, init) => {
        if (
          url.endsWith('/api/push/settings/2/admin_manager_reports_ready') &&
          init?.method === 'PUT'
        ) {
          return { status: 422, body: { detail: 'Укажите время в формате ЧЧ:ММ' } };
        }
        return undefined;
      }),
    );
    await selectManager();
    const time = screen.getByTestId('push-event-time-admin_manager_reports_ready');
    const toggle = screen.getByTestId('push-event-toggle-admin_manager_reports_ready');

    fireEvent.change(time, { target: { value: '08:15' } });

    const error = await screen.findByTestId('push-event-error-admin_manager_reports_ready');
    expect(error.textContent).toBe('Укажите время в формате ЧЧ:ММ');
    expect(time).toHaveValue('09:00');
    expect(toggle).not.toBeChecked();

    await userEvent.setup().click(toggle);
    await waitFor(() =>
      expect(screen.getByTestId('push-event-error-admin_manager_reports_ready').textContent).toBe(
        'Укажите время в формате ЧЧ:ММ',
      ),
    );
    expect(toggle).not.toBeChecked();
    expect(time).toHaveValue('09:00');
  });

  it('на время сохранения строка неактивна', async () => {
    let resolvePut!: (response: Response) => void;
    const putPromise = new Promise<Response>((resolve) => {
      resolvePut = resolve;
    });
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/push/employees')) return json(EMPLOYEES);
      if (url.endsWith('/api/push/events')) return json(EVENTS);
      if (url.endsWith('/api/push/settings?employee_id=1')) return json(OWNER_SETTINGS);
      if (url.endsWith('/api/push/settings?employee_id=2')) return json(MANAGER_SETTINGS);
      if (init?.method === 'PUT') return putPromise;
      return json({ detail: 'Не найдено' }, 404);
    });
    vi.stubGlobal('fetch', fetchMock);
    render(
      <MemoryRouter>
        <PushEventSettings />
      </MemoryRouter>,
    );
    await selectManager();
    const row = screen.getByTestId('push-event-row-admin_manager_reports_ready');
    const toggle = screen.getByTestId('push-event-toggle-admin_manager_reports_ready');
    const time = screen.getByTestId('push-event-time-admin_manager_reports_ready');

    await userEvent.setup().click(toggle);

    await waitFor(() => expect(row).toHaveAttribute('aria-busy', 'true'));
    expect(toggle).toBeDisabled();
    expect(time).toBeDisabled();
    expect(within(row).getByText('Сохраняем…')).toBeInTheDocument();

    resolvePut(
      json({ event_code: 'admin_manager_reports_ready', is_enabled: true, notify_time: '09:00' }),
    );
    await waitFor(() => expect(toggle).toBeEnabled());
    expect(row).not.toHaveAttribute('aria-busy', 'true');
    expect(toggle).toBeChecked();
  });

  it('показывает загрузку сотрудников', () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/push/employees')) {
          return new Promise<Response>(() => undefined);
        }
        return json(EVENTS);
      }),
    );
    render(
      <MemoryRouter>
        <PushEventSettings />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('push-employees-loading')).toBeInTheDocument();
    expect(screen.getByTestId('push-employees-loading')).toHaveTextContent(
      'Загружаем сотрудников…',
    );
  });

  it('ошибка сотрудников показывает «Повторить» и повторный запрос открывает список', async () => {
    let attempts = 0;
    mount(
      defaultRoutes((url) => {
        if (url.endsWith('/api/push/employees')) {
          attempts += 1;
          if (attempts === 1) return { status: 500, body: { detail: 'Ошибка' } };
        }
        return undefined;
      }),
    );

    expect(await screen.findByTestId('push-employees-error')).toHaveTextContent(
      PUSH_EMPLOYEES_ERROR_TEXT,
    );
    await userEvent.setup().click(screen.getByTestId('push-employees-retry'));

    expect(await screen.findByTestId('push-employee-select')).toHaveValue('1');
    expect(attempts).toBe(2);
    expect(screen.queryByTestId('push-employees-error')).not.toBeInTheDocument();
  });

  it('пустой список сотрудников показывает текст и ссылку в «Сотрудники»', async () => {
    mount(
      defaultRoutes((url) => {
        if (url.endsWith('/api/push/employees')) return { status: 200, body: [] };
        return undefined;
      }),
    );

    expect(await screen.findByTestId('push-employees-empty')).toHaveTextContent(
      'В организации нет активных сотрудников',
    );
    expect(screen.queryByTestId('push-employee-select')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Пригласить сотрудников' })).toHaveAttribute(
      'href',
      '/cabinet/organization/members',
    );
  });

  it('показывает загрузку настроек после выбора сотрудника', async () => {
    let resolveSettings!: (response: Response) => void;
    const settingsPromise = new Promise<Response>((resolve) => {
      resolveSettings = resolve;
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/api/push/employees')) return json(EMPLOYEES);
        if (url.endsWith('/api/push/events')) return json(EVENTS);
        if (url.endsWith('/api/push/settings?employee_id=1')) return settingsPromise;
        return json({ detail: 'Не найдено' }, 404);
      }),
    );
    render(
      <MemoryRouter>
        <PushEventSettings />
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('push-settings-loading')).toHaveTextContent(
      'Загружаем настройки…',
    );
    resolveSettings(json(OWNER_SETTINGS));
    expect(await screen.findByTestId('push-events-list')).toBeInTheDocument();
  });

  it('ошибка настроек показывает «Повторить» и повторный запрос открывает события', async () => {
    let attempts = 0;
    mount(
      defaultRoutes((url) => {
        if (url.endsWith('/api/push/settings?employee_id=1')) {
          attempts += 1;
          if (attempts === 1) return { status: 500, body: { detail: 'Ошибка' } };
        }
        return undefined;
      }),
    );

    expect(await screen.findByTestId('push-settings-error')).toHaveTextContent(
      PUSH_SETTINGS_ERROR_TEXT,
    );
    expect(screen.getByTestId('push-employee-select')).toBeInTheDocument();
    await userEvent.setup().click(screen.getByTestId('push-settings-retry'));

    expect(await screen.findByTestId('push-events-list')).toBeInTheDocument();
    expect(attempts).toBe(2);
    expect(screen.queryByTestId('push-settings-error')).not.toBeInTheDocument();
  });
});
