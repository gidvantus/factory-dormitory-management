import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ExchangePermissionsContext } from '../auth/exchangePermissions';
import type { ExchangePermissions } from '../auth/exchangePermissions';
import type { CrmDirectoryRole, CrmFunnel, CrmStatus } from '../api/client';
import { ALL_EDIT_PERMISSIONS } from '../test/renderWithExchangePermissions';
import { mockFetch as mockApi } from '../test/mockFetch';
import { CrmSettings } from './CrmSettings';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const EDIT_PERMISSIONS = ALL_EDIT_PERMISSIONS;
const VIEW_ONLY: ExchangePermissions = {
  ...ALL_EDIT_PERMISSIONS,
  crm_individual: 'view',
  crm_legal_entity: 'view',
};

function renderSettings(permissions: ExchangePermissions = EDIT_PERMISSIONS) {
  return render(
    <ExchangePermissionsContext.Provider value={permissions}>
      <CrmSettings />
    </ExchangePermissionsContext.Provider>,
  );
}

function key(value: string) {
  return value.trim().replace(/\s+/g, ' ').toLocaleLowerCase('ru');
}

interface ServerState {
  statuses: CrmStatus[];
  funnels: CrmFunnel[];
  roles?: CrmDirectoryRole[];
  responsibleRole?: number | null;
}

function mockServer(initial: ServerState) {
  const state: Required<ServerState> = {
    statuses: initial.statuses.map((item) => ({ ...item })),
    funnels: initial.funnels.map((item) => ({ ...item, status_ids: [...item.status_ids] })),
    roles: (initial.roles ?? []).map((item) => ({ ...item })),
    responsibleRole: initial.responsibleRole ?? null,
  };
  const calls: { url: string; method: string; body?: unknown }[] = [];
  const handler = mockApi((url, init) => {
    const method = init?.method ?? 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    if (url.endsWith('/api/crm/directory/roles')) return { status: 200, body: state.roles };
    if (url.endsWith('/api/crm/responsible-role')) {
      if (method === 'PUT') {
        const roleId = body?.role_id ?? null;
        if (roleId !== null && (typeof roleId !== 'number' || roleId < 1))
          return { status: 422, body: { detail: 'Выберите роль из списка' } };
        state.responsibleRole = roleId;
        return { status: 200, body: { role_id: state.responsibleRole } };
      }
      return { status: 200, body: { role_id: state.responsibleRole } };
    }
    const statusMatch = /\/api\/crm\/statuses\/(\d+)$/.exec(url);
    if (url.endsWith('/api/crm/statuses')) {
      if (method === 'GET') return { status: 200, body: state.statuses };
      if (method === 'POST') {
        const name = String(body?.name ?? '')
          .trim()
          .replace(/\s+/g, ' ');
        if (!name) return { status: 422, body: { detail: 'Укажите название статуса' } };
        if (state.statuses.some((item) => key(item.name) === key(name)))
          return { status: 409, body: { detail: 'Статус с таким названием уже есть' } };
        const created = { id: Math.max(0, ...state.statuses.map((item) => item.id)) + 1, name };
        state.statuses = [...state.statuses, created];
        return { status: 201, body: created };
      }
    }
    if (statusMatch && method === 'PATCH') {
      const id = Number(statusMatch[1]);
      const name = String(body?.name ?? '')
        .trim()
        .replace(/\s+/g, ' ');
      if (!state.statuses.some((item) => item.id === id))
        return { status: 404, body: { detail: 'Статус не найден' } };
      if (state.statuses.some((item) => item.id !== id && key(item.name) === key(name)))
        return { status: 409, body: { detail: 'Статус с таким названием уже есть' } };
      state.statuses = state.statuses.map((item) => (item.id === id ? { ...item, name } : item));
      return { status: 200, body: state.statuses.find((item) => item.id === id)! };
    }
    if (statusMatch && method === 'DELETE') {
      const id = Number(statusMatch[1]);
      if (state.funnels.some((item) => item.status_ids.includes(id)))
        return { status: 409, body: { detail: 'Статус используется в воронке или карточке' } };
      state.statuses = state.statuses.filter((item) => item.id !== id);
      return { status: 204 };
    }
    const funnelMatch = /\/api\/crm\/funnels\/(\d+)$/.exec(url);
    if (url.endsWith('/api/crm/funnels')) {
      if (method === 'GET') return { status: 200, body: state.funnels };
      if (method === 'POST') {
        const name = String(body?.name ?? '')
          .trim()
          .replace(/\s+/g, ' ');
        const statusIds = Array.isArray(body?.status_ids) ? body.status_ids : [];
        if (!name) return { status: 422, body: { detail: 'Укажите название воронки' } };
        if (!statusIds.length)
          return { status: 422, body: { detail: 'Выберите хотя бы один статус для воронки' } };
        if (state.funnels.some((item) => key(item.name) === key(name)))
          return { status: 409, body: { detail: 'Воронка с таким названием уже есть' } };
        const created = {
          id: Math.max(0, ...state.funnels.map((item) => item.id)) + 1,
          name,
          status_ids: statusIds,
        };
        state.funnels = [...state.funnels, created];
        return { status: 201, body: created };
      }
    }
    if (funnelMatch && method === 'PATCH') {
      const id = Number(funnelMatch[1]);
      const current = state.funnels.find((item) => item.id === id);
      if (!current) return { status: 404, body: { detail: 'Воронка не найдена' } };
      const statusIds = Array.isArray(body?.status_ids) ? body.status_ids : current.status_ids;
      if (!statusIds.length)
        return { status: 422, body: { detail: 'Выберите хотя бы один статус для воронки' } };
      const name = body?.name === undefined ? current.name : String(body.name).trim();
      if (state.funnels.some((item) => item.id !== id && key(item.name) === key(name)))
        return { status: 409, body: { detail: 'Воронка с таким названием уже есть' } };
      const updated = { ...current, name, status_ids: statusIds };
      state.funnels = state.funnels.map((item) => (item.id === id ? updated : item));
      return { status: 200, body: updated };
    }
    if (funnelMatch && method === 'DELETE') {
      const id = Number(funnelMatch[1]);
      state.funnels = state.funnels.filter((item) => item.id !== id);
      return { status: 204 };
    }
    return { status: 404, body: {} };
  });
  return { calls, handler, state };
}

const TWO_STATUSES: CrmStatus[] = [
  { id: 1, name: 'Новый' },
  { id: 2, name: 'В работе' },
];

describe('экран настроек CRM', () => {
  it('показывает загрузку, затем списки статусов и воронок', async () => {
    mockServer({
      statuses: TWO_STATUSES,
      funnels: [{ id: 10, name: 'Основная воронка', status_ids: [1, 2] }],
    });

    renderSettings();

    expect(screen.getByTestId('crm-settings-status')).toHaveTextContent('Загружаем настройки…');
    const statuses = await screen.findByTestId('crm-statuses');
    expect(within(statuses).getByTestId('crm-status-row-1')).toHaveTextContent('Новый');
    expect(within(statuses).getByTestId('crm-status-row-2')).toHaveTextContent('В работе');
    const funnels = screen.getByTestId('crm-funnels');
    expect(within(funnels).getByTestId('crm-funnel-row-10')).toHaveTextContent('Основная воронка');
    expect(within(funnels).getByTestId('crm-funnel-row-10')).toHaveTextContent('Новый');
    expect(within(funnels).getByTestId('crm-funnel-row-10')).toHaveTextContent('В работе');
  });

  it('показывает пустые списки с предложением добавить статус и воронку', async () => {
    mockServer({ statuses: [], funnels: [] });

    renderSettings();

    expect(await screen.findByTestId('crm-statuses-empty')).toHaveTextContent('Статусов пока нет');
    expect(screen.getByTestId('crm-funnels-empty')).toHaveTextContent('Воронок пока нет');
    expect(screen.getByTestId('crm-status-new')).toBeInTheDocument();
    expect(screen.getByTestId('crm-status-add')).toBeInTheDocument();
    expect(screen.getByTestId('crm-funnel-add')).toBeInTheDocument();
  });

  it('показывает ошибку загрузки и повторяет запрос', async () => {
    let statusCalls = 0;
    mockApi((url) => {
      if (url.endsWith('/crm/statuses')) {
        statusCalls += 1;
        return statusCalls === 1 ? { status: 500, body: {} } : { status: 200, body: TWO_STATUSES };
      }
      if (url.endsWith('/crm/funnels')) return { status: 200, body: [] };
      if (url.endsWith('/crm/directory/roles')) return { status: 200, body: [] };
      if (url.endsWith('/crm/responsible-role')) return { status: 200, body: { role_id: null } };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderSettings();

    expect(await screen.findByTestId('crm-settings-error')).toHaveTextContent(
      'Запрос не удался (500)',
    );
    await user.click(screen.getByTestId('crm-settings-retry'));
    expect(await screen.findByTestId('crm-statuses')).toBeInTheDocument();
    expect(statusCalls).toBe(2);
  });

  it('показывает 403 загрузки текстом сервера без кнопки повтора', async () => {
    mockApi(() => ({
      status: 403,
      body: { detail: 'Доступ к разделу «CRM» отключён для вашей должности' },
    }));

    renderSettings();

    expect(await screen.findByTestId('crm-settings-forbidden')).toHaveTextContent(
      'Доступ к разделу «CRM» отключён для вашей должности',
    );
    expect(screen.queryByTestId('crm-settings-retry')).toBeNull();
  });

  it('добавляет, переименовывает и удаляет статусы, перечитывая список', async () => {
    const server = mockServer({
      statuses: TWO_STATUSES,
      funnels: [{ id: 10, name: 'Основная воронка', status_ids: [1, 2] }],
    });
    const user = userEvent.setup();

    renderSettings();
    await screen.findByTestId('crm-statuses');

    await user.type(screen.getByTestId('crm-status-new'), 'Связаться');
    await user.click(screen.getByTestId('crm-status-add'));
    expect(await screen.findByTestId('crm-status-row-3')).toHaveTextContent('Связаться');
    expect(screen.getByTestId('crm-status-new')).toHaveValue('');

    await user.click(screen.getByTestId('crm-status-rename-2'));
    const renameInput = await screen.findByTestId('crm-status-rename-input-2');
    await user.clear(renameInput);
    await user.type(renameInput, 'Перезвонить');
    await user.click(screen.getByTestId('crm-status-rename-2'));
    await waitFor(() =>
      expect(screen.getByTestId('crm-status-row-2')).toHaveTextContent('Перезвонить'),
    );
    const funnelRow = screen.getByTestId('crm-funnel-row-10');
    expect(funnelRow).toHaveTextContent('Перезвонить');

    await user.click(screen.getByTestId('crm-status-delete-3'));
    await waitFor(() => expect(screen.queryByTestId('crm-status-row-3')).toBeNull());

    const statusGets = server.calls.filter(
      (call) => call.method === 'GET' && call.url.endsWith('/crm/statuses'),
    );
    expect(statusGets.length).toBeGreaterThanOrEqual(4);
  });

  it('показывает 409 дублирующего статуса и удаления используемого статуса', async () => {
    mockServer({
      statuses: TWO_STATUSES,
      funnels: [{ id: 10, name: 'Основная воронка', status_ids: [1] }],
    });
    const user = userEvent.setup();

    renderSettings();
    await screen.findByTestId('crm-statuses');

    await user.type(screen.getByTestId('crm-status-new'), 'новый');
    await user.click(screen.getByTestId('crm-status-add'));
    expect(await screen.findByTestId('crm-status-form-error')).toHaveTextContent(
      'Статус с таким названием уже есть',
    );
    expect(screen.getByTestId('crm-status-form-error')).not.toHaveTextContent('Запрос не удался');

    await user.click(screen.getByTestId('crm-status-delete-1'));
    expect(await screen.findByTestId('crm-settings-action-error')).toHaveTextContent(
      'Статус используется в воронке или карточке',
    );
  });

  it('убирает удалённый статус из черновика воронки', async () => {
    const server = mockServer({
      statuses: TWO_STATUSES,
      funnels: [{ id: 10, name: 'Основная воронка', status_ids: [1] }],
    });
    const user = userEvent.setup();

    renderSettings();
    await screen.findByTestId('crm-funnels');

    await user.click(screen.getByTestId('crm-funnel-add'));
    const form = await screen.findByTestId('crm-funnel-form');
    await user.click(within(form).getByTestId('crm-funnel-form-status-1'));
    await user.click(within(form).getByTestId('crm-funnel-form-status-2'));
    expect(within(form).getByTestId('crm-funnel-form-order-up-2')).toBeInTheDocument();

    await user.click(screen.getByTestId('crm-status-delete-2'));
    await waitFor(() => expect(screen.queryByTestId('crm-status-row-2')).toBeNull());

    expect(within(form).queryByTestId('crm-funnel-form-order-up-2')).toBeNull();
    expect(within(form).queryByTestId('crm-funnel-form-order-down-2')).toBeNull();
    expect(within(form).getByTestId('crm-funnel-form-order-up-1')).toBeInTheDocument();

    await user.type(within(form).getByTestId('crm-funnel-form-name'), 'Новая воронка');
    await user.click(within(form).getByTestId('crm-funnel-form-save'));
    await waitFor(() => expect(screen.queryByTestId('crm-funnel-form')).toBeNull());
    const createdCall = server.calls.find((call) => call.method === 'POST');
    expect(createdCall?.body).toEqual({ name: 'Новая воронка', status_ids: [1] });
  });

  it('создаёт и редактирует воронку с порядком этапов и перечитывает список', async () => {
    const server = mockServer({
      statuses: [...TWO_STATUSES, { id: 3, name: 'Договор заключён' }],
      funnels: [{ id: 10, name: 'Основная', status_ids: [2, 1] }],
    });
    const user = userEvent.setup();

    renderSettings();
    await screen.findByTestId('crm-funnels');

    await user.click(screen.getByTestId('crm-funnel-add'));
    const form = await screen.findByTestId('crm-funnel-form');
    await user.type(within(form).getByTestId('crm-funnel-form-name'), 'Новая воронка');
    await user.click(within(form).getByTestId('crm-funnel-form-status-1'));
    await user.click(within(form).getByTestId('crm-funnel-form-status-3'));
    await user.click(within(form).getByTestId('crm-funnel-form-order-up-3'));
    expect(server.calls.some((call) => call.method === 'POST')).toBe(false);
    await user.click(within(form).getByTestId('crm-funnel-form-save'));
    await waitFor(() => expect(screen.queryByTestId('crm-funnel-form')).toBeNull());
    const createdCall = server.calls.find((call) => call.method === 'POST');
    expect(createdCall?.body).toEqual({ name: 'Новая воронка', status_ids: [3, 1] });
    expect(await screen.findByTestId('crm-funnel-row-11')).toHaveTextContent('Новая воронка');

    await user.click(screen.getByTestId('crm-funnel-edit-10'));
    const editForm = await screen.findByTestId('crm-funnel-form');
    expect(within(editForm).getByTestId('crm-funnel-form-name')).toHaveValue('Основная');
    expect(within(editForm).getByTestId('crm-funnel-form-status-2')).toBeChecked();
    await user.clear(within(editForm).getByTestId('crm-funnel-form-name'));
    await user.type(within(editForm).getByTestId('crm-funnel-form-name'), 'Продажи');
    await user.click(within(editForm).getByTestId('crm-funnel-form-order-down-2'));
    await user.click(within(editForm).getByTestId('crm-funnel-form-save'));
    await waitFor(() => expect(screen.queryByTestId('crm-funnel-form')).toBeNull());
    const patchCall = server.calls.find((call) => call.method === 'PATCH');
    expect(patchCall?.body).toEqual({ name: 'Продажи', status_ids: [1, 2] });
    expect(await screen.findByTestId('crm-funnel-name-10')).toHaveTextContent('Продажи');
  });

  it('показывает 422 воронки без статусов и 409 дублирующего названия в форме', async () => {
    mockServer({
      statuses: TWO_STATUSES,
      funnels: [{ id: 10, name: 'Основная воронка', status_ids: [1] }],
    });
    const user = userEvent.setup();

    renderSettings();
    await screen.findByTestId('crm-funnels');

    await user.click(screen.getByTestId('crm-funnel-add'));
    const form = await screen.findByTestId('crm-funnel-form');
    await user.type(within(form).getByTestId('crm-funnel-form-name'), 'Пустая');
    await user.click(within(form).getByTestId('crm-funnel-form-save'));
    expect(await screen.findByTestId('crm-funnel-form-error')).toHaveTextContent(
      'Выберите хотя бы один статус для воронки',
    );

    await user.click(within(form).getByTestId('crm-funnel-form-status-1'));
    await user.clear(within(form).getByTestId('crm-funnel-form-name'));
    await user.type(within(form).getByTestId('crm-funnel-form-name'), 'Основная воронка');
    await user.click(within(form).getByTestId('crm-funnel-form-save'));
    expect(await screen.findByTestId('crm-funnel-form-error')).toHaveTextContent(
      'Воронка с таким названием уже есть',
    );
    expect(screen.getByTestId('crm-funnel-form')).toBeInTheDocument();
  });

  it('удаляет воронку после подтверждения и умеет отменить удаление', async () => {
    const server = mockServer({
      statuses: TWO_STATUSES,
      funnels: [{ id: 10, name: 'Основная воронка', status_ids: [1] }],
    });
    const user = userEvent.setup();

    renderSettings();
    await screen.findByTestId('crm-funnel-row-10');

    await user.click(screen.getByTestId('crm-funnel-delete-10'));
    expect(screen.getByTestId('crm-funnel-delete-confirm')).toBeInTheDocument();
    await user.click(screen.getByTestId('crm-funnel-delete-cancel'));
    expect(screen.queryByTestId('crm-funnel-delete-confirm')).toBeNull();
    expect(server.calls.some((call) => call.method === 'DELETE')).toBe(false);

    await user.click(screen.getByTestId('crm-funnel-delete-10'));
    await user.click(screen.getByTestId('crm-funnel-delete-confirm'));
    await waitFor(() => expect(screen.queryByTestId('crm-funnel-row-10')).toBeNull());
    expect(screen.getByTestId('crm-funnels-empty')).toBeInTheDocument();
  });

  it('сохраняет введённые данные одной секции при сохранении другой', async () => {
    const server = mockServer({ statuses: TWO_STATUSES, funnels: [] });
    const user = userEvent.setup();

    renderSettings();
    await screen.findByTestId('crm-statuses');

    await user.click(screen.getByTestId('crm-funnel-add'));
    await user.type(screen.getByTestId('crm-funnel-form-name'), 'Черновик воронки');
    await user.type(screen.getByTestId('crm-status-new'), 'Новый статус');
    await user.click(screen.getByTestId('crm-status-add'));
    await screen.findByTestId('crm-status-row-3');
    expect(screen.getByTestId('crm-funnel-form-name')).toHaveValue('Черновик воронки');

    await user.click(screen.getByTestId('crm-funnel-form-status-1'));
    await user.click(screen.getByTestId('crm-funnel-form-save'));
    await waitFor(() => expect(screen.queryByTestId('crm-funnel-form')).toBeNull());
    expect(
      server.calls.some((call) => call.method === 'POST' && call.url.endsWith('/funnels')),
    ).toBe(true);
    expect(screen.getByTestId('crm-status-new')).toHaveValue('');
  });

  it('в режиме только просмотра показывает списки без кнопок изменения', async () => {
    mockServer({
      statuses: TWO_STATUSES,
      funnels: [{ id: 10, name: 'Основная воронка', status_ids: [1, 2] }],
      roles: [
        { id: 1, name: 'Менеджер' },
        { id: 2, name: 'Куратор' },
      ],
      responsibleRole: 2,
    });

    renderSettings(VIEW_ONLY);

    expect(await screen.findByTestId('crm-statuses')).toBeInTheDocument();
    expect(screen.getByTestId('crm-funnels')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-status-new')).toBeNull();
    expect(screen.queryByTestId('crm-status-add')).toBeNull();
    expect(screen.queryByTestId('crm-status-rename-1')).toBeNull();
    expect(screen.queryByTestId('crm-status-delete-1')).toBeNull();
    expect(screen.queryByTestId('crm-funnel-add')).toBeNull();
    expect(screen.queryByTestId('crm-funnel-edit-10')).toBeNull();
    expect(screen.queryByTestId('crm-funnel-delete-10')).toBeNull();
    const roleSelect = within(screen.getByTestId('crm-responsible-section')).getByTestId(
      'crm-responsible-role',
    );
    expect(roleSelect).toBeDisabled();
    expect(roleSelect).toHaveValue('2');
    expect(screen.queryByTestId('crm-responsible-role-save')).toBeNull();
    expect(screen.queryByTestId('crm-status-row-1')).toHaveTextContent('Новый');
  });

  it('показывает секцию ответственного, сохраняет роль и не сбрасывает черновики', async () => {
    const server = mockServer({
      statuses: TWO_STATUSES,
      funnels: [],
      roles: [
        { id: 1, name: 'Менеджер' },
        { id: 2, name: 'Куратор' },
      ],
      responsibleRole: 2,
    });
    const user = userEvent.setup();

    renderSettings();

    const section = await screen.findByTestId('crm-responsible-section');
    expect(section).toHaveTextContent('Сотрудники выбранной роли');
    const select = within(section).getByTestId('crm-responsible-role');
    expect(select).toHaveValue('2');
    expect(
      within(section)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Не выбрано', 'Менеджер', 'Куратор']);

    await user.click(screen.getByTestId('crm-funnel-add'));
    await user.type(screen.getByTestId('crm-funnel-form-name'), 'Черновик воронки');
    await user.selectOptions(select, '1');
    await user.click(within(section).getByTestId('crm-responsible-role-save'));

    expect(await screen.findByTestId('crm-responsible-role-saved')).toHaveTextContent(
      'Роль сохранена',
    );
    expect(screen.getByTestId('crm-funnel-form-name')).toHaveValue('Черновик воронки');
    expect(server.state.responsibleRole).toBe(1);
    const put = server.calls.find((call) => call.method === 'PUT');
    expect(put?.url).toContain('/crm/responsible-role');
    expect(put?.body).toEqual({ role_id: 1 });

    await user.selectOptions(select, '2');
    expect(screen.queryByTestId('crm-responsible-role-saved')).toBeNull();
  });

  it('показывает сохранённую удалённую роль в селекте и отправляет её без подмены', async () => {
    const server = mockServer({
      statuses: TWO_STATUSES,
      funnels: [],
      roles: [{ id: 1, name: 'Менеджер' }],
      responsibleRole: 42,
    });
    const user = userEvent.setup();

    renderSettings();

    const section = await screen.findByTestId('crm-responsible-section');
    const select = within(section).getByTestId('crm-responsible-role');
    expect(select).toHaveValue('42');
    expect(select).toHaveDisplayValue('#42 (роль удалена)');

    await user.click(within(section).getByTestId('crm-responsible-role-save'));

    expect(await screen.findByTestId('crm-responsible-role-saved')).toHaveTextContent(
      'Роль сохранена',
    );
    const put = server.calls.find((call) => call.method === 'PUT');
    expect(put?.body).toEqual({ role_id: 42 });
  });

  it('показывает ошибку сохранения роли дословно', async () => {
    mockApi((url, init) => {
      if (url.endsWith('/api/crm/statuses')) return { status: 200, body: TWO_STATUSES };
      if (url.endsWith('/api/crm/funnels')) return { status: 200, body: [] };
      if (url.endsWith('/api/crm/directory/roles'))
        return { status: 200, body: [{ id: 1, name: 'Менеджер' }] };
      if (url.endsWith('/api/crm/responsible-role')) {
        if (init?.method === 'PUT')
          return {
            status: 403,
            body: { detail: 'Нет права на изменение раздела «CRM — физические лица»' },
          };
        return { status: 200, body: { role_id: 1 } };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderSettings();

    const section = await screen.findByTestId('crm-responsible-section');
    await user.click(within(section).getByTestId('crm-responsible-role-save'));

    expect(await screen.findByTestId('crm-responsible-role-error')).toHaveTextContent(
      'Нет права на изменение раздела «CRM — физические лица»',
    );
    expect(screen.queryByTestId('crm-responsible-role-saved')).toBeNull();
  });

  it('показывает общую ошибку загрузки, если не загрузились роли, и повторяет запрос', async () => {
    let roleCalls = 0;
    mockApi((url) => {
      if (url.endsWith('/api/crm/statuses')) return { status: 200, body: TWO_STATUSES };
      if (url.endsWith('/api/crm/funnels')) return { status: 200, body: [] };
      if (url.endsWith('/api/crm/responsible-role'))
        return { status: 200, body: { role_id: null } };
      if (url.endsWith('/api/crm/directory/roles')) {
        roleCalls += 1;
        return roleCalls === 1
          ? { status: 500, body: {} }
          : {
              status: 200,
              body: [{ id: 1, name: 'Менеджер' }],
            };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderSettings();

    expect(await screen.findByTestId('crm-settings-error')).toHaveTextContent(
      'Запрос не удался (500)',
    );
    await user.click(screen.getByTestId('crm-settings-retry'));
    expect(await screen.findByTestId('crm-responsible-section')).toBeInTheDocument();
    expect(roleCalls).toBe(2);
  });
});
