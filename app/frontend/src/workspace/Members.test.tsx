import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '../api/client';
import type { OrganizationMember } from '../api/client';
import { mockFetch, type MockResponse } from '../test/mockFetch';
import { renderApp } from '../test/renderApp';

const EDIT_PERMISSIONS = {
  overview: 'edit',
  dormitories: 'edit',
  table_settings: 'edit',
  export: 'edit',
  report_structure: 'edit',
  hostels: 'edit',
  personnel: 'edit',
  personnel_card: 'edit',
  import: 'edit',
  documents: 'edit',
  statistics: 'edit',
  crm_individual: 'edit',
  crm_legal_entity: 'edit',
  shop: 'edit',
  organization: 'edit',
  members: 'edit',
  profile: 'edit',
};

const USER = {
  email: 'owner@example.com',
  full_name: 'Иванов Иван Иванович',
  created_at: '2026-01-01T00:00:00Z',
  is_active: true,
  role: 'owner',
  role_name: 'Владелец',
  only_own_dormitories: false,
  permissions: EDIT_PERMISSIONS,
};

const SESSION: MockResponse = { status: 200, body: USER };

/** Администратор: тот же экран, но управление ролями и приглашение доступны. */
const ADMIN_SESSION: MockResponse = {
  status: 200,
  body: { ...USER, email: 'admin@example.com', role: 'admin', role_name: 'Администратор' },
};

/** Менеджер: роли только текстом, формы приглашения нет. */
const MANAGER_SESSION: MockResponse = {
  status: 200,
  body: {
    ...USER,
    email: 'manager@example.com',
    role: 'manager',
    role_name: 'Менеджер',
    permissions: { ...EDIT_PERMISSIONS, members: 'view' },
  },
};

const ROLE_OPTIONS = [
  { id: 2, name: 'Администратор', description: null },
  { id: 3, name: 'Менеджер', description: null },
  { id: 5, name: 'Комендант', description: null },
];

/**
 * Идущий пробный период с заданным пределом: сервер вернул число мест, и экран
 * обязан напечатать именно его.
 */
const TRIAL_ACTIVE: MockResponse = {
  status: 200,
  body: {
    ends_at: '2026-11-01T00:00:00Z',
    days_left: 12,
    is_active: true,
    locked: false,
    member_limit: 3,
  },
};

/**
 * Идущий пробный период без предела (`TRIAL_MEMBER_LIMIT` на сервере не задан):
 * `member_limit: null` — подсказки о пределе на экране быть не должно.
 */
const TRIAL_NO_LIMIT: MockResponse = {
  status: 200,
  body: {
    ends_at: '2026-11-01T00:00:00Z',
    days_left: 12,
    is_active: true,
    locked: false,
    member_limit: null,
  },
};

const MEMBER_LIMIT_DETAIL = 'Достигнут предел мест (3). Перейдите на тариф «Рост»';

/** Подписки нет: пробный период или закрытый кабинет — предел берётся из `/api/trial`. */
const EMPTY_SUBSCRIPTION = {
  tariff: null,
  ends_at: null,
  days_left: 0,
  is_expiring: false,
  next: null,
  member_limit: null,
  extra_seats: 0,
};

/** Тариф яруса «Рост»: пятнадцать мест, срок ещё идёт. */
const GROWTH_TARIFF = {
  id: 21,
  name: 'Рост',
  description: 'Все разделы, расширенная отчётность и статистика',
  amount: '9900.00',
  currency: 'RUB',
  period: 'month',
  unit_label: null,
  position: 21,
  max_members: 15,
  tooltip: null,
  group_code: 'growth',
  price_label: '9 900 ₽ в месяц',
};

/**
 * Подписка с действующим тарифом: предел мест считает сервер и отдаёт готовым
 * (`member_limit` = `max_members` тарифа + `extra_seats`), поэтому фикстура
 * повторяет ответ `GET /api/tariffs/current`, а не собирает предел сама.
 */
function subscriptionWith(maxMembers: number | null, extraSeats = 0): MockResponse {
  return {
    status: 200,
    body: {
      tariff: { ...GROWTH_TARIFF, max_members: maxMembers },
      ends_at: '2026-11-02T12:00:00Z',
      days_left: 12,
      is_expiring: true,
      next: null,
      member_limit: maxMembers === null ? null : maxMembers + extraSeats,
      extra_seats: extraSeats,
    },
  };
}

const OWNER: OrganizationMember = {
  id: 1,
  email: 'owner@example.com',
  full_name: 'Иванов Иван Иванович',
  role_id: 1,
  role_name: 'Владелец',
  role: 'owner',
  is_active: true,
  is_deactivated: false,
  deactivated_at: null,
  created_at: '2026-10-01T00:00:00Z',
};

const INVITED: OrganizationMember = {
  id: 2,
  email: 'novyi@example.com',
  full_name: 'Петров Пётр',
  role_id: 5,
  role_name: 'Комендант',
  role: 'Комендант',
  is_active: false,
  is_deactivated: false,
  deactivated_at: null,
  created_at: '2026-10-02T00:00:00Z',
};

const ADMIN_MEMBER: OrganizationMember = {
  id: 3,
  email: 'admin@example.com',
  full_name: 'Сидорова Анна',
  role_id: 2,
  role_name: 'Администратор',
  role: 'admin',
  is_active: true,
  is_deactivated: false,
  deactivated_at: null,
  created_at: '2026-10-03T00:00:00Z',
};

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/**
 * `SessionProvider` при монтировании сам ходит в `/api/me`, а `SubscriptionProvider`
 * — в `/api/tariffs/current`, поэтому заглушка отвечает на все маршруты экрана:
 * профиль, пробный период, подписку, список участников и приглашение.
 */
function mountMembers(
  membersResponse: MockResponse,
  extra?: (url: string, init?: RequestInit) => MockResponse | null,
  trial: MockResponse = TRIAL_ACTIVE,
  subscription: MockResponse = { status: 200, body: EMPTY_SUBSCRIPTION },
  session: MockResponse = SESSION,
): ReturnType<typeof vi.fn> {
  return mockFetch((url, init) => {
    if (url.endsWith('/api/me')) return session;
    if (url.endsWith('/api/trial')) return trial;
    if (url.endsWith('/api/tariffs/current')) return subscription;
    if (url.endsWith('/api/organization/role-options')) {
      return extra?.(url, init) ?? { status: 200, body: ROLE_OPTIONS };
    }
    if (url.endsWith('/api/organization/invitations')) {
      return extra?.(url, init) ?? { status: 201, body: INVITED };
    }
    if (init?.method === 'PATCH' && url.includes('/api/organization/members/')) {
      return extra?.(url, init) ?? { status: 200, body: INVITED };
    }
    if (init?.method === 'POST' && url.endsWith('/invitation/resend')) {
      return extra?.(url, init) ?? { status: 200, body: INVITED };
    }
    if (init?.method === 'POST' && /\/(deactivate|activate)$/.test(url)) {
      return extra?.(url, init) ?? { status: 404, body: { detail: 'Не найдено' } };
    }
    if (url.endsWith('/api/organization/members')) {
      return extra?.(url, init) ?? membersResponse;
    }
    if (url.endsWith('/api/organization/members/presence')) {
      return extra?.(url, init) ?? { status: 200, body: { online_member_ids: [] } };
    }
    return { status: 404, body: { detail: 'Не найдено' } };
  });
}

function rows(): HTMLElement[] {
  return screen.getAllByTestId('member-row');
}

function rowFor(email: string): HTMLElement {
  const found = rows().find((row) => within(row).queryByText(email) !== null);
  if (!found) throw new Error(`нет строки с ${email}`);
  return found;
}

describe('экран сотрудников', () => {
  it('показывает участников организации с ролями словами и статусами', async () => {
    mountMembers({ status: 200, body: [OWNER, INVITED] });
    renderApp('/cabinet/organization/members');

    expect(await screen.findByTestId('members-table')).toBeInTheDocument();
    await waitFor(() => expect(rows()).toHaveLength(2));

    const ownerRow = rowFor(OWNER.email);
    expect(within(ownerRow).getByTestId('member-name')).toHaveTextContent('Иванов Иван Иванович');
    expect(within(ownerRow).getByTestId('member-role')).toHaveTextContent('Владелец');
    expect(within(ownerRow).getByTestId('member-status')).toHaveTextContent('Активирован');

    const invitedRow = rowFor(INVITED.email);
    expect(within(invitedRow).getByTestId('member-role')).toHaveTextContent('Комендант');
    expect(within(invitedRow).getByTestId('member-status')).toHaveTextContent(
      'Приглашение отправлено',
    );
    expect(screen.getByTestId('members-count')).toHaveTextContent('2');
  });

  it('показывает роль менеджера словами', async () => {
    mountMembers({
      status: 200,
      body: [{ ...INVITED, role_id: 3, role_name: 'Менеджер', role: 'manager' }],
    });
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(screen.getByTestId('member-role')).toHaveTextContent('Менеджер');
  });

  it('обновляет индикаторы по отдельному запросу на видимой странице и сразу после возврата', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    let visibility: DocumentVisibilityState = 'visible';
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
    let online = OWNER.id;
    const activeMember = { ...INVITED, is_active: true };
    const fetchMock = mountMembers({ status: 200, body: [OWNER, activeMember] }, (url) =>
      url.endsWith('/presence') ? { status: 200, body: { online_member_ids: [online] } } : null,
    );
    const requests = (path: string): number =>
      fetchMock.mock.calls.filter(([url]) => String(url).endsWith(path)).length;
    const page = renderApp('/cabinet/organization/members');

    await screen.findByTestId('members-table');
    const ownerName = within(within(rowFor(OWNER.email)).getByTestId('member-name'));
    const memberName = within(within(rowFor(activeMember.email)).getByTestId('member-name'));
    expect(await ownerName.findByRole('img', { name: 'Онлайн' })).toHaveAttribute(
      'data-presence',
      'online',
    );
    expect(memberName.getByRole('img', { name: 'Офлайн' })).toHaveAttribute(
      'data-presence',
      'offline',
    );
    expect(within(rowFor(activeMember.email)).getByTestId('member-status')).toHaveTextContent(
      'Активирован',
    );
    expect(requests('/api/organization/members/presence')).toBe(1);

    online = activeMember.id;
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(await memberName.findByRole('img', { name: 'Онлайн' })).toBeVisible();
    expect(ownerName.getByRole('img', { name: 'Офлайн' })).toBeVisible();
    expect(requests('/api/organization/members/presence')).toBe(2);

    visibility = 'hidden';
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    online = OWNER.id;
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(requests('/api/organization/members/presence')).toBe(2);

    visibility = 'visible';
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    expect(await ownerName.findByRole('img', { name: 'Онлайн' })).toBeVisible();
    expect(requests('/api/organization/members/presence')).toBe(3);
    expect(requests('/api/organization/members')).toBe(1);

    page.unmount();
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(requests('/api/organization/members/presence')).toBe(3);
  });

  it('отправляет приглашение с выбранной ролью и добавляет сотрудника в список', async () => {
    const fetchMock = mountMembers({ status: 200, body: [OWNER] });
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await user.type(await screen.findByTestId('invite-email'), 'novyi@example.com');
    await user.type(screen.getByTestId('invite-full-name'), 'Петров Пётр');
    await user.selectOptions(screen.getByTestId('member-invite-role'), '5');
    await user.click(screen.getByTestId('member-invite-submit'));

    expect(await screen.findByTestId('invite-success')).toHaveTextContent('Приглашение отправлено');
    await waitFor(() => expect(rows()).toHaveLength(2));

    const post = fetchMock.mock.calls.find(
      ([url, init]) =>
        String(url).endsWith('/api/organization/invitations') && init?.method === 'POST',
    );
    expect(post).toBeDefined();
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      email: 'novyi@example.com',
      full_name: 'Петров Пётр',
      role_id: 5,
    });

    const invitedRow = rowFor(INVITED.email);
    expect(within(invitedRow).getByTestId('member-status')).toHaveTextContent(
      'Приглашение отправлено',
    );
    // Поля очищаются после успеха: следующее приглашение вводится с нуля.
    expect(screen.getByTestId('invite-email')).toHaveValue('');
    expect(screen.getByTestId('invite-full-name')).toHaveValue('');
  });

  it('по умолчанию предлагает роль менеджера', async () => {
    mountMembers({ status: 200, body: [OWNER] });
    renderApp('/cabinet/organization/members');

    expect(await screen.findByTestId('member-invite-role')).toHaveValue('3');
  });

  it('показывает текст 409 от сервера и возвращает фокус в поле email', async () => {
    mountMembers({ status: 200, body: [OWNER] }, (_url, init) =>
      init?.method === 'POST'
        ? { status: 409, body: { detail: 'Пользователь с таким email уже зарегистрирован' } }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await user.type(await screen.findByTestId('invite-email'), 'zanyat@example.com');
    await user.type(screen.getByTestId('invite-full-name'), 'Занятый Адрес');
    await user.click(screen.getByTestId('member-invite-submit'));

    expect(await screen.findByTestId('invite-error')).toHaveTextContent(
      'Пользователь с таким email уже зарегистрирован',
    );
    expect(screen.queryByTestId('invite-success')).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('invite-email')).toHaveFocus());
  });

  it('показывает 422 FastAPI так, как его отдаёт сервер, — списком detail', async () => {
    mountMembers({ status: 200, body: [OWNER] }, (_url, init) =>
      init?.method === 'POST'
        ? {
            status: 422,
            body: {
              detail: [
                {
                  type: 'value_error',
                  loc: ['body', 'full_name'],
                  msg: 'Value error, ФИО не может быть пустым',
                  input: '   ',
                },
              ],
            },
          }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await user.type(await screen.findByTestId('invite-email'), 'novyi@example.com');
    await user.type(screen.getByTestId('invite-full-name'), '   ');
    await user.click(screen.getByTestId('member-invite-submit'));

    const error = await screen.findByTestId('invite-error');
    expect(error).toHaveTextContent('full_name: ФИО не может быть пустым');
    expect(error).not.toHaveTextContent('Запрос не удался');
    await waitFor(() => expect(screen.getByTestId('invite-full-name')).toHaveFocus());
  });

  it('показывает 422 на пустой email текстом валидатора', async () => {
    mountMembers({ status: 200, body: [OWNER] }, (_url, init) =>
      init?.method === 'POST'
        ? {
            status: 422,
            body: {
              detail: [
                {
                  type: 'value_error',
                  loc: ['body', 'email'],
                  msg: 'value is not a valid email address',
                  input: '',
                },
              ],
            },
          }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await screen.findByTestId('invite-email');
    await user.type(screen.getByTestId('invite-full-name'), 'Петров Пётр');
    await user.click(screen.getByTestId('member-invite-submit'));

    expect(await screen.findByTestId('invite-error')).toHaveTextContent(
      'email: value is not a valid email address',
    );
  });

  it('вместо формы выводит сообщение, если пользователь не привязан к организации', async () => {
    mountMembers({ status: 404, body: { detail: 'Организация не найдена' } });
    renderApp('/cabinet/organization/members');

    expect(await screen.findByTestId('members-not-linked')).toHaveTextContent(
      'Организация не привязана',
    );
    expect(screen.queryByTestId('member-invite-submit')).not.toBeInTheDocument();
    expect(screen.queryByTestId('members-table')).not.toBeInTheDocument();
  });

  it('даёт повторить загрузку после сбоя', async () => {
    let gets = 0;
    mountMembers({ status: 200, body: [OWNER] }, (_url, init) => {
      if (init?.method === 'POST') return null;
      gets += 1;
      return gets === 1 ? { status: 500, body: { detail: 'Сбой' } } : null;
    });
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    expect(await screen.findByTestId('members-error')).toHaveTextContent(
      'Не удалось загрузить список сотрудников',
    );
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    await waitFor(() => expect(rows()).toHaveLength(1));
  });

  it('отправляет форму один раз, пока идёт запрос', async () => {
    let resolveInvite!: (value: OrganizationMember) => void;
    const fetchMock = mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return SESSION;
      if (init?.method === 'POST' && url.endsWith('/api/organization/invitations')) {
        throw new Error('перехвачено spy');
      }
      return { status: 200, body: [OWNER] };
    });
    const invite = vi.spyOn(api, 'inviteMember').mockImplementation(
      () =>
        new Promise<OrganizationMember>((done) => {
          resolveInvite = done;
        }),
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await user.type(await screen.findByTestId('invite-email'), 'novyi@example.com');
    await user.type(screen.getByTestId('invite-full-name'), 'Петров Пётр');
    await user.click(screen.getByTestId('member-invite-submit'));
    await waitFor(() => expect(screen.getByTestId('member-invite-submit')).toBeDisabled());
    await user.click(screen.getByTestId('member-invite-submit'));

    expect(invite).toHaveBeenCalledTimes(1);
    expect(
      fetchMock.mock.calls.filter(
        ([url, init]) =>
          init?.method === 'POST' && String(url).endsWith('/api/organization/invitations'),
      ),
    ).toHaveLength(0);

    resolveInvite({ ...INVITED, email: 'novyi@example.com' });
    expect(await screen.findByTestId('invite-success')).toBeInTheDocument();
  });
});

describe('предел мест в организации', () => {
  it('печатает число мест из ответа /api/trial', async () => {
    mountMembers({ status: 200, body: [OWNER] });
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');
    expect(hint).toHaveTextContent('На пробном периоде — не больше 3 сотрудников');
  });

  it('берёт пробный предел из ответа, а не из своей константы', async () => {
    mountMembers({ status: 200, body: [OWNER] }, undefined, {
      status: 200,
      body: {
        ends_at: '2026-11-01T00:00:00Z',
        days_left: 12,
        is_active: true,
        locked: false,
        member_limit: 7,
      },
    });
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');
    expect(hint).toHaveTextContent('не больше 7 сотрудников');
    expect(hint).not.toHaveTextContent('не больше 3 сотрудников');
  });

  it('без предела не рисует подсказку и не мешает приглашать', async () => {
    const fetchMock = mountMembers({ status: 200, body: [OWNER] }, undefined, TRIAL_NO_LIMIT);
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    expect(await screen.findByTestId('members-table')).toBeInTheDocument();
    // `member_limit: null` — предела нет: элемента подсказки не существует вовсе.
    expect(screen.queryByTestId('members-seat-limit')).not.toBeInTheDocument();

    const submit = screen.getByTestId('member-invite-submit');
    expect(submit).toBeEnabled();
    await user.type(screen.getByTestId('invite-email'), 'chetvertyi@example.com');
    await user.type(screen.getByTestId('invite-full-name'), 'Петров Пётр');
    await user.click(submit);

    // Четвёртое приглашение на пробном периоде проходит: отказ приходит только
    // с заданного предела, а здесь он не задан.
    expect(await screen.findByTestId('invite-success')).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith('/api/organization/invitations') && init?.method === 'POST',
      ),
    ).toBeDefined();
    expect(screen.queryByTestId('invite-error')).not.toBeInTheDocument();
  });

  it('не показывает подсказку, когда пробный период не идёт', async () => {
    mountMembers({ status: 200, body: [OWNER] }, undefined, {
      status: 200,
      body: { ends_at: null, days_left: 0, is_active: false, locked: false, member_limit: 3 },
    });
    renderApp('/cabinet/organization/members');

    expect(await screen.findByTestId('members-table')).toBeInTheDocument();
    expect(screen.queryByTestId('members-seat-limit')).not.toBeInTheDocument();
  });

  it('показывает 409 по пределу мест текстом сервера и помечает его заголовком', async () => {
    mountMembers({ status: 200, body: [OWNER] }, (_url, init) =>
      init?.method === 'POST'
        ? {
            status: 409,
            body: { detail: MEMBER_LIMIT_DETAIL },
            headers: { 'X-Member-Limit': 'seats' },
          }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await user.type(await screen.findByTestId('invite-email'), 'chetvertyi@example.com');
    await user.type(screen.getByTestId('invite-full-name'), 'Петров Пётр');
    await user.click(screen.getByTestId('member-invite-submit'));

    const error = await screen.findByTestId('invite-error');
    expect(error).toHaveTextContent(MEMBER_LIMIT_DETAIL);
    // Признак отказа по местам: без него это был бы обычный 409 по занятому адресу.
    expect(error).toHaveAttribute('data-member-limit', '3');
    expect(screen.queryByTestId('invite-success')).not.toBeInTheDocument();
  });

  it('отличает конфликт по email от отказа по лимиту', async () => {
    mountMembers({ status: 200, body: [OWNER] }, (_url, init) =>
      init?.method === 'POST'
        ? { status: 409, body: { detail: 'Пользователь с таким email уже зарегистрирован' } }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await user.type(await screen.findByTestId('invite-email'), 'zanyat@example.com');
    await user.type(screen.getByTestId('invite-full-name'), 'Занятый Адрес');
    await user.click(screen.getByTestId('member-invite-submit'));

    const error = await screen.findByTestId('invite-error');
    expect(error).toHaveTextContent('Пользователь с таким email уже зарегистрирован');
    expect(error).not.toHaveAttribute('data-member-limit');
  });

  it('берёт предел из действующего тарифа, а не из пробного периода', async () => {
    mountMembers({ status: 200, body: [OWNER] }, undefined, TRIAL_ACTIVE, subscriptionWith(15));
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');

    expect(hint).toHaveAttribute('data-limit', '15');
    expect(hint).toHaveTextContent('Тариф допускает до 15 сотрудников');
    // Владелец места не занимает: сервер считает сотрудников без него.
    expect(hint).toHaveTextContent('Занято 0 из 15');
    // Пробный предел рядом не показывается: он больше не определяет доступ.
    expect(screen.queryByText(/На пробном периоде/)).not.toBeInTheDocument();
  });

  it('считает места по сотрудникам, а не по владельцу', async () => {
    mountMembers(
      { status: 200, body: [OWNER, INVITED, { ...INVITED, id: 3, email: 'vtoroi@example.com' }] },
      undefined,
      TRIAL_ACTIVE,
      subscriptionWith(5),
    );
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');

    // В списке три человека, но мест занято два: владелец в `max_members` не входит.
    expect(hint).toHaveTextContent('Занято 2 из 5');
    expect(hint).not.toHaveTextContent('Занято 3 из 5');
    expect(hint).not.toHaveTextContent('Сотрудники, приглашённые раньше');
  });

  it('на заполненных местах говорит, что приглашённые раньше продолжают работать', async () => {
    mountMembers(
      { status: 200, body: [OWNER, INVITED] },
      undefined,
      TRIAL_ACTIVE,
      subscriptionWith(1),
    );
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');

    expect(hint).toHaveTextContent('Занято 1 из 1');
    expect(hint).toHaveTextContent('Сотрудники, приглашённые раньше, продолжают работать');
  });

  it('не объявляет места занятыми, пока свободное место есть', async () => {
    // Пятнадцать мест, владелец и один приглашённый: счёт по списку сказал бы
    // «2 из 15» и напугал бы раньше времени, а сервер приглашение разрешит.
    mountMembers(
      { status: 200, body: [OWNER, INVITED] },
      undefined,
      TRIAL_ACTIVE,
      subscriptionWith(15),
    );
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');

    expect(hint).toHaveTextContent('Занято 1 из 15');
    expect(hint).not.toHaveTextContent('Сотрудники, приглашённые раньше');
  });

  it('не ограничивает места у тарифа без предела', async () => {
    mountMembers({ status: 200, body: [OWNER] }, undefined, TRIAL_ACTIVE, subscriptionWith(null));
    renderApp('/cabinet/organization/members');

    expect(await screen.findByTestId('members-table')).toBeInTheDocument();
    expect(screen.queryByTestId('members-seat-limit')).not.toBeInTheDocument();
  });

  it('показывает отказ тарифа по местам дословно и с его пределом', async () => {
    mountMembers(
      { status: 200, body: [OWNER] },
      (_url, init) =>
        init?.method === 'POST'
          ? {
              status: 409,
              body: { detail: 'Достигнут предел мест (1). Перейдите на тариф «Рост»' },
              headers: { 'X-Member-Limit': 'seats' },
            }
          : null,
      TRIAL_ACTIVE,
      subscriptionWith(1),
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await user.type(await screen.findByTestId('invite-email'), 'lishnii@example.com');
    await user.type(screen.getByTestId('invite-full-name'), 'Лишний Пётр');
    await user.click(screen.getByTestId('member-invite-submit'));

    const error = await screen.findByTestId('invite-error');
    expect(error).toHaveTextContent('Достигнут предел мест (1). Перейдите на тариф «Рост»');
    expect(error).toHaveAttribute('data-member-limit', '1');
  });

  it('берёт предел из member_limit сервера, а не из max_members тарифа', async () => {
    // Тариф «Рост» — 15 мест, докуплено ещё 3: сервер отдаёт предел 18 готовым.
    // Экран, сложивший числа сам или взявший `max_members`, напечатал бы 15.
    mountMembers({ status: 200, body: [OWNER] }, undefined, TRIAL_ACTIVE, subscriptionWith(15, 3));
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');

    expect(hint).toHaveAttribute('data-limit', '18');
    expect(hint).toHaveTextContent('Тариф допускает до 18 сотрудников');
    expect(hint).toHaveTextContent('Занято 0 из 18');
    expect(hint).toHaveTextContent('15 по тарифу + 3 докуплено');
  });

  it('при докупленных местах считает занятые места от нового предела', async () => {
    mountMembers(
      { status: 200, body: [OWNER, INVITED] },
      undefined,
      TRIAL_ACTIVE,
      subscriptionWith(15, 3),
    );
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');

    expect(hint).toHaveAttribute('data-extra-seats', '3');
    expect(hint).toHaveTextContent('Занято 1 из 18');
    // Предел не исчерпан: предупреждения о «приглашённых раньше» быть не должно.
    expect(hint).not.toHaveTextContent('Сотрудники, приглашённые раньше');
  });

  it('без докупленных мест оставляет прежний текст и не печатает разбивку', async () => {
    mountMembers({ status: 200, body: [OWNER] }, undefined, TRIAL_ACTIVE, subscriptionWith(15));
    renderApp('/cabinet/organization/members');

    const hint = await screen.findByTestId('members-seat-limit');

    expect(hint).toHaveAttribute('data-limit', '15');
    expect(hint).not.toHaveAttribute('data-extra-seats');
    expect(hint).toHaveTextContent('Тариф допускает до 15 сотрудников. Занято 0 из 15.');
    expect(hint).not.toHaveTextContent('докуплено');
  });
});

describe('смена роли сотрудника', () => {
  it('даёт администратору «Изменить роль» только у доступных строк', async () => {
    mountMembers(
      { status: 200, body: [OWNER, ADMIN_MEMBER, INVITED] },
      undefined,
      TRIAL_ACTIVE,
      { status: 200, body: EMPTY_SUBSCRIPTION },
      ADMIN_SESSION,
    );
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(3));
    // Владелец и собственная строка администратора — только текст.
    expect(within(rowFor(OWNER.email)).queryByTestId('member-role-edit')).not.toBeInTheDocument();
    expect(
      within(rowFor(ADMIN_MEMBER.email)).queryByTestId('member-role-edit'),
    ).not.toBeInTheDocument();
    expect(within(rowFor(INVITED.email)).getByTestId('member-role-edit')).toBeInTheDocument();
  });

  it('сохраняет новую роль, показывает плашку и обновляет строку', async () => {
    const fetchMock = mountMembers({ status: 200, body: [OWNER, INVITED] }, (_url, init) =>
      init?.method === 'PATCH'
        ? {
            status: 200,
            body: { ...INVITED, role_id: 3, role_name: 'Менеджер', role: 'manager' },
          }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-role-edit'));
    await user.selectOptions(screen.getByTestId('member-role-select-2'), '3');
    await user.click(screen.getByTestId('member-role-save'));

    expect(await screen.findByTestId('member-role-success')).toHaveTextContent(
      'Роль сохранена: Петров Пётр — Менеджер.',
    );
    expect(within(rowFor(INVITED.email)).getByTestId('member-role')).toHaveTextContent('Менеджер');
    expect(screen.queryByTestId('member-role-select-2')).not.toBeInTheDocument();

    const patch = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(patch).toBeDefined();
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ role_id: 3 });
  });

  it('держит одну строку в правке и не трогает остальные', async () => {
    mountMembers({
      status: 200,
      body: [OWNER, INVITED, { ...INVITED, id: 4, email: 'vtoroi@example.com' }],
    });
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(3));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-role-edit'));

    expect(document.querySelectorAll('[data-testid^="member-role-select-"]')).toHaveLength(1);
    // Соседние строки остались в режиме просмотра.
    expect(within(rowFor('vtoroi@example.com')).getByTestId('member-role')).toBeInTheDocument();
  });

  it('не открывает соседнюю строку, пока идёт сохранение', async () => {
    const fetchMock = mountMembers({
      status: 200,
      body: [OWNER, INVITED, { ...INVITED, id: 4, email: 'vtoroi@example.com' }],
    });
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(3));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-role-edit'));
    await user.selectOptions(screen.getByTestId('member-role-select-2'), '3');

    // PATCH не отвечает, пока тест сам не отпустит сохранение.
    let releasePatch: (() => void) | undefined;
    const pendingPatch = new Promise<void>((resolve) => {
      releasePatch = resolve;
    });
    const originalFetch = global.fetch;
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === 'PATCH') {
        await pendingPatch;
        return new Response(
          JSON.stringify({
            ...INVITED,
            role_id: 3,
            role_name: 'Менеджер',
            role: 'manager',
          }),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          },
        );
      }
      return originalFetch(input, init);
    });

    await user.click(screen.getByTestId('member-role-save'));
    await waitFor(() =>
      expect(screen.getByTestId('member-role-save')).toHaveAttribute('aria-busy', 'true'),
    );

    // Пока сохранение не ответило, соседняя строка в правку не открывается.
    await user.click(within(rowFor('vtoroi@example.com')).getByTestId('member-role-edit'));
    expect(document.querySelectorAll('[data-testid^="member-role-select-"]')).toHaveLength(1);
    expect(within(rowFor(INVITED.email)).getByTestId('member-role-select-2')).toBeInTheDocument();

    releasePatch?.();
    await waitFor(() =>
      expect(screen.queryByTestId('member-role-select-2')).not.toBeInTheDocument(),
    );
    expect(screen.getByTestId('member-role-success')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalled();
  });

  it('открывает редактор на актуальной роли для устаревшего member', async () => {
    // `member` — устаревшая роль из `CHECK` модели, в `select` её нет. Редактор
    // должен открыться на роли по умолчанию, иначе строку нельзя будет исправить:
    // `draftRole === member.role` заблокировал бы «Сохранить».
    mountMembers({
      status: 200,
      body: [OWNER, { ...INVITED, role_id: null, role_name: 'Сотрудник', role: 'member' }],
    });
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-role-edit'));

    expect(screen.getByTestId('member-role-select-2')).toHaveValue('3');
    expect(screen.getByTestId('member-role-save')).toBeEnabled();
  });

  it('не даёт сохранять ту же роль', async () => {
    mountMembers({ status: 200, body: [OWNER, INVITED] });
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-role-edit'));

    // Текущая роль — комендант: редактор открылся на ней, сохранять нечего.
    expect(screen.getByTestId('member-role-select-2')).toHaveValue('5');
    expect(screen.getByTestId('member-role-save')).toBeDisabled();
  });

  it('по «Отмене» возвращает прежнюю роль и не шлёт запрос', async () => {
    const fetchMock = mountMembers({ status: 200, body: [OWNER, INVITED] });
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-role-edit'));
    await user.selectOptions(screen.getByTestId('member-role-select-2'), '3');
    await user.click(screen.getByTestId('member-role-cancel'));

    expect(screen.queryByTestId('member-role-select-2')).not.toBeInTheDocument();
    expect(within(rowFor(INVITED.email)).getByTestId('member-role')).toHaveTextContent('Комендант');
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(0);
  });

  it('оставляет режим открытым и печатает текст 403 дословно', async () => {
    mountMembers({ status: 200, body: [OWNER, INVITED] }, (_url, init) =>
      init?.method === 'PATCH'
        ? { status: 403, body: { detail: 'Роль владельца изменить нельзя' } }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-role-edit'));
    await user.selectOptions(screen.getByTestId('member-role-select-2'), '3');
    await user.click(screen.getByTestId('member-role-save'));

    expect(await screen.findByTestId('member-role-error')).toHaveTextContent(
      'Роль владельца изменить нельзя',
    );
    // Режим не закрылся: пользователь может повторить или отменить.
    expect(screen.getByTestId('member-role-select-2')).toBeInTheDocument();
    expect(screen.queryByTestId('member-role-success')).not.toBeInTheDocument();
  });

  it('на 401 печатает текст про завершённую сессию', async () => {
    mountMembers({ status: 200, body: [OWNER, INVITED] }, (_url, init) =>
      init?.method === 'PATCH' ? { status: 401, body: { detail: 'Требуется авторизация' } } : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-role-edit'));
    await user.selectOptions(screen.getByTestId('member-role-select-2'), '3');
    await user.click(screen.getByTestId('member-role-save'));

    expect(await screen.findByTestId('member-role-error')).toHaveTextContent(
      'Сессия завершилась. Войдите в аккаунт снова.',
    );
  });

  it('менеджеру показывает роли текстом и прячет форму приглашения', async () => {
    mountMembers(
      { status: 200, body: [OWNER, INVITED] },
      undefined,
      TRIAL_ACTIVE,
      { status: 200, body: EMPTY_SUBSCRIPTION },
      MANAGER_SESSION,
    );
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(screen.queryByTestId('member-role-edit')).not.toBeInTheDocument();
    expect(screen.queryByTestId('invite-card')).not.toBeInTheDocument();
    expect(screen.queryByTestId('invite-email')).not.toBeInTheDocument();
    expect(screen.getByTestId('invite-forbidden')).toHaveTextContent(
      'Приглашать сотрудников может участник с правом изменения раздела «Сотрудники».',
    );
  });
});

describe('повторная отправка приглашения', () => {
  it('показывает кнопку только у неактивной строки владельцу и администратору', async () => {
    mountMembers({ status: 200, body: [OWNER, INVITED] });
    const ownerPage = renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(within(rowFor(INVITED.email)).getByTestId('member-resend-invite')).toHaveTextContent(
      'Отправить ещё раз',
    );
    expect(
      within(rowFor(OWNER.email)).queryByTestId('member-resend-invite'),
    ).not.toBeInTheDocument();
    ownerPage.unmount();

    mountMembers(
      { status: 200, body: [OWNER, ADMIN_MEMBER, INVITED] },
      undefined,
      TRIAL_ACTIVE,
      { status: 200, body: EMPTY_SUBSCRIPTION },
      ADMIN_SESSION,
    );
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(3));
    expect(within(rowFor(INVITED.email)).getByTestId('member-resend-invite')).toBeInTheDocument();
    expect(
      within(rowFor(OWNER.email)).queryByTestId('member-resend-invite'),
    ).not.toBeInTheDocument();
    expect(
      within(rowFor(ADMIN_MEMBER.email)).queryByTestId('member-resend-invite'),
    ).not.toBeInTheDocument();
  });

  it('не показывает кнопку менеджеру и коменданту', async () => {
    for (const [role, email] of [
      ['manager', 'manager@example.com'],
      ['commandant', 'commandant@example.com'],
    ]) {
      mountMembers(
        { status: 200, body: [OWNER, INVITED] },
        undefined,
        TRIAL_ACTIVE,
        { status: 200, body: EMPTY_SUBSCRIPTION },
        {
          status: 200,
          body: {
            ...USER,
            email,
            role,
            permissions: { ...EDIT_PERMISSIONS, members: 'view' },
          },
        },
      );
      const page = renderApp('/cabinet/organization/members');

      await waitFor(() => expect(rows()).toHaveLength(2));
      expect(screen.queryByTestId('member-resend-invite')).not.toBeInTheDocument();
      page.unmount();
    }
  });

  it('отправляет повторное приглашение и показывает успех', async () => {
    const fetchMock = mountMembers({ status: 200, body: [OWNER, INVITED] });
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-resend-invite'));

    const success = await screen.findByTestId('member-resend-success');
    expect(success).toHaveTextContent('Приглашение отправлено ещё раз на novyi@example.com.');
    expect(screen.queryByTestId('member-resend-error')).not.toBeInTheDocument();
    const post = fetchMock.mock.calls.find(
      ([url, init]) =>
        String(url).endsWith(`/api/organization/members/${INVITED.id}/invitation/resend`) &&
        init?.method === 'POST',
    );
    expect(post).toBeDefined();
    expect(post?.[1]?.body).toBeUndefined();
    expect(within(rowFor(INVITED.email)).getByTestId('member-resend-invite')).toBeEnabled();
  });

  it('держит кнопку строки неактивной и не шлёт второй запрос', async () => {
    let resolveResend!: (value: OrganizationMember) => void;
    mountMembers({ status: 200, body: [OWNER, INVITED] });
    const resend = vi.spyOn(api, 'resendInvitation').mockImplementation(
      () =>
        new Promise<OrganizationMember>((resolve) => {
          resolveResend = resolve;
        }),
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    const button = within(rowFor(INVITED.email)).getByTestId('member-resend-invite');
    await user.click(button);
    await waitFor(() => expect(button).toBeDisabled());
    expect(button).toHaveAttribute('aria-busy', 'true');
    await user.click(button);

    expect(resend).toHaveBeenCalledTimes(1);
    expect(resend).toHaveBeenCalledWith(INVITED.id);

    resolveResend({ ...INVITED });
    expect(await screen.findByTestId('member-resend-success')).toBeInTheDocument();
    expect(button).toBeEnabled();
    expect(button).not.toHaveAttribute('aria-busy', 'true');
  });

  it.each([
    { status: 429, detail: 'Повторно отправить приглашение можно не чаще раза в 5 минут' },
    { status: 409, detail: 'Сотрудник уже активирован' },
  ])('показывает отказ $status текстом сервера дословно', async ({ status, detail }) => {
    mountMembers({ status: 200, body: [OWNER, INVITED] }, (url, init) =>
      init?.method === 'POST' && url.endsWith('/invitation/resend')
        ? { status, body: { detail } }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-resend-invite'));

    const error = await screen.findByTestId('member-resend-error');
    expect(error.textContent).toBe(detail);
    expect(error).toHaveAttribute('role', 'alert');
    expect(screen.queryByTestId('member-resend-success')).not.toBeInTheDocument();
    expect(within(rowFor(INVITED.email)).getByTestId('member-resend-invite')).toBeEnabled();
  });
});

describe('деактивация и активация сотрудника', () => {
  const DEACTIVATED: OrganizationMember = {
    ...ADMIN_MEMBER,
    is_deactivated: true,
    deactivated_at: '2026-10-05T00:00:00Z',
  };

  it('показывает три статуса строки и не рисует присутствие деактивированного', async () => {
    mountMembers({ status: 200, body: [OWNER, INVITED, DEACTIVATED] }, (url) =>
      url.endsWith('/presence')
        ? { status: 200, body: { online_member_ids: [OWNER.id, INVITED.id, DEACTIVATED.id] } }
        : null,
    );
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(3));

    const active = within(rowFor(OWNER.email)).getByTestId('member-status');
    expect(active).toHaveTextContent('Активирован');
    expect(active).toHaveAttribute('data-active', 'true');
    expect(active).toHaveAttribute('data-deactivated', 'false');

    const invited = within(rowFor(INVITED.email)).getByTestId('member-status');
    expect(invited).toHaveTextContent('Приглашение отправлено');
    expect(invited).toHaveAttribute('data-active', 'false');
    expect(invited).toHaveAttribute('data-deactivated', 'false');

    const offRow = rowFor(DEACTIVATED.email);
    const off = within(offRow).getByTestId('member-status');
    expect(off).toHaveTextContent('Доступ отключён');
    expect(off).toHaveClass('tag--out');
    expect(off).toHaveAttribute('data-active', 'false');
    expect(off).toHaveAttribute('data-deactivated', 'true');
    expect(within(offRow).getByRole('img')).toHaveAttribute('data-presence', 'unknown');
  });

  it('показывает «Деактивировать» и «Активировать» по праву, кроме владельца и себя', async () => {
    const deactivated = { ...DEACTIVATED, id: 4, email: 'off@example.com' };
    mountMembers(
      { status: 200, body: [OWNER, ADMIN_MEMBER, INVITED, deactivated] },
      undefined,
      TRIAL_ACTIVE,
      { status: 200, body: EMPTY_SUBSCRIPTION },
      ADMIN_SESSION,
    );
    const page = renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(4));
    // Владелец и собственная строка администратора — без кнопок доступа.
    expect(within(rowFor(OWNER.email)).queryByTestId('member-deactivate')).not.toBeInTheDocument();
    expect(within(rowFor(OWNER.email)).queryByTestId('member-activate')).not.toBeInTheDocument();
    expect(
      within(rowFor(ADMIN_MEMBER.email)).queryByTestId('member-deactivate'),
    ).not.toBeInTheDocument();
    expect(
      within(rowFor(ADMIN_MEMBER.email)).queryByTestId('member-activate'),
    ).not.toBeInTheDocument();
    // Активной строке — деактивация, отключённой — активация вместо повторного письма.
    expect(within(rowFor(INVITED.email)).getByTestId('member-deactivate')).toHaveTextContent(
      'Деактивировать',
    );
    expect(within(rowFor(INVITED.email)).getByTestId('member-resend-invite')).toBeInTheDocument();
    expect(within(rowFor(deactivated.email)).getByTestId('member-activate')).toHaveTextContent(
      'Активировать',
    );
    expect(
      within(rowFor(deactivated.email)).queryByTestId('member-resend-invite'),
    ).not.toBeInTheDocument();
    page.unmount();

    for (const role of ['manager', 'commandant']) {
      const email = `${role}@example.com`;
      mountMembers(
        { status: 200, body: [OWNER, ADMIN_MEMBER, deactivated] },
        undefined,
        TRIAL_ACTIVE,
        { status: 200, body: EMPTY_SUBSCRIPTION },
        {
          status: 200,
          body: {
            ...USER,
            email,
            role,
            permissions: { ...EDIT_PERMISSIONS, members: 'view' },
          },
        },
      );
      const restricted = renderApp('/cabinet/organization/members');
      await waitFor(() => expect(rows()).toHaveLength(3));
      expect(screen.queryByTestId('member-deactivate')).not.toBeInTheDocument();
      expect(screen.queryByTestId('member-activate')).not.toBeInTheDocument();
      restricted.unmount();
    }
  });

  it('спрашивает подтверждение и при отмене не шлёт запрос', async () => {
    const fetchMock = mountMembers({ status: 200, body: [OWNER, ADMIN_MEMBER] });
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(ADMIN_MEMBER.email)).getByTestId('member-deactivate'));

    expect(confirm).toHaveBeenCalledWith(
      'Деактивировать сотрудника «Сидорова Анна»? Он потеряет доступ к кабинету.',
    );
    expect(
      fetchMock.mock.calls.filter(
        ([url, init]) => init?.method === 'POST' && String(url).endsWith('/deactivate'),
      ),
    ).toHaveLength(0);
    expect(within(rowFor(ADMIN_MEMBER.email)).getByTestId('member-status')).toHaveTextContent(
      'Активирован',
    );
  });

  it('обновляет строку, статус и счётчик мест после деактивации', async () => {
    const fetchMock = mountMembers(
      { status: 200, body: [OWNER, ADMIN_MEMBER] },
      (_url, init) =>
        init?.method === 'POST'
          ? { status: 200, body: { ...ADMIN_MEMBER, ...DEACTIVATED, id: ADMIN_MEMBER.id } }
          : null,
      TRIAL_ACTIVE,
      subscriptionWith(5),
    );
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(await screen.findByTestId('members-seat-limit')).toHaveTextContent('Занято 1 из 5');

    await user.click(within(rowFor(ADMIN_MEMBER.email)).getByTestId('member-deactivate'));

    await waitFor(() =>
      expect(within(rowFor(ADMIN_MEMBER.email)).getByTestId('member-status')).toHaveTextContent(
        'Доступ отключён',
      ),
    );
    const row = rowFor(ADMIN_MEMBER.email);
    expect(within(row).getByTestId('member-status')).toHaveAttribute('data-deactivated', 'true');
    expect(within(row).getByTestId('member-status')).toHaveAttribute('data-active', 'false');
    expect(within(row).getByTestId('member-activate')).toBeInTheDocument();
    expect(within(row).queryByTestId('member-deactivate')).not.toBeInTheDocument();
    expect(within(row).getByRole('img')).toHaveAttribute('data-presence', 'unknown');
    expect(screen.getByTestId('members-seat-limit')).toHaveTextContent('Занято 0 из 5');

    const post = fetchMock.mock.calls.find(
      ([url, init]) =>
        init?.method === 'POST' &&
        String(url).endsWith(`/api/organization/members/${ADMIN_MEMBER.id}/deactivate`),
    );
    expect(post).toBeDefined();
    expect(post?.[1]?.body).toBeUndefined();
  });

  it('активирует сотрудника без подтверждения и возвращает статус «Активирован»', async () => {
    const fetchMock = mountMembers({ status: 200, body: [OWNER, DEACTIVATED] }, (_url, init) =>
      init?.method === 'POST'
        ? { status: 200, body: { ...DEACTIVATED, is_deactivated: false, deactivated_at: null } }
        : null,
    );
    const confirm = vi.spyOn(window, 'confirm');
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(DEACTIVATED.email)).getByTestId('member-activate'));

    await waitFor(() =>
      expect(within(rowFor(DEACTIVATED.email)).getByTestId('member-status')).toHaveTextContent(
        'Активирован',
      ),
    );
    expect(confirm).not.toHaveBeenCalled();
    expect(within(rowFor(DEACTIVATED.email)).getByTestId('member-deactivate')).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.find(
        ([url, init]) =>
          init?.method === 'POST' &&
          String(url).endsWith(`/api/organization/members/${DEACTIVATED.id}/activate`),
      ),
    ).toBeDefined();
  });

  it('после активации приглашённый снова показывает «Приглашение отправлено»', async () => {
    const offInvited: OrganizationMember = {
      ...INVITED,
      is_deactivated: true,
      deactivated_at: '2026-10-05T00:00:00Z',
    };
    mountMembers({ status: 200, body: [OWNER, offInvited] }, (_url, init) =>
      init?.method === 'POST'
        ? { status: 200, body: { ...INVITED, is_deactivated: false, deactivated_at: null } }
        : null,
    );
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(INVITED.email)).getByTestId('member-activate'));

    await waitFor(() =>
      expect(within(rowFor(INVITED.email)).getByTestId('member-status')).toHaveTextContent(
        'Приглашение отправлено',
      ),
    );
    expect(within(rowFor(INVITED.email)).getByTestId('member-resend-invite')).toBeInTheDocument();
  });

  it.each([
    { status: 409, detail: 'Сотрудник уже деактивирован' },
    { status: 403, detail: 'Недостаточно прав' },
  ])('печатает отказ $status дословно и не меняет строку', async ({ status, detail }) => {
    mountMembers({ status: 200, body: [OWNER, ADMIN_MEMBER] }, (_url, init) =>
      init?.method === 'POST' ? { status, body: { detail } } : null,
    );
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.click(within(rowFor(ADMIN_MEMBER.email)).getByTestId('member-deactivate'));

    const error = await screen.findByTestId('member-access-error');
    expect(error.textContent).toBe(detail);
    expect(error).toHaveAttribute('role', 'alert');
    const row = rowFor(ADMIN_MEMBER.email);
    expect(within(row).getByTestId('member-status')).toHaveTextContent('Активирован');
    expect(within(row).getByTestId('member-deactivate')).toBeEnabled();
  });

  it('блокирует кнопку строки на время запроса и не трогает соседние', async () => {
    const second: OrganizationMember = {
      ...ADMIN_MEMBER,
      id: 4,
      email: 'second@example.com',
      full_name: 'Второй Сотрудник',
    };
    mountMembers({ status: 200, body: [OWNER, ADMIN_MEMBER, second] });
    let resolveDeactivate!: (value: OrganizationMember) => void;
    const deactivateMember = vi.spyOn(api, 'deactivateMember').mockImplementation(
      () =>
        new Promise<OrganizationMember>((resolve) => {
          resolveDeactivate = resolve;
        }),
    );
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const user = userEvent.setup();
    renderApp('/cabinet/organization/members');

    await waitFor(() => expect(rows()).toHaveLength(3));
    const button = within(rowFor(ADMIN_MEMBER.email)).getByTestId('member-deactivate');
    await user.click(button);

    await waitFor(() => expect(button).toBeDisabled());
    expect(button).toHaveAttribute('aria-busy', 'true');
    expect(within(rowFor(second.email)).getByTestId('member-deactivate')).toBeEnabled();
    await user.click(button);
    expect(deactivateMember).toHaveBeenCalledTimes(1);

    resolveDeactivate({
      ...ADMIN_MEMBER,
      is_deactivated: true,
      deactivated_at: '2026-10-06T00:00:00Z',
    });
    expect(await within(rowFor(ADMIN_MEMBER.email)).findByTestId('member-activate')).toBeEnabled();
  });
});
