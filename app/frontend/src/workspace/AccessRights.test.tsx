import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AccessRole, RolePermission } from '../api/client';
import { mockFetch } from '../test/mockFetch';
import { AccessRights } from './AccessRights';

const ROLES: AccessRole[] = ['manager', 'admin', 'commandant'];

function roleRow(role: AccessRole): RolePermission {
  return {
    role,
    import_enabled: true,
    export_enabled: true,
    overview_enabled: true,
    dormitories_enabled: true,
    personnel_enabled: true,
    crm_individual_enabled: true,
    crm_legal_entity_enabled: true,
    statistics_enabled: true,
    documents_enabled: true,
    shop_enabled: true,
    organization_enabled: true,
    members_enabled: true,
    profile_enabled: true,
    dormitory_manage_enabled: true,
    hostel_manage_enabled: true,
    table_settings_enabled: true,
    overview_edit_enabled: true,
    personnel_edit_enabled: true,
    statistics_edit_enabled: true,
    personnel_card_edit_enabled: true,
    report_structure_enabled: true,
  };
}

const ROWS = ROLES.map(roleRow);

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Права и доступы', () => {
  it('показывает загрузку, матрицу 21×3 и сохраняет только изменённое право', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url === '/api/organization/access-rights' && (init?.method ?? 'GET') === 'GET') {
        return { status: 200, body: ROWS };
      }
      if (url === '/api/organization/access-rights/manager' && init?.method === 'PATCH') {
        return { status: 200, body: { ...ROWS[0], import_enabled: false } };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    render(<AccessRights />);

    expect(screen.getByTestId('access-rights-loading')).toHaveTextContent(
      'Загружаем права доступа…',
    );
    expect(await screen.findByTestId('access-rights-table')).toBeInTheDocument();
    expect(screen.getAllByRole('checkbox')).toHaveLength(63);
    expect(screen.getByRole('columnheader', { name: 'Раздел или действие' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Менеджер' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Администратор' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Комендант' })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Импорт' })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Структура общего отчёта' })).toBeInTheDocument();

    const checkbox = screen.getByTestId('access-right-manager-import_enabled');
    expect(checkbox).toBeChecked();
    expect(checkbox).toHaveAttribute('aria-label', 'Менеджер: импорт');
    expect(screen.getByTestId('access-right-manager-crm_individual_enabled')).toBeChecked();
    expect(screen.getByTestId('access-right-commandant-report_structure_enabled')).toBeChecked();
    expect(screen.queryByRole('checkbox', { name: 'Менеджер: crm' })).not.toBeInTheDocument();

    await userEvent.setup().click(checkbox);
    await screen.findByText('Изменения сохранены');
    expect(checkbox).not.toBeChecked();
    expect(screen.getByTestId('access-right-manager-export_enabled')).toBeChecked();

    const patchCall = fetchMock.mock.calls.find(
      ([url, init]) =>
        url === '/api/organization/access-rights/manager' && init?.method === 'PATCH',
    );
    expect(patchCall).toBeDefined();
    expect(JSON.parse(String(patchCall?.[1]?.body))).toEqual({ import_enabled: false });
  });

  it('блокирует чекбоксы на время сохранения и не шлёт второй запрос', async () => {
    let resolvePatch: ((response: Response) => void) | undefined;
    const pendingPatch = new Promise<Response>((resolve) => {
      resolvePatch = resolve;
    });
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === '/api/organization/access-rights') {
        return Promise.resolve(jsonResponse(200, ROWS));
      }
      if (init?.method === 'PATCH') return pendingPatch;
      return Promise.resolve(jsonResponse(404, { detail: 'Не найдено' }));
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    render(<AccessRights />);

    const table = await screen.findByTestId('access-rights-table');
    const checkbox = screen.getByTestId('access-right-admin-export_enabled');
    await user.click(checkbox);

    expect(checkbox).toBeDisabled();
    expect(
      screen.getAllByRole('checkbox').every((item) => (item as HTMLInputElement).disabled),
    ).toBe(true);
    expect(screen.getByTestId('access-rights-status')).toHaveTextContent('Сохраняем…');

    await act(async () => {
      resolvePatch?.(jsonResponse(200, { ...ROWS[1], export_enabled: false }));
      await pendingPatch;
    });
    await screen.findByText('Изменения сохранены');
    expect(table).toBeInTheDocument();
    expect(screen.getByTestId('access-right-admin-export_enabled')).not.toBeDisabled();
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1);
    const patchCall = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(JSON.parse(String(patchCall?.[1]?.body))).toEqual({ export_enabled: false });
  });

  it('возвращает прежнюю галочку и показывает detail сервера при ошибке сохранения', async () => {
    mockFetch((url, init) => {
      if (url === '/api/organization/access-rights') return { status: 200, body: ROWS };
      if (url === '/api/organization/access-rights/commandant' && init?.method === 'PATCH') {
        return { status: 502, body: { detail: 'Основной API недоступен' } };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    render(<AccessRights />);

    const checkbox = await screen.findByTestId('access-right-commandant-export_enabled');
    await userEvent.setup().click(checkbox);

    const error = await screen.findByTestId('access-rights-save-error');
    expect(error).toHaveAttribute('role', 'alert');
    expect(error).toHaveTextContent('Основной API недоступен');
    expect(checkbox).toBeChecked();
    expect(checkbox).not.toBeDisabled();
  });

  it('показывает запасной текст, если сервер не прислал причину ошибки сохранения', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === '/api/organization/access-rights') {
        return Promise.resolve(jsonResponse(200, ROWS));
      }
      if (init?.method === 'PATCH') return Promise.reject(new Error('network down'));
      return Promise.resolve(jsonResponse(404, { detail: 'Не найдено' }));
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<AccessRights />);

    const checkbox = await screen.findByTestId('access-right-manager-export_enabled');
    await userEvent.setup().click(checkbox);

    expect(await screen.findByTestId('access-rights-save-error')).toHaveTextContent(
      'Не удалось сохранить права доступа',
    );
    expect(checkbox).toBeChecked();
  });

  it('показывает ошибку загрузки с detail сервера и перезагружает по «Повторить»', async () => {
    let loads = 0;
    mockFetch((url) => {
      if (url === '/api/organization/access-rights') {
        loads += 1;
        return loads === 1
          ? { status: 500, body: { detail: 'Сервис временно недоступен' } }
          : { status: 200, body: ROWS };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    render(<AccessRights />);

    const error = await screen.findByTestId('access-rights-error');
    expect(error).toHaveAttribute('role', 'alert');
    expect(error).toHaveTextContent('Сервис временно недоступен');
    expect(screen.queryByTestId('access-rights-table')).not.toBeInTheDocument();

    await userEvent.setup().click(screen.getByTestId('access-rights-retry'));
    expect(await screen.findByTestId('access-rights-table')).toBeInTheDocument();
    expect(loads).toBe(2);
  });

  it('показывает запасной текст при сетевой ошибке загрузки', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('network down'))),
    );
    render(<AccessRights />);

    expect(await screen.findByTestId('access-rights-error')).toHaveTextContent(
      'Не удалось загрузить права доступа',
    );
  });

  it('на 403 показывает «Недостаточно прав» и не рисует таблицу', async () => {
    mockFetch((url) => {
      if (url === '/api/organization/access-rights') {
        return { status: 403, body: { detail: 'Недостаточно прав' } };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    render(<AccessRights />);

    const forbidden = await screen.findByTestId('access-rights-forbidden');
    expect(forbidden).toHaveAttribute('role', 'alert');
    expect(forbidden).toHaveTextContent('Недостаточно прав');
    expect(screen.queryByTestId('access-rights-table')).not.toBeInTheDocument();
    expect(screen.queryByTestId('access-rights-retry')).not.toBeInTheDocument();
  });

  it('показывает примечание под таблицей', async () => {
    mockFetch(() => ({ status: 200, body: ROWS }));
    render(<AccessRights />);

    await screen.findByTestId('access-rights-table');
    expect(
      screen.getByText(
        'Владелец организации сохраняет полный доступ. Отключённые разделы скрыты и недоступны по прямой ссылке. Разрешения отдельных таблиц также учитываются.',
      ),
    ).toBeInTheDocument();
  });
});
