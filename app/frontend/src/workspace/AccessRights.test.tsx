import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { PermissionCatalogItem, PermissionLevel, Role, RoleListResponse } from '../api/client';
import { mockFetch } from '../test/mockFetch';
import { AccessRights } from './AccessRights';

const KEYS: { key: string; group: string; view: boolean; edit: boolean; parent?: string }[] = [
  { key: 'overview', group: 'Обзор', view: true, edit: true },
  { key: 'dormitories', group: 'Общежития', view: true, edit: true },
  {
    key: 'table_settings',
    group: 'Настройки таблиц общежития',
    view: false,
    edit: true,
    parent: 'dormitories',
  },
  { key: 'export', group: 'Экспорт общежитий', view: false, edit: true, parent: 'dormitories' },
  { key: 'report_structure', group: 'Общий отчёт', view: false, edit: true, parent: 'dormitories' },
  { key: 'hostels', group: 'Хостелы', view: true, edit: true },
  { key: 'personnel', group: 'Персонал', view: true, edit: true },
  { key: 'personnel_card', group: 'Карточка персонала', view: true, edit: true },
  { key: 'import', group: 'Импорт', view: false, edit: true, parent: 'personnel' },
  { key: 'documents', group: 'Документы', view: true, edit: true },
  { key: 'statistics', group: 'Статистика', view: true, edit: true },
  { key: 'crm_individual', group: 'CRM — физические лица', view: true, edit: true },
  { key: 'crm_legal_entity', group: 'CRM — юридические лица', view: true, edit: true },
  { key: 'shop', group: 'Магазин улучшений', view: true, edit: true },
  { key: 'organization', group: 'Организация', view: true, edit: true },
  { key: 'members', group: 'Сотрудники', view: true, edit: true },
  { key: 'profile', group: 'Личные данные', view: true, edit: true },
];

const CATALOG: PermissionCatalogItem[] = KEYS.map((item) => ({
  key: item.key,
  group: item.group,
  view_label: item.view ? item.group : null,
  edit_label: item.group,
  levels: item.view ? ['view', 'edit'] : ['edit'],
  parent: item.parent ?? null,
}));

function allLevels(level: PermissionLevel): Record<string, PermissionLevel> {
  return Object.fromEntries(KEYS.map((item) => [item.key, level]));
}

function role(id: number, name: string, extra: Partial<Role> = {}): Role {
  return {
    id,
    name,
    description: null,
    is_owner: false,
    only_own_dormitories: false,
    permissions: allLevels('none'),
    ...extra,
  };
}

const OWNER = role(1, 'Владелец', {
  is_owner: true,
  description: 'Полный доступ',
  permissions: allLevels('edit'),
});
const MANAGER = role(2, 'Менеджер', {
  description: 'Работа с общежитиями',
  permissions: { ...allLevels('none'), overview: 'edit', dormitories: 'view' },
});
const COMMANDANT = role(3, 'Комендант', {
  only_own_dormitories: true,
  permissions: { ...allLevels('none'), dormitories: 'view', personnel_card: 'edit' },
});

const DATA: RoleListResponse = { catalog: CATALOG, roles: [OWNER, MANAGER, COMMANDANT] };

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
  it('показывает список ролей и сохраняет новую роль с зависимостями прав', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url === '/api/organization/roles' && (init?.method ?? 'GET') === 'GET') {
        return { status: 200, body: DATA };
      }
      if (url === '/api/organization/roles' && init?.method === 'POST') {
        const body = JSON.parse(String(init.body));
        return { status: 201, body: role(4, body.name, body) };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    const user = userEvent.setup();
    render(<AccessRights />);

    expect(screen.getByTestId('access-rights-loading')).toHaveTextContent(
      'Загружаем роли организации…',
    );
    const list = await screen.findByTestId('access-rights-table');
    expect(list).toHaveTextContent('Владелец');
    expect(list).toHaveTextContent('Менеджер');
    expect(screen.queryByTestId('role-edit-1')).not.toBeInTheDocument();
    expect(screen.queryByTestId('role-delete-1')).not.toBeInTheDocument();
    expect(screen.getByTestId('role-edit-2')).toBeInTheDocument();

    await user.click(screen.getByTestId('role-add'));
    expect(screen.getByTestId('role-form')).toBeInTheDocument();
    await user.type(screen.getByTestId('role-form-name'), 'Дежурная смена');
    await user.type(screen.getByTestId('role-form-description'), 'Смена на объекте');
    await user.click(screen.getByTestId('role-form-own-dormitories'));

    // Дочернее действие недоступно без просмотра родителя.
    const tableSettings = screen.getByTestId('access-right-new-table_settings');
    expect(tableSettings).toBeDisabled();
    await user.click(screen.getByTestId('access-right-new-dormitories'));
    expect(tableSettings).toBeEnabled();
    await user.click(tableSettings);
    expect(tableSettings).toBeChecked();
    // Снятие просмотра родителя снимает дочернее действие.
    await user.click(screen.getByTestId('access-right-new-dormitories'));
    expect(tableSettings).not.toBeChecked();

    await user.click(screen.getByTestId('access-right-new-overview-edit'));
    expect(screen.getByTestId('access-right-new-overview')).toBeChecked();
    expect(screen.getByTestId('access-right-new-overview')).toBeDisabled();

    await user.click(screen.getByTestId('role-form-save'));
    await screen.findByText('Изменения сохранены');
    const postCall = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(postCall).toBeDefined();
    expect(JSON.parse(String(postCall?.[1]?.body))).toMatchObject({
      name: 'Дежурная смена',
      description: 'Смена на объекте',
      only_own_dormitories: true,
      permissions: { overview: 'edit', dormitories: 'none', table_settings: 'none' },
    });
  });

  it('редактирует существующую роль и блокирует форму на время сохранения', async () => {
    let resolvePatch: ((response: Response) => void) | undefined;
    const pending = new Promise<Response>((resolve) => {
      resolvePatch = resolve;
    });
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === '/api/organization/roles' && (init?.method ?? 'GET') === 'GET') {
        return Promise.resolve(jsonResponse(200, DATA));
      }
      if (init?.method === 'PATCH') return pending;
      return Promise.resolve(jsonResponse(404, { detail: 'Не найдено' }));
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();
    render(<AccessRights />);

    await screen.findByTestId('access-rights-table');
    await user.click(screen.getByTestId('role-edit-2'));
    const name = screen.getByTestId('role-form-name');
    expect(name).toHaveValue('Менеджер');
    expect(screen.getByTestId('access-right-2-dormitories')).toBeChecked();
    expect(screen.getByTestId('access-right-2-table_settings')).not.toBeChecked();

    await user.clear(name);
    await user.type(name, 'Старший менеджер');
    await user.click(screen.getByTestId('role-form-save'));
    expect(screen.getByTestId('access-rights-status')).toHaveTextContent('Сохраняем…');
    expect(screen.getByTestId('role-form')).toHaveAttribute('aria-busy', 'true');

    const updated = { ...MANAGER, name: 'Старший менеджер' };
    await act(async () => {
      resolvePatch?.(jsonResponse(200, updated));
      await pending;
    });
    await screen.findByText('Изменения сохранены');
    expect(screen.getByTestId('access-rights-table')).toHaveTextContent('Старший менеджер');
    const patchCall = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(JSON.parse(String(patchCall?.[1]?.body))).toMatchObject({ name: 'Старший менеджер' });
  });

  it('показывает ошибку формы дословно и оставляет форму открытой', async () => {
    mockFetch((url, init) => {
      if (url === '/api/organization/roles' && (init?.method ?? 'GET') === 'GET') {
        return { status: 200, body: DATA };
      }
      if (init?.method === 'POST') {
        return {
          status: 422,
          body: {
            detail: 'Право «Настройки таблиц общежития» требует просмотра раздела «Общежития»',
          },
        };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    const user = userEvent.setup();
    render(<AccessRights />);
    await screen.findByTestId('access-rights-table');
    await user.click(screen.getByTestId('role-add'));
    await user.type(screen.getByTestId('role-form-name'), 'Без общежитий');
    await user.click(screen.getByTestId('role-form-save'));

    const error = await screen.findByTestId('role-form-error');
    expect(error).toHaveAttribute('role', 'alert');
    expect(error).toHaveTextContent(
      'Право «Настройки таблиц общежития» требует просмотра раздела «Общежития»',
    );
    expect(screen.getByTestId('role-form')).toBeInTheDocument();
  });

  it('удаляет роль только после подтверждения и показывает 409 дословно', async () => {
    let deleteStatus = 409;
    mockFetch((url, init) => {
      if (url === '/api/organization/roles' && (init?.method ?? 'GET') === 'GET') {
        return { status: 200, body: DATA };
      }
      if (url === '/api/organization/roles/3' && init?.method === 'DELETE') {
        return deleteStatus === 204
          ? { status: 204 }
          : { status: 409, body: { detail: 'Роль назначена сотрудникам' } };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    const user = userEvent.setup();
    render(<AccessRights />);
    await screen.findByTestId('access-rights-table');
    await user.click(screen.getByTestId('role-delete-3'));
    await user.click(screen.getByTestId('role-delete-confirm'));
    const error = await screen.findByTestId('access-rights-error');
    expect(error).toHaveAttribute('role', 'alert');
    expect(error).toHaveTextContent('Роль назначена сотрудникам');

    deleteStatus = 204;
    await user.click(screen.getByTestId('role-delete-3'));
    await user.click(screen.getByTestId('role-delete-confirm'));
    await screen.findByText('Изменения сохранены');
    expect(screen.getByTestId('access-rights-table')).not.toHaveTextContent('Комендант');
  });

  it('на 403 показывает сообщение без списка ролей', async () => {
    mockFetch((url) => {
      if (url === '/api/organization/roles') {
        return { status: 403, body: { detail: 'Недостаточно прав' } };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    render(<AccessRights />);

    const forbidden = await screen.findByTestId('access-rights-forbidden');
    expect(forbidden).toHaveAttribute('role', 'alert');
    expect(forbidden).toHaveTextContent('Недостаточно прав');
    expect(screen.queryByTestId('access-rights-table')).not.toBeInTheDocument();
    expect(screen.queryByTestId('role-add')).not.toBeInTheDocument();
  });

  it('показывает ошибку загрузки и перезагружает по «Повторить»', async () => {
    let loads = 0;
    mockFetch((url) => {
      if (url === '/api/organization/roles') {
        loads += 1;
        return loads === 1
          ? { status: 500, body: { detail: 'Сервис временно недоступен' } }
          : { status: 200, body: DATA };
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
});
