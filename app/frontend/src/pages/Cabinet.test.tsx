import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { SessionProvider } from '../auth/SessionProvider';
import type { UserProfile } from '../api/client';
import { mockFetch } from '../test/mockFetch';
import type { MockResponse } from '../test/mockFetch';
import { renderApp } from '../test/renderApp';
import { Notifications } from '../workspace/Notifications';
import { Cabinet } from './Cabinet';

const INACTIVE = {
  email: 'worker@example.com',
  full_name: 'Иванов Иван Иванович',
  created_at: '2026-01-01T00:00:00Z',
  is_active: false,
};

/** Тарифа нет: карточка в панели показывает состояние «Тариф не выбран». */
const NO_TARIFF = { tariff: null, ends_at: null, days_left: 0, is_expiring: false, next: null };

/** Пробного периода нет: он не перебивает состояние карточки. */
const NO_TRIAL = {
  ends_at: null,
  days_left: 0,
  is_active: false,
  locked: false,
  member_limit: null,
};

/**
 * Оболочка кабинета читает пробный период и подписку организации. Без этих
 * ответов карточка тарифа в панели (#124) всегда стоит в состоянии ошибки, и
 * тесты оболочки проверяли бы не то, что задумано.
 */
function shellRoutes(url: string): MockResponse | undefined {
  if (url.endsWith('/api/trial')) return { status: 200, body: NO_TRIAL };
  if (url.endsWith('/api/tariffs/current')) return { status: 200, body: NO_TARIFF };
  if (url.endsWith('/api/organization/presence')) return { status: 204 };
  return undefined;
}

/**
 * Оболочка кабинета монтируется без `RequireAuth`: неактивного туда штатно
 * не пускают, а плашка — страховка на случай смены состояния сессии.
 */
function renderCabinet(profile: UserProfile): ReturnType<typeof render> {
  mockFetch(
    (url) =>
      shellRoutes(url) ??
      (url.includes('/api/me')
        ? { status: 200, body: profile }
        : { status: 404, body: { detail: 'Не найдено' } }),
  );
  return render(
    <MemoryRouter initialEntries={['/cabinet']}>
      <SessionProvider>
        <Routes>
          <Route path="/cabinet" element={<Cabinet />} />
        </Routes>
      </SessionProvider>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('плашка активации в кабинете', () => {
  it('показывается, пока кабинет не активирован', async () => {
    renderCabinet(INACTIVE);

    expect(await screen.findByTestId('activation-banner')).toHaveTextContent(
      'Кабинет не активирован',
    );
    expect(screen.getByRole('link', { name: 'запросите письмо ещё раз' })).toHaveAttribute(
      'href',
      '/activate',
    );
  });

  it('при активированном кабинете плашки нет', async () => {
    renderCabinet({ ...INACTIVE, is_active: true });

    expect(await screen.findByTestId('cabinet-page')).toBeInTheDocument();
    expect(screen.queryByTestId('activation-banner')).not.toBeInTheDocument();
  });
});

it('передаёт статус сотрудника только из видимой вкладки кабинета', async () => {
  const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  try {
    const page = renderCabinet({ ...INACTIVE, is_active: true, role: 'manager' });
    const calls = () =>
      vi.mocked(fetch).mock.calls.filter(([url]) => url === '/api/organization/presence');
    expect(await screen.findByText(INACTIVE.email)).toBeInTheDocument();
    expect(calls()).toHaveLength(0);

    visibility.mockReturnValue('visible');
    fireEvent(document, new Event('visibilitychange'));
    await waitFor(() => expect(calls()).toHaveLength(1));
    expect(calls()[0][1]).toMatchObject({ method: 'POST', credentials: 'include' });
    fireEvent(document, new Event('visibilitychange'));
    expect(calls()).toHaveLength(1);

    page.unmount();
    expect(calls()[0][1]?.signal?.aborted).toBe(true);
  } finally {
    visibility.mockRestore();
  }
});

describe('пункты меню учётной записи', () => {
  function renderCabinetAt(route: string): ReturnType<typeof render> {
    mockFetch(
      (url) =>
        shellRoutes(url) ??
        (url.includes('/api/me')
          ? { status: 200, body: { ...INACTIVE, is_active: true } }
          : { status: 404, body: { detail: 'Не найдено' } }),
    );
    return render(
      <MemoryRouter initialEntries={[route]}>
        <SessionProvider>
          <Routes>
            <Route path="/cabinet" element={<Cabinet />}>
              <Route path="organization" element={<p>Страница организации</p>} />
              <Route path="organization/members" element={<p>Страница сотрудников</p>} />
              <Route path="profile" element={<p>Личные данные</p>} />
            </Route>
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
  }

  it('ставит «Организацию» выше «Личных данных» и ведёт на свой адрес', async () => {
    const user = userEvent.setup();
    renderCabinetAt('/cabinet');

    const organization = await screen.findByTestId('workspace-nav-organization');
    const profile = screen.getByTestId('workspace-nav-profile');

    expect(organization).toHaveTextContent('Организация');
    expect(organization).toHaveAttribute('href', '/cabinet/organization');
    // Порядок проверяется по разметке, а не по глазомеру: ссылка обязана идти выше.
    expect(
      organization.compareDocumentPosition(profile) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    await user.click(organization);
    expect(await screen.findByText('Страница организации')).toBeInTheDocument();
    expect(screen.getByTestId('workspace-nav-organization')).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('заголовок вкладки на странице организации — «Организация — Домовой»', async () => {
    renderCabinetAt('/cabinet/organization');

    expect(await screen.findByTestId('workspace-nav-organization')).toBeInTheDocument();
    expect(document.title).toBe('Организация — Домовой');
  });

  it('ставит «Сотрудников» рядом с «Организацией» и ведёт на свой адрес', async () => {
    const user = userEvent.setup();
    renderCabinetAt('/cabinet');

    const organization = await screen.findByTestId('workspace-nav-organization');
    const members = screen.getByTestId('workspace-nav-members');

    expect(members).toHaveTextContent('Сотрудники');
    expect(members).toHaveAttribute('href', '/cabinet/organization/members');
    expect(
      organization.compareDocumentPosition(members) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    await user.click(members);
    expect(await screen.findByText('Страница сотрудников')).toBeInTheDocument();
  });

  it('заголовок вкладки на странице сотрудников — «Сотрудники — Домовой»', async () => {
    renderCabinetAt('/cabinet/organization/members');

    expect(await screen.findByTestId('workspace-nav-members')).toBeInTheDocument();
    expect(document.title).toBe('Сотрудники — Домовой');
  });

  it('подсвечивает ровно один пункт меню: «Сотрудники» не подсвечивает «Организацию»', async () => {
    renderCabinetAt('/cabinet/organization/members');

    const members = await screen.findByTestId('workspace-nav-members');
    expect(members).toHaveAttribute('aria-current', 'page');
    expect(screen.getByTestId('workspace-nav-organization')).not.toHaveAttribute('aria-current');
  });
});

it('деактивированный не шлёт presence, потому что видит access-disabled', async () => {
  const fetchMock = mockFetch((url) =>
    url.includes('/api/me')
      ? {
          status: 200,
          body: { ...INACTIVE, is_active: true, is_deactivated: true, role: 'manager' },
        }
      : { status: 404, body: { detail: 'Не найдено' } },
  );
  renderApp('/cabinet');

  expect(await screen.findByTestId('access-disabled')).toBeInTheDocument();
  expect(screen.queryByTestId('cabinet-page')).not.toBeInTheDocument();
  expect(
    fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/api/organization/presence')),
  ).toHaveLength(0);
});

describe('пункт меню «Push-уведомления»', () => {
  const ACTIVE = { ...INACTIVE, is_active: true, role: 'owner' };

  /** Каталог решений: одна строка, право — по параметру. */
  function solution(isOwned: boolean): Record<string, unknown> {
    return {
      id: 7,
      code: 'push_notifications',
      name: 'Push-уведомления',
      description: 'Сообщения о событиях, которые вас касаются',
      amount: '500.00',
      currency: 'RUB',
      period: 'once',
      price_label: '500 ₽ разово',
      is_owned: isOwned,
      expires_at: isOwned ? '2026-11-14T10:00:00Z' : null,
    };
  }

  function renderWithSolutions(isOwned: boolean): ReturnType<typeof render> {
    mockFetch((url) => {
      const shell = shellRoutes(url);
      if (shell) return shell;
      if (url.endsWith('/api/me')) return { status: 200, body: ACTIVE };
      if (url.endsWith('/api/solutions')) {
        return { status: 200, body: { items: [solution(isOwned)] } };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    return render(
      <MemoryRouter initialEntries={['/cabinet']}>
        <SessionProvider>
          <Routes>
            <Route path="/cabinet" element={<Cabinet />}>
              <Route index element={<p>Обзор кабинета</p>} />
              <Route path="notifications" element={<p>Страница уведомлений</p>} />
              <Route path="shop" element={<p>Страница магазина</p>} />
            </Route>
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
  }

  it('появляется при действующем праве организации и ведёт на свой адрес', async () => {
    const user = userEvent.setup();
    renderWithSolutions(true);

    const notifications = await screen.findByTestId('workspace-nav-notifications');
    expect(notifications).toHaveTextContent('Push-уведомления');
    expect(notifications).toHaveAttribute('href', '/cabinet/notifications');

    await user.click(notifications);
    expect(await screen.findByText('Страница уведомлений')).toBeInTheDocument();
  });

  it('отсутствует без права', async () => {
    // Прямой заход на адрес платной функции: экран сам сообщает, что права нет.
    // Его состояние — положительный сигнал, что каталог уже прочитан, поэтому
    // отсутствие пункта меню проверяется без гонки с загрузкой.
    render(
      <MemoryRouter initialEntries={['/cabinet/notifications']}>
        <SessionProvider>
          <Routes>
            <Route path="/cabinet" element={<Cabinet />}>
              <Route index element={<p>Обзор кабинета</p>} />
              <Route path="notifications" element={<Notifications />} />
            </Route>
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('notifications-no-solution')).toBeInTheDocument();
    expect(screen.queryByTestId('workspace-nav-notifications')).not.toBeInTheDocument();
  });

  it('«Магазин улучшений» есть всегда и ведёт на свой адрес', async () => {
    const user = userEvent.setup();
    renderWithSolutions(false);

    const shop = await screen.findByTestId('workspace-nav-shop');
    expect(shop).toHaveAttribute('href', '/cabinet/shop');

    await user.click(shop);
    expect(await screen.findByText('Страница магазина')).toBeInTheDocument();
  });

  it('ставит магазин после «Статистики», а разделы решений — после магазина', async () => {
    renderWithSolutions(true);

    await screen.findByTestId('workspace-nav-notifications');
    const order = Array.from(
      document.querySelectorAll<HTMLElement>('[data-testid^="workspace-nav-"]'),
    ).map((node) => node.dataset.testid);

    // Порядок чтения меню, а не порядок в разметке: позиции сравниваются по
    // документному порядку ссылок в боковой панели.
    expect(order.indexOf('workspace-nav-shop')).toBe(order.indexOf('workspace-nav-statistics') + 1);
    expect(order.indexOf('workspace-nav-notifications')).toBe(
      order.indexOf('workspace-nav-shop') + 1,
    );
  });
});

describe('пункт меню «Журнал»', () => {
  const ACTIVE_OWNER = { ...INACTIVE, is_active: true, role: 'owner' };
  const ACTIVE_MEMBER = { ...INACTIVE, is_active: true, role: 'member' };

  const LOCKED_TRIAL = {
    ends_at: '2026-10-01T00:00:00Z',
    days_left: 0,
    is_active: false,
    locked: true,
    member_limit: 3,
  };

  /** Строка каталога «Журнал действий»: право на неё и включает пункт меню. */
  function journalSolution(isOwned: boolean): Record<string, unknown> {
    return {
      id: 8,
      code: 'journal',
      name: 'Журнал действий',
      description: 'Кто, когда и что изменил в кабинете',
      amount: '300.00',
      currency: 'RUB',
      period: 'once',
      price_label: '300 ₽ разово',
      is_owned: isOwned,
      expires_at: isOwned ? '2026-11-14T10:00:00Z' : null,
    };
  }

  function renderNav(options: {
    owned: boolean;
    locked?: boolean;
    profile?: typeof ACTIVE_OWNER;
    route?: string;
  }): ReturnType<typeof render> {
    mockFetch((url) => {
      if (url.endsWith('/api/me')) return { status: 200, body: options.profile ?? ACTIVE_OWNER };
      if (url.endsWith('/api/solutions')) {
        return { status: 200, body: { items: [journalSolution(options.owned)] } };
      }
      if (url.endsWith('/api/trial')) {
        return options.locked
          ? { status: 200, body: LOCKED_TRIAL }
          : {
              status: 200,
              body: {
                ends_at: '2026-11-01T00:00:00Z',
                days_left: 12,
                is_active: true,
                locked: false,
                member_limit: 3,
              },
            };
      }
      if (url.endsWith('/api/tariffs/current')) return { status: 200, body: NO_TARIFF };
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    return render(
      <MemoryRouter initialEntries={[options.route ?? '/cabinet']}>
        <SessionProvider>
          <Routes>
            <Route path="/cabinet" element={<Cabinet />}>
              <Route index element={<p>Обзор кабинета</p>} />
              <Route path="journal" element={<p>Страница журнала</p>} />
              <Route path="shop" element={<p>Страница магазина</p>} />
            </Route>
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
  }
  it('появляется у владельца с правом и ведёт на свой адрес', async () => {
    const user = userEvent.setup();
    renderNav({ owned: true });

    const journal = await screen.findByTestId('workspace-nav-journal');
    expect(journal).toHaveTextContent('Журнал');
    expect(journal).toHaveAttribute('href', '/cabinet/journal');

    await user.click(journal);
    expect(await screen.findByText('Страница журнала')).toBeInTheDocument();
  });

  it('остаётся на прежнем месте — между «Статистикой» и магазином', async () => {
    renderNav({ owned: true });

    await screen.findByTestId('workspace-nav-journal');
    const order = Array.from(
      document.querySelectorAll<HTMLElement>('[data-testid^="workspace-nav-"]'),
    ).map((node) => node.dataset.testid);

    expect(order.indexOf('workspace-nav-journal')).toBe(
      order.indexOf('workspace-nav-statistics') + 1,
    );
    expect(order.indexOf('workspace-nav-shop')).toBe(order.indexOf('workspace-nav-journal') + 1);
  });

  it('отсутствует без права', async () => {
    renderNav({ owned: false, locked: true });

    // Признак того, что каталог уже прочитан, — замок у рабочих разделов:
    // без него проверка «пункта нет» гонялась бы с загрузкой каталога.
    await waitFor(() =>
      expect(screen.getByTestId('workspace-nav-dormitories')).toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    );
    expect(screen.queryByTestId('workspace-nav-journal')).not.toBeInTheDocument();
  });

  it('отсутствует у не-владельца даже при праве организации', async () => {
    renderNav({ owned: true, profile: ACTIVE_MEMBER });

    await waitFor(() => expect(screen.getByTestId('cabinet-page')).toBeInTheDocument());
    expect(screen.queryByTestId('workspace-nav-journal')).not.toBeInTheDocument();
  });

  it('на закрытом кабинете уводит на обзор: без тарифа раздел не работает', async () => {
    const user = userEvent.setup();
    renderNav({ owned: true, locked: true });

    const journal = await screen.findByTestId('workspace-nav-journal');
    await user.click(journal);

    // С #195 право живёт по тарифу, поэтому журнал снова в `CLOSED_SECTIONS`:
    // клик по пункту возвращает на обзор, как у остальных рабочих разделов.
    expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
    expect(screen.queryByText('Страница журнала')).not.toBeInTheDocument();
  });

  it('на закрытом кабинете уводит на обзор и с прямого адреса журнала', async () => {
    renderNav({ owned: true, locked: true, route: '/cabinet/journal' });

    expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
    expect(screen.queryByText('Страница журнала')).not.toBeInTheDocument();
  });
});

describe('закрытый кабинет и пробный период', () => {
  const ACTIVE = { ...INACTIVE, is_active: true };

  const LOCKED_TRIAL = {
    ends_at: '2026-10-01T00:00:00Z',
    days_left: 0,
    is_active: false,
    locked: true,
    member_limit: 3,
  };

  /** Закрытый кабинет: `/api/trial` сообщает `locked: true`. */
  function renderLocked(route: string): ReturnType<typeof render> {
    mockFetch((url) => {
      if (url.endsWith('/api/me')) return { status: 200, body: ACTIVE };
      if (url.endsWith('/api/trial')) return { status: 200, body: LOCKED_TRIAL };
      if (url.endsWith('/api/tariffs/current')) return { status: 200, body: NO_TARIFF };
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    return render(
      <MemoryRouter initialEntries={[route]}>
        <SessionProvider>
          <Routes>
            <Route path="/cabinet" element={<Cabinet />}>
              <Route index element={<p>Обзор кабинета</p>} />
              <Route path="dormitories" element={<p>Страница общежитий</p>} />
              <Route path="journal" element={<p>Страница журнала</p>} />
              <Route path="crm" element={<p>Страница CRM</p>} />
              <Route path="notifications" element={<p>Страница уведомлений</p>} />
              <Route path="organization" element={<p>Страница организации</p>} />
              <Route path="organization/members" element={<p>Страница сотрудников</p>} />
            </Route>
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
  }

  it('помечает рабочие пункты меню недоступными, а разделы аккаунта оставляет', async () => {
    renderLocked('/cabinet');

    for (const testId of [
      'workspace-nav-dormitories',
      'workspace-nav-personnel',
      'workspace-nav-crm',
      'workspace-nav-statistics',
      'workspace-nav-members',
    ]) {
      const link = await screen.findByTestId(testId);
      expect(link).toHaveAttribute('aria-disabled', 'true');
      expect(link).toHaveAttribute('tabindex', '-1');
    }

    for (const testId of [
      'workspace-nav-overview',
      'workspace-nav-shop',
      'workspace-nav-documents',
      'workspace-nav-organization',
      'workspace-nav-profile',
    ]) {
      expect(screen.getByTestId(testId)).not.toHaveAttribute('aria-disabled');
    }

    // Раздел «Тарифы» убран из кабинета: пункта нет ни в каком состоянии.
    expect(screen.queryByTestId('workspace-nav-tariffs')).not.toBeInTheDocument();
  });

  it('не уводит с обзора по клику на закрытый раздел', async () => {
    const user = userEvent.setup();
    renderLocked('/cabinet');

    const dormitories = await screen.findByTestId('workspace-nav-dormitories');
    await user.click(dormitories);

    expect(screen.getByText('Обзор кабинета')).toBeInTheDocument();
    expect(screen.queryByText('Страница общежитий')).not.toBeInTheDocument();
  });

  it('возвращает на обзор при прямом заходе на закрытый адрес', async () => {
    renderLocked('/cabinet/dormitories');

    expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
    expect(screen.queryByText('Страница общежитий')).not.toBeInTheDocument();
  });

  it('возвращает на обзор и со страницы сотрудников', async () => {
    renderLocked('/cabinet/organization/members');

    expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
    expect(screen.queryByText('Страница сотрудников')).not.toBeInTheDocument();
  });

  it('возвращает на обзор с платных разделов: без тарифа они не работают', async () => {
    // С #195 у решений нет своего срока: право действует по тарифу, поэтому
    // прямой заход в «Журнал» и «Push-уведомления» закрыт вместе с рабочими разделами.
    for (const route of ['/cabinet/journal', '/cabinet/notifications']) {
      const view = renderLocked(route);
      expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
      view.unmount();
    }
  });

  it('оставляет открытой организацию на закрытом пробном периоде', async () => {
    const user = userEvent.setup();
    renderLocked('/cabinet');

    await user.click(await screen.findByTestId('workspace-nav-organization'));
    expect(await screen.findByText('Страница организации')).toBeInTheDocument();
  });
});

describe('пункт меню «CRM»', () => {
  const ACTIVE = { ...INACTIVE, is_active: true };
  const LOCKED_TRIAL = {
    ends_at: '2026-10-01T00:00:00Z',
    days_left: 0,
    is_active: false,
    locked: true,
    member_limit: 3,
  };

  function renderCrmNav(options: {
    individualEnabled?: boolean;
    legalEnabled?: boolean;
    route?: string;
    profile?: typeof ACTIVE;
    locked?: boolean;
  }): ReturnType<typeof render> {
    mockFetch((url) => {
      if (url.endsWith('/api/trial')) {
        return { status: 200, body: options.locked ? LOCKED_TRIAL : NO_TRIAL };
      }
      const shell = shellRoutes(url);
      if (shell) return shell;
      if (url.endsWith('/api/me')) {
        return {
          status: 200,
          body: options.profile ?? {
            ...ACTIVE,
            permissions: {
              overview: 'view',
              dormitories: 'view',
              profile: 'view',
              crm_individual: (options.individualEnabled ?? true) ? 'view' : 'none',
              crm_legal_entity: (options.legalEnabled ?? true) ? 'view' : 'none',
            },
          },
        };
      }
      if (url.endsWith('/api/solutions')) return { status: 200, body: { items: [] } };
      if (url.endsWith('/solutions/entitlements')) return { status: 200, body: [] };
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    return render(
      <MemoryRouter initialEntries={[options.route ?? '/cabinet']}>
        <SessionProvider>
          <Routes>
            <Route path="/cabinet" element={<Cabinet />}>
              <Route index element={<p>Обзор кабинета</p>} />
              <Route path="personnel" element={<p>Страница персонала</p>} />
              <Route path="crm" element={<p>Страница CRM</p>} />
              <Route path="statistics" element={<p>Страница статистики</p>} />
            </Route>
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
  }

  it('стоит между «Персоналом» и «Статистикой» и ведёт на свой адрес', async () => {
    const user = userEvent.setup();
    renderCrmNav({ individualEnabled: true, legalEnabled: true });

    const crm = await screen.findByTestId('workspace-nav-crm');
    expect(crm).toHaveTextContent('CRM');
    expect(crm).toHaveAttribute('href', '/cabinet/crm');
    const order = Array.from(
      document.querySelectorAll<HTMLElement>('[data-testid^="workspace-nav-"]'),
    ).map((node) => node.dataset.testid);
    expect(order.indexOf('workspace-nav-crm')).toBe(order.indexOf('workspace-nav-personnel') + 1);
    expect(order.indexOf('workspace-nav-statistics')).toBe(order.indexOf('workspace-nav-crm') + 1);

    await user.click(crm);
    expect(await screen.findByText('Страница CRM')).toBeInTheDocument();
  });

  it.each([
    ['только физлица', { individualEnabled: true, legalEnabled: false }],
    ['только юрлица', { individualEnabled: false, legalEnabled: true }],
    ['оба вида', { individualEnabled: true, legalEnabled: true }],
  ])('виден при праве CRM (%s) и ведёт на свой адрес', async (_label, rights) => {
    const user = userEvent.setup();
    renderCrmNav(rights);

    const crm = await screen.findByTestId('workspace-nav-crm');
    await user.click(crm);
    expect(await screen.findByText('Страница CRM')).toBeInTheDocument();
  });

  it('скрыт без обоих прав, а прямой адрес уводит на доступный раздел', async () => {
    renderCrmNav({ individualEnabled: false, legalEnabled: false, route: '/cabinet/crm' });

    expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
    expect(screen.queryByTestId('workspace-nav-crm')).not.toBeInTheDocument();
    expect(screen.queryByText('Страница CRM')).not.toBeInTheDocument();
  });

  it('на закрытом пробном периоде помечен недоступным', async () => {
    renderCrmNav({ locked: true });

    const crm = await screen.findByTestId('workspace-nav-crm');
    expect(crm).toHaveAttribute('aria-disabled', 'true');
    expect(crm).toHaveAttribute('tabindex', '-1');
  });

  it('на закрытом пробном периоде уводит с прямого адреса CRM на обзор', async () => {
    renderCrmNav({ locked: true, route: '/cabinet/crm' });

    expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
    expect(screen.queryByText('Страница CRM')).not.toBeInTheDocument();
  });
});

describe('платформенное объявление в кабинете', () => {
  const ANNOUNCEMENT = {
    id: 7,
    title: 'Плановые работы 18 декабря',
    text: 'В ночь с 18 на 19 декабря с 01:00 до 05:00 кабинет будет недоступен.',
    published_at: '2026-12-16T12:00:00Z',
    expires_at: '2026-12-19T09:00:00Z',
    is_active: true,
    author_id: null,
    organization_id: null,
    created_at: '2026-12-16T10:00:00Z',
    updated_at: '2026-12-16T10:00:00Z',
  };

  function renderWithAnnouncements(items: (typeof ANNOUNCEMENT)[]): ReturnType<typeof render> {
    mockFetch((url, init) => {
      const shell = shellRoutes(url);
      if (shell) return shell;
      if (url.endsWith('/api/me')) return { status: 200, body: { ...INACTIVE, is_active: true } };
      if (url.endsWith('/api/platform/announcements')) return { status: 200, body: items };
      if (url.endsWith('/read') && init?.method === 'POST') return { status: 204 };
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    return render(
      <MemoryRouter initialEntries={['/cabinet']}>
        <SessionProvider>
          <Routes>
            <Route path="/cabinet" element={<Cabinet />} />
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
  }

  function announcementCalls() {
    return vi.mocked(fetch).mock.calls.filter(([url]) => url === '/api/platform/announcements');
  }

  it('загружает объявления при открытии и показывает баннер', async () => {
    renderWithAnnouncements([ANNOUNCEMENT]);

    expect(await screen.findByTestId('platform-announcement')).toBeInTheDocument();
    expect(screen.getByTestId('platform-announcement-title')).toHaveTextContent(
      'Плановые работы 18 декабря',
    );
    expect(announcementCalls()).toHaveLength(1);
    expect(announcementCalls()[0][1]).toMatchObject({ credentials: 'include' });
  });

  it('перезапрашивает объявления при возврате на вкладку и молчит на скрытой', async () => {
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    try {
      renderWithAnnouncements([ANNOUNCEMENT]);
      expect(await screen.findByTestId('cabinet-page')).toBeInTheDocument();
      expect(announcementCalls()).toHaveLength(0);

      visibility.mockReturnValue('visible');
      fireEvent(document, new Event('visibilitychange'));
      await waitFor(() => expect(announcementCalls()).toHaveLength(1));

      fireEvent(document, new Event('visibilitychange'));
      await waitFor(() => expect(announcementCalls()).toHaveLength(2));
    } finally {
      visibility.mockRestore();
    }
  });

  it('закрытие отправляет POST /read и убирает баннер', async () => {
    renderWithAnnouncements([ANNOUNCEMENT]);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('platform-announcement-close'));

    await waitFor(() =>
      expect(screen.queryByTestId('platform-announcement')).not.toBeInTheDocument(),
    );
    const read = vi
      .mocked(fetch)
      .mock.calls.find(([url]) => url === '/api/platform/announcements/7/read');
    expect(read?.[1]).toMatchObject({ method: 'POST', credentials: 'include' });
  });
});

describe('пункт меню «Права и доступы»', () => {
  const OWNER = { ...INACTIVE, is_active: true, role: 'owner' as const };
  const LOCKED_TRIAL = {
    ends_at: '2026-10-01T00:00:00Z',
    days_left: 0,
    is_active: false,
    locked: true,
    member_limit: 3,
  };

  function renderAccessRightsNav(
    options: {
      profile?: UserProfile;
      route?: string;
      locked?: boolean;
    } = {},
  ): ReturnType<typeof render> {
    mockFetch((url) => {
      if (url.endsWith('/api/trial')) {
        return { status: 200, body: options.locked ? LOCKED_TRIAL : NO_TRIAL };
      }
      const shell = shellRoutes(url);
      if (shell) return shell;
      if (url.endsWith('/api/me')) {
        return { status: 200, body: options.profile ?? OWNER };
      }
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    return render(
      <MemoryRouter initialEntries={[options.route ?? '/cabinet']}>
        <SessionProvider>
          <Routes>
            <Route path="/cabinet" element={<Cabinet />}>
              <Route index element={<p>Обзор кабинета</p>} />
              <Route path="organization" element={<p>Страница организации</p>} />
              <Route path="organization/members" element={<p>Страница сотрудников</p>} />
              <Route path="organization/access-rights" element={<p>Страница прав</p>} />
              <Route path="profile" element={<p>Личные данные</p>} />
            </Route>
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
  }

  it('виден владельцу, стоит после «Сотрудников» и ведёт на свой адрес', async () => {
    const user = userEvent.setup();
    renderAccessRightsNav();

    const organization = await screen.findByTestId('workspace-nav-organization');
    const members = screen.getByTestId('workspace-nav-members');
    const accessRights = screen.getByTestId('workspace-nav-access-rights');
    const profile = screen.getByTestId('workspace-nav-profile');

    expect(accessRights).toHaveTextContent('Права и доступы');
    expect(accessRights).toHaveAttribute('href', '/cabinet/organization/access-rights');
    expect(
      organization.compareDocumentPosition(members) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      members.compareDocumentPosition(accessRights) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      accessRights.compareDocumentPosition(profile) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    await user.click(accessRights);
    expect(await screen.findByText('Страница прав')).toBeInTheDocument();
    expect(screen.getByTestId('workspace-nav-access-rights')).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it.each(['manager', 'admin', 'commandant'] as const)(
    'не показывается должности %s',
    async (role) => {
      renderAccessRightsNav({ profile: { ...INACTIVE, is_active: true, role } });

      expect(await screen.findByTestId('cabinet-page')).toBeInTheDocument();
      expect(screen.queryByTestId('workspace-nav-access-rights')).not.toBeInTheDocument();
    },
  );

  it('остаётся доступным владельцу на закрытом пробном периоде', async () => {
    renderAccessRightsNav({ locked: true });

    const accessRights = await screen.findByTestId('workspace-nav-access-rights');
    expect(accessRights).not.toHaveAttribute('aria-disabled');
    expect(accessRights).not.toHaveAttribute('tabindex');
  });

  it('заголовок вкладки на странице прав — «Права и доступы — Домовой»', async () => {
    renderAccessRightsNav({ route: '/cabinet/organization/access-rights' });

    expect(await screen.findByTestId('workspace-nav-access-rights')).toBeInTheDocument();
    expect(document.title).toBe('Права и доступы — Домовой');
  });

  it('подсвечивает ровно один пункт: «Права и доступы», а не «Организацию»', async () => {
    renderAccessRightsNav({ route: '/cabinet/organization/access-rights' });

    const accessRights = await screen.findByTestId('workspace-nav-access-rights');
    expect(accessRights).toHaveAttribute('aria-current', 'page');
    expect(screen.getByTestId('workspace-nav-organization')).not.toHaveAttribute('aria-current');
  });
});
