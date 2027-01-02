import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ExchangePermissionsContext } from '../auth/exchangePermissions';
import type { ExchangePermissions } from '../auth/exchangePermissions';
import { ALL_EDIT_PERMISSIONS } from '../test/renderWithExchangePermissions';
import { mockFetch as mockApi } from '../test/mockFetch';
import { Crm } from './Crm';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const schema = {
  revision: 1,
  author: 'Орлова Анна Петровна',
  tile_field_ids: ['phone', 'email'],
  fields: [
    { id: 'name', title: 'ФИО', format: 'text' },
    { id: 'phone', title: 'Телефон', format: 'tel' },
    { id: 'email', title: 'Email', format: 'email' },
    { id: 'city', title: 'Город', format: 'text' },
  ],
};
const statuses = [
  { id: 1, name: 'Новый' },
  { id: 2, name: 'В работе' },
];
function mockFetch(handler: Parameters<typeof mockApi>[0]) {
  return mockApi((url, init) => {
    if (url.endsWith('/crm/settings')) return { status: 200, body: schema };
    if (url.endsWith('/crm/statuses')) return { status: 200, body: statuses };
    if (url.endsWith('/crm/responsible-role')) return { status: 200, body: { role_id: null } };
    if (url.endsWith('/history')) return { status: 200, body: [] };
    return handler(url, init);
  });
}

interface TestCard {
  id: number;
  kind: 'individual' | 'legal_entity';
  name: string;
  phone: string | null;
  email: string | null;
  inn: string | null;
  status_id?: number | null;
  status_name?: string | null;
  is_archived: boolean;
  created_at: string;
}

const INDIVIDUAL: TestCard = {
  id: 1,
  kind: 'individual',
  name: 'Мария Ковальчук',
  phone: '+7 (921) 555-18-42',
  email: 'maria@example.com',
  inn: null,
  is_archived: false,
  created_at: '2026-12-24T10:00:00Z',
};

const LEGAL: TestCard = {
  id: 2,
  kind: 'legal_entity',
  name: 'ООО «Вектор Фасад»',
  phone: null,
  email: 'office@example.com',
  inn: '7707083893',
  is_archived: false,
  created_at: '2026-12-23T09:00:00Z',
};

const ARCHIVED_INDIVIDUAL: TestCard = {
  ...INDIVIDUAL,
  id: 3,
  name: 'Елена Крылова',
  phone: '+7 (915) 440-61-28',
  email: 'e.krylova@example.com',
  is_archived: true,
  created_at: '2026-10-09T09:00:00Z',
};

const ARCHIVED_LEGAL: TestCard = {
  ...LEGAL,
  id: 4,
  name: 'ООО «ПромЛиния»',
  email: null,
  inn: '5024123987',
  is_archived: true,
  created_at: '2026-09-21T09:00:00Z',
};

function LocationProbe(): JSX.Element {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <span data-testid="location">{location.pathname}</span>
      <button type="button" data-testid="history-back" onClick={() => navigate(-1)}>
        Назад
      </button>
    </>
  );
}

function renderCrm(...initial: string[]): ReturnType<typeof render> {
  return render(
    <ExchangePermissionsContext.Provider value={ALL_EDIT_PERMISSIONS}>
      <MemoryRouter initialEntries={initial}>
        <LocationProbe />
        <Routes>
          <Route path="/cabinet/crm" element={<Crm />} />
          <Route path="/cabinet/crm/settings" element={<Crm />} />
          <Route path="/cabinet/crm/integrations" element={<Crm />} />
          <Route path="/cabinet/crm/:cardId" element={<Crm />} />
        </Routes>
      </MemoryRouter>
    </ExchangePermissionsContext.Provider>,
  );
}

function renderCrmWithPermissions(
  permissions: Partial<ExchangePermissions>,
  ...initial: string[]
): ReturnType<typeof render> {
  return render(
    <ExchangePermissionsContext.Provider value={{ ...ALL_EDIT_PERMISSIONS, ...permissions }}>
      <MemoryRouter initialEntries={initial}>
        <LocationProbe />
        <Routes>
          <Route path="/cabinet/crm" element={<Crm />} />
          <Route path="/cabinet/crm/settings" element={<Crm />} />
          <Route path="/cabinet/crm/integrations" element={<Crm />} />
          <Route path="/cabinet/crm/:cardId" element={<Crm />} />
        </Routes>
      </MemoryRouter>
    </ExchangePermissionsContext.Provider>,
  );
}

/**
 * Оболочка кабинета ведёт себя как `Cabinet.tsx`: на каждую смену pathname
 * переводит фокус на заголовок раздела в `main`.
 */
function FocusStealingShell({ children }: { children: ReactNode }): JSX.Element {
  const { pathname } = useLocation();
  const mainRef = useRef<HTMLElement>(null);
  useEffect(() => {
    mainRef.current
      ?.querySelector<HTMLElement>('h1, [data-workspace-focus]')
      ?.focus({ preventScroll: true });
  }, [pathname]);
  return <main ref={mainRef}>{children}</main>;
}

function renderCrmInShell(...initial: string[]): ReturnType<typeof render> {
  return render(
    <MemoryRouter initialEntries={initial}>
      <LocationProbe />
      <FocusStealingShell>
        <Routes>
          <Route path="/cabinet/crm" element={<Crm />} />
          <Route path="/cabinet/crm/settings" element={<Crm />} />
          <Route path="/cabinet/crm/integrations" element={<Crm />} />
          <Route path="/cabinet/crm/:cardId" element={<Crm />} />
        </Routes>
      </FocusStealingShell>
    </MemoryRouter>,
  );
}

/** Список организации и обе карточки по их адресам. */
function listRoutes(url: string): { status: number; body: unknown } {
  if (url.endsWith('/api/crm/cards')) return { status: 200, body: [INDIVIDUAL, LEGAL] };
  if (url.endsWith(`/api/crm/cards/${INDIVIDUAL.id}`)) return { status: 200, body: INDIVIDUAL };
  if (url.endsWith(`/api/crm/cards/${LEGAL.id}`)) return { status: 200, body: LEGAL };
  return { status: 404, body: { detail: 'Карточка не найдена' } };
}

/**
 * Хранилище карточек в памяти: `GET` списка и карточки отдают текущее
 * состояние, `PATCH` применяет переданные поля и возвращает карточку.
 */
function mutableCrm(cards: TestCard[]): {
  patches: { url: string; body: Partial<TestCard> }[];
} {
  let state = cards.map((card) => ({ ...card }));
  const patches: { url: string; body: Partial<TestCard> }[] = [];
  mockFetch((url, init) => {
    const match = /\/api\/crm\/cards\/(\d+)$/.exec(url);
    if (match && init?.method === 'PATCH') {
      const id = Number(match[1]);
      const body = JSON.parse(String(init.body)) as Partial<TestCard>;
      patches.push({ url, body });
      state = state.map((card) => (card.id === id ? { ...card, ...body } : card));
      return { status: 200, body: state.find((card) => card.id === id)! };
    }
    if (match) {
      const id = Number(match[1]);
      const card = state.find((item) => item.id === id);
      if (card) return { status: 200, body: card };
      return { status: 404, body: { detail: 'Карточка не найдена' } };
    }
    if (url.endsWith('/api/crm/cards')) return { status: 200, body: state };
    return { status: 404, body: {} };
  });
  return { patches };
}

describe('список CRM', () => {
  it('показывает загрузку и карточки организации', async () => {
    mockFetch(() => ({ status: 200, body: [INDIVIDUAL, LEGAL] }));

    renderCrm('/cabinet/crm');

    expect(screen.getByText('Загружаем карточки…')).toBeInTheDocument();
    const list = await screen.findByTestId('crm-list');
    expect(list).toContainElement(screen.getByTestId('crm-card-1'));
    expect(list).toContainElement(screen.getByTestId('crm-card-2'));
    expect(screen.getByTestId('crm-card-1')).toHaveTextContent('Мария Ковальчук');
    expect(screen.getByTestId('crm-card-1')).toHaveTextContent('Без статуса');
    expect(screen.getByTestId('crm-card-2')).toHaveTextContent('ООО «Вектор Фасад»');
    expect(screen.getByTestId('crm-card-2')).toHaveTextContent(LEGAL.email!);
    expect(screen.getByTitle('2 контакта')).toHaveTextContent(/^2$/);
    // Доступное имя строки — её видимый текст: отдельный aria-label его не подменяет.
    expect(screen.getByTestId('crm-card-1')).not.toHaveAttribute('aria-label');
    expect(screen.getByTestId('crm-card-1')).toHaveAccessibleName(
      /Мария Ковальчук.*\+7 \(921\) 555-18-42.*maria@example\.com/,
    );
    expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument();
  });

  it('склоняет счётчик контактов по числу', async () => {
    mockFetch(() => ({ status: 200, body: [INDIVIDUAL] }));

    renderCrm('/cabinet/crm');

    await screen.findByTestId('crm-list');
    expect(screen.getByTitle('1 контакт')).toHaveTextContent(/^1$/);
  });

  it('показывает статус из справочника, ищет по его названию и не ищет по полю stage', async () => {
    const card = {
      ...INDIVIDUAL,
      status_id: 2,
      status_name: 'В работе',
      custom_values: { city: 'Тула' },
    };
    mockFetch(() => ({ status: 200, body: [card] }));
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');

    const tile = await screen.findByTestId('crm-card-1');
    expect(tile).toHaveTextContent('В работе');
    expect(tile.querySelector('[data-stage="В работе"]')).not.toBeNull();
    const input = screen.getByRole('searchbox');
    await user.type(input, 'в работе');
    expect(screen.getByTestId('crm-card-1')).toBeInTheDocument();
    await user.clear(input);
    await user.type(input, 'Новый');
    expect(screen.queryByTestId('crm-card-1')).toBeNull();
  });

  it('показывает пустое состояние с кнопкой добавления', async () => {
    mockFetch(() => ({ status: 200, body: [] }));

    renderCrm('/cabinet/crm');

    const empty = await screen.findByTestId('crm-empty');
    expect(empty).toHaveTextContent('Карточек пока нет');
    expect(screen.getByTestId('crm-add-empty')).toBeInTheDocument();
  });

  it('показывает ошибку загрузки и повторяет запрос', async () => {
    let calls = 0;
    mockFetch(() => {
      calls += 1;
      return calls === 1 ? { status: 500, body: {} } : { status: 200, body: [INDIVIDUAL] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');

    expect(await screen.findByTestId('crm-error')).toHaveTextContent('Запрос не удался (500)');
    // В состоянии ошибки форму не открыть: на экране ровно один crm-error.
    expect(screen.getByTestId('crm-add')).toBeDisabled();
    await user.click(screen.getByTestId('crm-add'));
    expect(screen.queryByTestId('crm-submit')).not.toBeInTheDocument();
    expect(screen.getAllByTestId('crm-error')).toHaveLength(1);
    await user.click(screen.getByTestId('crm-retry'));
    expect(await screen.findByTestId('crm-card-1')).toBeInTheDocument();
    expect(calls).toBe(2);
  });

  it('показывает активные контакты отдельно от свёрнутого архива', async () => {
    mockFetch(() => ({ status: 200, body: [INDIVIDUAL, LEGAL, ARCHIVED_INDIVIDUAL] }));
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');

    const list = await screen.findByTestId('crm-list');
    expect(within(list).getByTestId('crm-card-1')).toBeInTheDocument();
    expect(within(list).getByTestId('crm-card-2')).toBeInTheDocument();
    expect(within(list).queryByTestId('crm-card-3')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /Контакты/ })).toBeInTheDocument();
    expect(screen.getByTitle('2 контакта')).toHaveTextContent(/^2$/);

    const section = screen.getByTestId('crm-archive-section');
    expect(section).not.toHaveAttribute('open');
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (1)');
    const archivedRow = screen.getByTestId('crm-card-3');
    expect(section).toContainElement(archivedRow);
    expect(archivedRow).toHaveAttribute('data-archived', 'true');
    expect(archivedRow).toHaveTextContent('Без статуса');
    expect(archivedRow).toHaveTextContent('Елена Крылова');

    await user.click(screen.getByTestId('crm-archive-summary'));
    expect(section).toHaveAttribute('open');
  });

  it('раскрывает архив и показывает «только архив» без пустого состояния', async () => {
    mockFetch(() => ({ status: 200, body: [ARCHIVED_INDIVIDUAL, ARCHIVED_LEGAL] }));

    renderCrm('/cabinet/crm');

    expect(await screen.findByTestId('crm-empty-active')).toHaveTextContent(
      'Активных контактов нет',
    );
    expect(screen.queryByTestId('crm-empty')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-list')).not.toBeInTheDocument();
    expect(screen.getByTitle('0 контактов')).toHaveTextContent(/^0$/);
    expect(screen.getByTestId('crm-archive-section')).toHaveAttribute('open');
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (2)');
    expect(screen.getByTestId('crm-card-3')).toHaveAttribute('data-archived', 'true');
    expect(screen.getByTestId('crm-card-4')).toHaveAttribute('data-archived', 'true');
  });
});

describe('карточка CRM в правом окне поверх списка', () => {
  it('открывает карточку по клику на строку, оставляет список и закрывается кнопкой', async () => {
    mockFetch(listRoutes);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    const list = await screen.findByTestId('crm-list');
    const row = screen.getByTestId('crm-card-1');

    await user.click(row);

    await screen.findByTestId('crm-card-drawer');
    await screen.findByTestId('crm-card');
    expect(screen.getByRole('dialog')).toHaveAccessibleName(INDIVIDUAL.name);
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/1');
    // Список остался тем же смонтированным элементом, а не перерисовался заново.
    expect(screen.getByTestId('crm-list')).toBe(list);
    expect(screen.getByTestId('crm-card-1')).toHaveAttribute('aria-current', 'true');
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-card'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-card-name'),
    ).toHaveTextContent('Мария Ковальчук');
    expect(within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-card-kind')).toBeNull();
    expect(within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-edit-phone')).toHaveValue(
      '+7 (921) 555-18-42',
    );
    expect(within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-edit-email')).toHaveValue(
      'maria@example.com',
    );
    expect(within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-card-inn')).toBeNull();

    await user.click(screen.getByTestId('crm-card-drawer-close'));

    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.getByTestId('crm-list')).toBe(list);
    expect(screen.getByTestId('crm-card-1')).not.toHaveAttribute('aria-current');
  });

  it('закрывает карточку по Escape и возвращает фокус к строке списка', async () => {
    mockFetch(listRoutes);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-list');
    const row = screen.getByTestId('crm-card-2');
    row.focus();
    await user.click(row);

    await screen.findByTestId('crm-card-drawer');
    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-card-inn'),
    ).toHaveTextContent('7707083893');
    expect(screen.getByTestId('crm-list')).toBeInTheDocument();

    await user.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.getByTestId('crm-list')).toBeInTheDocument();
    await waitFor(() => expect(row).toHaveFocus());
  });

  it('оставляет фокус в окне после эффекта оболочки и удерживает Tab внутри диалога', async () => {
    mockFetch(listRoutes);
    const user = userEvent.setup();

    renderCrmInShell('/cabinet/crm');
    await screen.findByTestId('crm-list');
    await user.click(screen.getByTestId('crm-card-1'));

    await screen.findByTestId('crm-card-drawer');
    const heading = screen.getByRole('heading', { level: 1, name: 'CRM' });
    await waitFor(() =>
      expect(screen.getByTestId('crm-card-drawer').contains(document.activeElement)).toBe(true),
    );
    expect(heading).not.toHaveFocus();

    await user.tab();
    expect(screen.getByTestId('crm-card-drawer').contains(document.activeElement)).toBe(true);
    await user.tab();
    expect(screen.getByTestId('crm-card-drawer').contains(document.activeElement)).toBe(true);
  });

  it('возвращает фокус строке после закрытия, хотя оболочка переводит его на заголовок', async () => {
    mockFetch(listRoutes);
    const user = userEvent.setup();

    renderCrmInShell('/cabinet/crm');
    await screen.findByTestId('crm-list');
    const first = screen.getByTestId('crm-card-1');
    await user.click(first);
    expect(await screen.findByTestId('crm-card-drawer')).toBeInTheDocument();

    await user.click(screen.getByTestId('crm-card-drawer-close'));
    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    await waitFor(() => expect(first).toHaveFocus());

    const second = screen.getByTestId('crm-card-2');
    await user.click(second);
    expect(await screen.findByTestId('crm-card-drawer')).toBeInTheDocument();

    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    await waitFor(() => expect(second).toHaveFocus());
    expect(screen.getByRole('heading', { level: 1, name: 'CRM' })).not.toHaveFocus();
  });

  it('открывает карточку по прямому URL над списком и закрывается к списку', async () => {
    mockFetch(listRoutes);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/2');

    await screen.findByTestId('crm-card-drawer');
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/2');
    expect(await screen.findByTestId('crm-card-name')).toHaveTextContent('ООО «Вектор Фасад»');
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-card-inn'),
    ).toHaveTextContent(LEGAL.inn!);
    const list = await screen.findByTestId('crm-list');
    expect(list).toContainElement(screen.getByTestId('crm-card-1'));
    expect(list).toContainElement(screen.getByTestId('crm-card-2'));

    await user.click(screen.getByTestId('crm-card-drawer-close'));

    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.getByTestId('crm-list')).toBe(list);
  });

  it('показывает загрузку карточки внутри окна, оставляя список на месте', async () => {
    const fetch = mockFetch(listRoutes);
    const original = fetch.getMockImplementation()!;
    let complete!: (response: Response) => void;
    fetch.mockImplementation((input, init) =>
      String(input).endsWith('/crm/cards/1')
        ? new Promise<Response>((resolve) => {
            complete = resolve;
          })
        : original(input, init),
    );
    renderCrm('/cabinet/crm/1');
    expect(await screen.findByTestId('crm-card-drawer-status')).toHaveTextContent(
      'Загружаем карточку…',
    );
    const list = await screen.findByTestId('crm-list');
    complete(
      new Response(JSON.stringify(INDIVIDUAL), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-list')).toBe(list);
  });

  it('показывает ошибку загрузки карточки в окне и повторяет запрос', async () => {
    let cardCalls = 0;
    mockFetch((url) => {
      if (url.endsWith('/api/crm/cards/2')) {
        cardCalls += 1;
        return cardCalls === 1 ? { status: 500, body: {} } : { status: 200, body: LEGAL };
      }
      return { status: 200, body: [INDIVIDUAL, LEGAL] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/2');

    await screen.findByTestId('crm-card-drawer');
    expect(
      await within(screen.getByTestId('crm-card-drawer')).findByTestId('crm-card-drawer-error'),
    ).toHaveTextContent('Запрос не удался (500)');
    expect(await screen.findByTestId('crm-list')).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/2');

    await user.click(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-card-drawer-retry'),
    );

    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-card-inn'),
    ).toHaveTextContent('7707083893');
    await waitFor(() => expect(cardCalls).toBe(2));
    expect(screen.getByTestId('crm-list')).toBeInTheDocument();
  });

  it('показывает 404 в окне, не предлагает повтор и ведёт к списку', async () => {
    mockFetch((url) => {
      if (url.endsWith('/api/crm/cards/999')) {
        return { status: 404, body: { detail: 'Карточка не найдена' } };
      }
      return { status: 200, body: [INDIVIDUAL, LEGAL] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/999');

    await screen.findByTestId('crm-card-drawer');
    expect(
      await within(screen.getByTestId('crm-card-drawer')).findByTestId('crm-card-drawer-error'),
    ).toHaveTextContent('Карточка не найдена');
    expect(
      within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-card-drawer-retry'),
    ).not.toBeInTheDocument();
    expect(await screen.findByTestId('crm-list')).toBeInTheDocument();

    await user.click(within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-back'));

    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.getByTestId('crm-list')).toBeInTheDocument();
  });

  it('не смешивает test id списка и окна, если список не загрузился', async () => {
    mockFetch((url) => {
      if (url.endsWith('/api/crm/cards/2')) return { status: 200, body: LEGAL };
      if (url.endsWith('/api/crm/cards')) return { status: 500, body: {} };
      return { status: 404, body: {} };
    });

    renderCrm('/cabinet/crm/2');

    await screen.findByTestId('crm-card-drawer');
    expect(await screen.findByTestId('crm-card-name')).toHaveTextContent('ООО «Вектор Фасад»');
    expect(await screen.findByTestId('crm-error')).toHaveTextContent('Запрос не удался (500)');
    expect(screen.getAllByTestId('crm-error')).toHaveLength(1);
    expect(screen.getAllByTestId('crm-retry')).toHaveLength(1);
    expect(
      within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-error'),
    ).not.toBeInTheDocument();
  });

  it('закрытие окна заменяет запись истории, и «Назад» не открывает карточку снова', async () => {
    mockFetch(listRoutes);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-list');
    await user.click(screen.getByTestId('crm-card-1'));
    expect(await screen.findByTestId('crm-card-drawer')).toBeInTheDocument();

    await user.click(screen.getByTestId('crm-card-drawer-close'));
    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');

    await user.click(screen.getByTestId('history-back'));
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument();
  });

  it('ссылка из 404 заменяет запись истории и не возвращает на несуществующую карточку', async () => {
    mockFetch((url) => {
      if (url.endsWith('/api/crm/cards/999')) {
        return { status: 404, body: { detail: 'Карточка не найдена' } };
      }
      return { status: 200, body: [INDIVIDUAL, LEGAL] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm', '/cabinet/crm/999');

    await screen.findByTestId('crm-card-drawer');
    await within(screen.getByTestId('crm-card-drawer')).findByTestId('crm-card-drawer-error');
    await user.click(within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-back'));
    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');

    await user.click(screen.getByTestId('history-back'));
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument();
  });
});

describe('создание CRM-карточки', () => {
  it('создаёт контакт без выбора вида, отправляет поля и открывает карточку в окне', async () => {
    const requests: { url: string; body: unknown }[] = [];
    let listCalls = 0;
    const created = {
      ...INDIVIDUAL,
      id: 7,
      name: 'Мария Ковальчук',
      phone: '+7 (921) 555-18-42',
      email: null,
    };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        requests.push({ url, body: JSON.parse(String(init.body)) });
        return { status: 201, body: created };
      }
      if (url.endsWith('/api/crm/cards/7')) return { status: 200, body: created };
      if (url.endsWith('/api/crm/cards')) {
        listCalls += 1;
        return { status: 200, body: listCalls === 1 ? [] : [created] };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));

    expect(screen.queryByTestId('crm-kind-individual')).toBeNull();
    expect(screen.queryByTestId('crm-kind-legal')).toBeNull();
    expect(screen.getByTestId('crm-name')).toHaveFocus();
    expect(screen.queryByTestId('crm-inn')).not.toBeInTheDocument();
    await user.type(screen.getByTestId('crm-name'), 'Мария Ковальчук');
    await user.type(screen.getByTestId('crm-phone'), '+7 (921) 555-18-42');
    await user.type(screen.getByTestId('crm-email'), 'maria@example.com');
    await user.click(screen.getByTestId('crm-submit'));

    await screen.findByTestId('crm-card-drawer');
    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-card-name'),
    ).toHaveTextContent('Мария Ковальчук');
    expect(within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-card-kind')).toBeNull();
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/7');
    // Форма создания закрылась, а список под окном обновился без лишнего запроса.
    expect(screen.queryByTestId('crm-submit')).not.toBeInTheDocument();
    expect(await screen.findByTestId('crm-card-7')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-empty')).not.toBeInTheDocument();
    expect(listCalls).toBe(1);

    // После закрытия окна созданная карточка остаётся в списке.
    await user.click(screen.getByTestId('crm-card-drawer-close'));
    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('crm-list')).toContainElement(screen.getByTestId('crm-card-7'));
    expect(screen.queryByTestId('crm-empty')).not.toBeInTheDocument();
    expect(requests).toEqual([
      {
        url: '/api/crm/cards',
        body: {
          kind: 'individual',
          custom_values: {},
          name: 'Мария Ковальчук',
          phone: '+7 (921) 555-18-42',
          email: 'maria@example.com',
          inn: null,
          status_id: null,
        },
      },
    ]);
  });

  it('создаёт карточку с выбранным статусом из справочника', async () => {
    const requests: { url: string; body: unknown }[] = [];
    const created = {
      ...INDIVIDUAL,
      id: 8,
      status_id: 2,
      status_name: 'В работе',
      custom_values: {},
    };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        requests.push({ url, body: JSON.parse(String(init.body)) });
        return { status: 201, body: created };
      }
      if (url.endsWith('/api/crm/cards/8')) return { status: 200, body: created };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));
    await user.type(screen.getByTestId('crm-name'), 'Мария Ковальчук');
    await user.type(screen.getByTestId('crm-phone'), '+7 (921) 555-18-42');
    expect(screen.getByTestId('crm-status')).toHaveValue('');
    expect(screen.getByTestId('crm-status')).toHaveDisplayValue('Не выбрано');
    await user.selectOptions(screen.getByTestId('crm-status'), 'В работе');
    await user.click(screen.getByTestId('crm-submit'));

    await screen.findByTestId('crm-card-drawer');
    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(requests).toHaveLength(1);
    expect(requests[0].body).toMatchObject({ status_id: 2 });
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-edit-status'),
    ).toHaveValue('2');
  });

  it('показывает текст 422 под формой и не открывает карточку', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        return { status: 422, body: { detail: 'Укажите номер телефона из 10–15 цифр' } };
      }
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));
    await user.type(screen.getByTestId('crm-name'), 'Иван');
    await user.type(screen.getByTestId('crm-phone'), '555');
    await user.click(screen.getByTestId('crm-submit'));

    expect(await screen.findByTestId('crm-error')).toHaveTextContent(
      'Укажите номер телефона из 10–15 цифр',
    );
    expect(screen.getByTestId('crm-submit')).toBeEnabled();
    expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument();
  });

  it('закрывает форму по «Отмена»', async () => {
    mockFetch(() => ({ status: 200, body: [] }));
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));
    expect(screen.getByTestId('crm-submit')).toBeInTheDocument();

    await user.click(screen.getByTestId('crm-cancel'));
    expect(screen.queryByTestId('crm-submit')).not.toBeInTheDocument();
  });
});

describe('действия CRM-карточки в окне', () => {
  it('показывает действия активной карточки', async () => {
    mockFetch(listRoutes);

    renderCrm('/cabinet/crm/1');

    await screen.findByTestId('crm-card-drawer');
    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-edit-name'),
    ).toBeEnabled();
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-archive'),
    ).toHaveTextContent('В архив');
    expect(
      within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-restore'),
    ).not.toBeInTheDocument();
    expect(
      within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-card-archive-badge'),
    ).not.toBeInTheDocument();
  });

  it('показывает бейдж и восстановление на архивной карточке', async () => {
    mockFetch((url) => {
      if (url.endsWith('/api/crm/cards/3')) return { status: 200, body: ARCHIVED_INDIVIDUAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [ARCHIVED_INDIVIDUAL] };
      return { status: 404, body: {} };
    });

    renderCrm('/cabinet/crm/3');

    await screen.findByTestId('crm-card-drawer');
    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-card-archive-badge'),
    ).toHaveTextContent('Архив');
    expect(
      within(screen.getByTestId('crm-card-drawer')).getByTestId('crm-restore'),
    ).toHaveTextContent('Восстановить');
    expect(
      within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-edit'),
    ).not.toBeInTheDocument();
    expect(
      within(screen.getByTestId('crm-card-drawer')).queryByTestId('crm-archive'),
    ).not.toBeInTheDocument();
  });
});

describe('редактирование CRM-карточки', () => {
  it('предзаполняет и сохраняет физлицо, отправляя только изменённые поля', async () => {
    const { patches } = mutableCrm([INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');

    expect(screen.getByTestId('crm-card')).toBeInTheDocument();
    expect(screen.queryByText('Редактировать карточку')).toBeNull();
    expect(screen.getByTestId('crm-edit-name')).toHaveValue('Мария Ковальчук');
    expect(screen.getByTestId('crm-edit-phone')).toHaveValue('+7 (921) 555-18-42');
    expect(screen.getByTestId('crm-edit-email')).toHaveValue('maria@example.com');
    expect(screen.queryByTestId('crm-edit-inn')).not.toBeInTheDocument();
    expect(screen.getByTestId('crm-edit-submit')).toBeDisabled();

    await user.clear(screen.getByTestId('crm-edit-name'));
    await user.type(screen.getByTestId('crm-edit-name'), 'Мария Петровна Ковальчук');
    expect(screen.getByTestId('crm-edit-submit')).toBeEnabled();
    await user.click(screen.getByTestId('crm-edit-submit'));

    await waitFor(() => expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument());
    expect(patches).toEqual([
      { url: '/api/crm/cards/1', body: { name: 'Мария Петровна Ковальчук' } },
    ]);
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Петровна Ковальчук');
    await waitFor(() =>
      expect(screen.getByTestId('crm-card-1')).toHaveTextContent('Мария Петровна Ковальчук'),
    );
  });

  it('показывает ошибку 422 дословно и не закрывает модалку', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        return { status: 422, body: { detail: 'Укажите ФИО или наименование' } };
      }
      if (url.endsWith('/api/crm/cards/1')) return { status: 200, body: INDIVIDUAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [INDIVIDUAL] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.clear(screen.getByTestId('crm-edit-name'));
    await user.type(screen.getByTestId('crm-edit-name'), 'Проверка');
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Укажите ФИО или наименование',
    );
    expect(screen.getByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
  });

  it('показывает 401 и сетевой fallback при правке дословно', async () => {
    const cardRoutes = (url: string, init?: RequestInit) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        return { status: 401, body: { detail: 'Требуется авторизация' } };
      }
      if (url.endsWith('/api/crm/cards/1')) return { status: 200, body: INDIVIDUAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [INDIVIDUAL] };
      return { status: 404, body: {} };
    };
    mockFetch(cardRoutes);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Сессия завершилась. Войдите в аккаунт снова.',
    );

    await user.click(screen.getByTestId('crm-edit-cancel'));
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        throw new Error('network');
      }
      return cardRoutes(url, init);
    });
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Не удалось сохранить карточку. Проверьте соединение и попробуйте ещё раз.',
    );
  });

  it('по Escape предлагает сохранить несохранённую правку и оставляет карточку открытой при отказе', async () => {
    const { patches } = mutableCrm([INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await user.keyboard('{Escape}');
    expect(confirm).toHaveBeenCalledOnce();

    await waitFor(() => expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument());
    expect(screen.getByTestId('crm-card-drawer')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/1');
    expect(patches).toEqual([]);
  });

  it('отменяет правку без запроса', async () => {
    const { patches } = mutableCrm([INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-cancel'));

    expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument();
    expect(patches).toHaveLength(0);
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
  });

  it('отменяет несохранённый статус вместе с полями', async () => {
    const { patches } = mutableCrm([{ ...INDIVIDUAL, status_id: 1, status_name: 'Новый' }]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    expect(screen.getByTestId('crm-edit-status')).toHaveValue('1');
    await user.selectOptions(screen.getByTestId('crm-edit-status'), '2');
    expect(screen.getByTestId('crm-edit-submit')).toBeEnabled();

    await user.click(screen.getByTestId('crm-edit-cancel'));

    expect(screen.getByTestId('crm-edit-status')).toHaveValue('1');
    expect(screen.getByTestId('crm-edit-submit')).toBeDisabled();
    expect(screen.getByTestId('crm-edit-name')).toHaveValue('Мария Ковальчук');
    expect(patches).toEqual([]);
  });
});

describe('архивирование и восстановление CRM-карточки', () => {
  it('подтверждает архивацию: отмена без запроса, успех переводит в архив', async () => {
    const { patches } = mutableCrm([INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-archive'));

    expect(screen.getByTestId('crm-archive-modal')).toBeInTheDocument();
    expect(screen.getByText('Перенести «Мария Ковальчук» в архив?')).toBeInTheDocument();
    expect(screen.getByTestId('crm-archive-modal')).toHaveTextContent(
      'Карточку можно будет восстановить.',
    );
    await user.click(screen.getByTestId('crm-archive-cancel'));
    expect(screen.queryByTestId('crm-archive-modal')).not.toBeInTheDocument();
    expect(patches).toEqual([]);

    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));

    await waitFor(() => expect(screen.queryByTestId('crm-archive-modal')).not.toBeInTheDocument());
    expect(patches).toEqual([{ url: '/api/crm/cards/1', body: { is_archived: true } }]);
    expect(screen.getByTestId('crm-card-archive-badge')).toHaveTextContent('Архив');
    expect(screen.getByTestId('crm-restore')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-edit')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-archive')).not.toBeInTheDocument();

    // Список под окном пересчитал активные и архивные контакты.
    expect(await screen.findByTestId('crm-empty-active')).toHaveTextContent(
      'Активных контактов нет',
    );
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (1)');
    expect(screen.getByTestId('crm-archive-section')).toHaveAttribute('open');
    expect(screen.getByTestId('crm-card-1')).toHaveAttribute('data-archived', 'true');
    expect(screen.queryByTestId('crm-list')).not.toBeInTheDocument();
  });

  it('показывает ошибку архивации в модалке', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        return {
          status: 403,
          body: { detail: 'Доступ к разделу «CRM» отключён для вашей должности' },
        };
      }
      if (url.endsWith('/api/crm/cards/1')) return { status: 200, body: INDIVIDUAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [INDIVIDUAL] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Доступ к разделу «CRM» отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-archive-modal')).toBeInTheDocument();
    expect(screen.getByTestId('crm-edit-name')).toBeEnabled();
  });

  it('восстанавливает карточку без подтверждения', async () => {
    const { patches } = mutableCrm([ARCHIVED_INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/3');
    await screen.findByTestId('crm-card');
    expect(screen.getByTestId('crm-card-archive-badge')).toBeInTheDocument();
    await user.click(screen.getByTestId('crm-restore'));

    await waitFor(() => expect(screen.getByTestId('crm-edit-name')).toBeEnabled());
    expect(patches).toEqual([{ url: '/api/crm/cards/3', body: { is_archived: false } }]);
    expect(screen.queryByTestId('crm-card-archive-badge')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-restore')).not.toBeInTheDocument();
    expect(screen.getByTestId('crm-archive')).toBeInTheDocument();

    // Список вернул карточку в активные и убрал архивный блок.
    await waitFor(() =>
      expect(screen.getByTestId('crm-list')).toContainElement(screen.getByTestId('crm-card-3')),
    );
    expect(screen.queryByTestId('crm-archive-section')).not.toBeInTheDocument();
    expect(screen.getByTitle('1 контакт')).toHaveTextContent(/^1$/);
  });

  it('показывает ошибку восстановления в crm-edit-error', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/3') && init?.method === 'PATCH') {
        return {
          status: 403,
          body: { detail: 'Доступ к разделу «CRM» отключён для вашей должности' },
        };
      }
      if (url.endsWith('/api/crm/cards/3')) return { status: 200, body: ARCHIVED_INDIVIDUAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [ARCHIVED_INDIVIDUAL] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/3');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-restore'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Доступ к разделу «CRM» отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-card-archive-badge')).toBeInTheDocument();
    expect(screen.getByTestId('crm-restore')).toBeEnabled();
  });

  it('показывает 403 вида при правке дословно в crm-edit-error', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        return {
          status: 403,
          body: { detail: 'Доступ к карточкам физических лиц отключён для вашей должности' },
        };
      }
      if (url.endsWith('/api/crm/cards/1')) return { status: 200, body: INDIVIDUAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [INDIVIDUAL] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrmWithPermissions(
      { crm_individual: 'edit', crm_legal_entity: 'edit' },
      '/cabinet/crm/1',
    );
    await screen.findByTestId('crm-card');
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Доступ к карточкам физических лиц отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-card')).toBeInTheDocument();
  });

  it('показывает 403 вида при архивации дословно в crm-edit-error', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        return {
          status: 403,
          body: { detail: 'Доступ к карточкам физических лиц отключён для вашей должности' },
        };
      }
      if (url.endsWith('/api/crm/cards/1')) return { status: 200, body: INDIVIDUAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [INDIVIDUAL] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrmWithPermissions(
      { crm_individual: 'edit', crm_legal_entity: 'edit' },
      '/cabinet/crm/1',
    );
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Доступ к карточкам физических лиц отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-archive-modal')).toBeInTheDocument();
  });

  it('показывает 403 вида при восстановлении дословно в crm-edit-error', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/4') && init?.method === 'PATCH') {
        return {
          status: 403,
          body: { detail: 'Доступ к карточкам юридических лиц отключён для вашей должности' },
        };
      }
      if (url.endsWith('/api/crm/cards/4')) return { status: 200, body: ARCHIVED_LEGAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [ARCHIVED_LEGAL] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrmWithPermissions(
      { crm_individual: 'edit', crm_legal_entity: 'edit' },
      '/cabinet/crm/4',
    );
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-restore'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Доступ к карточкам юридических лиц отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-card-archive-badge')).toBeInTheDocument();
  });

  it('пересчитывает счётчики списка после архивации и восстановления', async () => {
    const { patches } = mutableCrm([INDIVIDUAL, ARCHIVED_INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await waitFor(() => expect(screen.getByTitle('1 контакт')).toHaveTextContent(/^1$/));
    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));
    await waitFor(() => expect(screen.queryByTestId('crm-archive-modal')).not.toBeInTheDocument());

    expect(await screen.findByTestId('crm-empty-active')).toHaveTextContent(
      'Активных контактов нет',
    );
    expect(screen.getByTitle('0 контактов')).toHaveTextContent(/^0$/);
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (2)');
    expect(screen.getByTestId('crm-archive-section')).toHaveAttribute('open');

    await user.click(screen.getByTestId('crm-restore'));
    await waitFor(() => expect(screen.getByTestId('crm-edit-name')).toBeEnabled());

    expect(await screen.findByTestId('crm-list')).toContainElement(
      screen.getByTestId('crm-card-1'),
    );
    expect(screen.getByTitle('1 контакт')).toHaveTextContent(/^1$/);
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (1)');
    expect(screen.queryByTestId('crm-empty-active')).not.toBeInTheDocument();
    expect(patches).toEqual([
      { url: '/api/crm/cards/1', body: { is_archived: true } },
      { url: '/api/crm/cards/1', body: { is_archived: false } },
    ]);
  });
});

describe('Единая карточка CRM', () => {
  it.each([true, false])(
    'показывает единую форму при доступе к контактам, право на старые записи %s',
    async (legal) => {
      mockFetch(() => ({ status: 200, body: [] }));
      renderCrmWithPermissions(
        { crm_individual: 'edit', crm_legal_entity: legal ? 'edit' : 'none' },
        '/cabinet/crm',
      );
      const user = userEvent.setup();
      await screen.findByTestId('crm-empty');
      await user.click(screen.getByTestId('crm-add'));
      expect(screen.queryByTestId('crm-kind-legal')).not.toBeInTheDocument();
      expect(screen.getByTestId('crm-name')).toBeEnabled();
      expect(screen.getByLabelText('Город')).toBeInTheDocument();
    },
  );

  it('сохраняет прежние права, не открывает создание при доступе только к старому виду', async () => {
    mockFetch(() => ({ status: 200, body: [LEGAL] }));
    renderCrmWithPermissions({ crm_individual: 'none', crm_legal_entity: 'view' }, '/cabinet/crm');
    expect(await screen.findByTestId('crm-card-2')).toHaveTextContent(LEGAL.name);
    expect(screen.queryByTestId('crm-add')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Настройки' })).toBeNull();
    expect(screen.getByTestId('crm-tab-settings')).toBeInTheDocument();
  });

  it('показывает старый ИНН и не меняет его при редактировании контакта', async () => {
    const { patches } = mutableCrm([LEGAL]);
    renderCrm('/cabinet/crm/2');
    const user = userEvent.setup();
    await user.type(await screen.findByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-submit'));
    await waitFor(() =>
      expect(patches).toEqual([{ url: '/api/crm/cards/2', body: { name: LEGAL.name + '!' } }]),
    );
    expect(screen.getByTestId('crm-card-inn')).toHaveTextContent(LEGAL.inn!);
  });

  it('сохраняет оба вида настройки одним запросом и меняет уже созданные карточки', async () => {
    let sent: typeof schema | undefined;
    mockApi((url, init) => {
      if (url.endsWith('/crm/statuses')) return { status: 200, body: statuses };
      if (url.endsWith('/crm/responsible-role')) return { status: 200, body: { role_id: null } };
      if (url.endsWith('/settings')) {
        if (init?.method === 'PUT') sent = JSON.parse(String(init.body));
        return { status: 200, body: { ...schema, ...sent } };
      }
      return { status: 200, body: [{ ...INDIVIDUAL, custom_values: { city: 'Тула' } }] };
    });
    const user = userEvent.setup();
    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-list');
    await user.click(screen.getByRole('button', { name: 'Настройки' }));
    const settings = within(screen.getByRole('dialog'));
    expect(settings.getByLabelText('Предпросмотр')).toHaveTextContent('Без статуса');
    await user.click(settings.getByRole('button', { name: /Город/ }));
    const title = settings.getByLabelText('Название поля');
    await user.clear(title);
    await user.type(title, 'Город проживания');
    await user.click(settings.getByRole('tab', { name: 'Внешняя' }));
    await user.click(settings.getByLabelText('Email'));
    await user.click(settings.getByLabelText('Город проживания'));
    await user.click(settings.getByRole('button', { name: 'Сохранить настройки' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(sent?.tile_field_ids).toEqual(['phone', 'city']);
    expect(sent?.revision).toBe(1);
    expect(sent).not.toHaveProperty('author');
    expect(screen.getByTestId('crm-card-1')).toHaveTextContent('Город проживания Тула');
    expect(screen.getByTestId('crm-card-1')).not.toHaveTextContent(INDIVIDUAL.email!);
    const input = screen.getByRole('searchbox');
    await user.type(input, 'Тула');
    expect(screen.getByTestId('crm-card-1')).toBeInTheDocument();
    await user.type(input, 'Ц');
    expect(screen.queryByTestId('crm-card-1')).toBeNull();
  });

  it('отправляет сообщение отдельно от правок и использует автора, время и историю с сервера', async () => {
    const messages: unknown[] = [];
    const history: unknown[] = [];
    let card = {
      ...INDIVIDUAL,
      status_id: 1,
      status_name: 'Новый',
      custom_values: { city: 'Клин' },
      revision: 7,
    };
    const patches: unknown[] = [];
    mockApi((url, init) => {
      if (url.endsWith('/crm/statuses')) return { status: 200, body: statuses };
      if (url.endsWith('/crm/responsible-role')) return { status: 200, body: { role_id: null } };
      if (url.endsWith('/settings')) return { status: 200, body: schema };
      if (url.endsWith('/cards')) return { status: 200, body: [card] };
      if (url.endsWith('/history')) return { status: 200, body: history };
      if (url.endsWith('/messages')) {
        messages.push(JSON.parse(String(init?.body)));
        if (messages.length === 1) return { status: 409, body: { detail: 'Повторите отправку' } };
        const entry = {
          author: 'Котов Иван Иванович',
          at: '2026-12-10T12:31:00Z',
          action: 'message',
          text: 'Звонок',
        };
        history.unshift(entry);
        return { status: 201, body: entry };
      }
      if (init?.method === 'PATCH') {
        patches.push(JSON.parse(String(init.body)));
        card = {
          ...card,
          revision: 8,
          status_id: 2,
          status_name: 'В работе',
        };
        history.unshift({
          action: 'changed',
          author: schema.author,
          at: '2026-12-10T12:32:00Z',
          field: { id: 'status', title: 'Статус', format: 'select' },
          before: 'Новый',
          after: 'В работе',
        });
      }
      return { status: 200, body: card };
    });
    const user = userEvent.setup();
    renderCrm('/cabinet/crm/1');
    const status = await screen.findByLabelText('Статус');
    await user.selectOptions(status, 'В работе');
    const input = screen.getByLabelText('Сообщение');
    await user.type(input, 'Звонок');
    const send = screen.getByRole('button', { name: 'Отправить' });
    await user.click(send);
    await screen.findByText('Повторите отправку');
    expect(input).toHaveValue('Звонок');
    await user.click(send);
    const table = await screen.findByRole('table');
    expect(table).toHaveTextContent('Котов Иван Иванович');
    expect(table).toHaveTextContent('10.12.2026');
    expect(messages).toEqual([{ text: 'Звонок' }, { text: 'Звонок' }]);
    expect(patches).toEqual([]);
    expect(status).toHaveValue('2');
    await user.click(screen.getByTestId('crm-edit-submit'));
    await waitFor(() => expect(screen.getByRole('table')).toHaveTextContent('изменено на'));
    expect(patches).toEqual([{ revision: 7, status_id: 2 }]);
    expect(screen.getByTestId('crm-card-1')).toHaveTextContent('В работе');
    expect(screen.getByRole('button', { name: 'В план заезда' })).toBeDisabled();
  });
});

describe('вкладка настроек CRM', () => {
  it('открывается на /cabinet/crm/settings и не запрашивает карточки и настройки полей', async () => {
    const requests: string[] = [];
    mockApi((url) => {
      requests.push(url);
      if (url.endsWith('/crm/statuses')) return { status: 200, body: statuses };
      if (url.endsWith('/crm/funnels')) return { status: 200, body: [] };
      if (url.endsWith('/crm/directory/roles')) return { status: 200, body: [] };
      if (url.endsWith('/crm/responsible-role')) return { status: 200, body: { role_id: null } };
      return { status: 404, body: {} };
    });

    renderCrm('/cabinet/crm/settings');

    expect(await screen.findByTestId('crm-settings-page')).toBeInTheDocument();
    expect(await screen.findByTestId('crm-statuses')).toBeInTheDocument();
    expect(screen.getByTestId('crm-tab-settings')).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByTestId('crm-settings-open')).toBeNull();
    expect(
      requests.some((url) => url.endsWith('/crm/cards') || url.endsWith('/crm/settings')),
    ).toBe(false);
    expect(screen.queryByTestId('crm-card-drawer')).toBeNull();
    expect(screen.queryByTestId('crm-integrations-open')).toBeNull();
  });

  it('переходит на вкладку «Настройки» по ссылке, не открывая карточку с id settings', async () => {
    mockFetch(() => ({ status: 200, body: [] }));
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    expect(screen.getByTestId('crm-settings-open')).toBeInTheDocument();
    await user.click(screen.getByTestId('crm-tab-settings'));

    expect(await screen.findByTestId('crm-settings-page')).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/settings');
    expect(screen.queryByTestId('crm-settings-open')).toBeNull();
    expect(screen.queryByTestId('crm-card-drawer')).toBeNull();
  });

  it('не показывает кнопку «Настройки» в шапке на вкладке «Интеграция»', async () => {
    mockApi((url) => {
      if (url.endsWith('/api/crm/connectors')) return { status: 200, body: [] };
      return { status: 404, body: {} };
    });

    renderCrm('/cabinet/crm/integrations');

    expect(await screen.findByTestId('crm-integrations-page')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-settings-open')).toBeNull();
  });
});

const DIRECTORY_EMPLOYEES = [
  { id: 11, full_name: 'Анна Смирнова', email: 'anna@example.com' },
  { id: 12, full_name: 'Пётр Иванов', email: 'petr@example.com' },
];

describe('ответственный сотрудник в карточке лида', () => {
  it('ищет сотрудников выбранной роли при создании и отправляет пару в POST', async () => {
    const posted: unknown[] = [];
    const created = {
      ...INDIVIDUAL,
      id: 7,
      responsible_user_id: 11,
      responsible_name: 'Анна Смирнова',
    };
    mockApi((url, init) => {
      if (url.endsWith('/api/crm/settings')) return { status: 200, body: schema };
      if (url.endsWith('/api/crm/statuses')) return { status: 200, body: statuses };
      if (url.endsWith('/api/crm/responsible-role')) return { status: 200, body: { role_id: 7 } };
      if (url.includes('/api/crm/directory/employees'))
        return { status: 200, body: DIRECTORY_EMPLOYEES };
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        posted.push(JSON.parse(String(init.body)));
        return { status: 201, body: created };
      }
      if (url.endsWith('/api/crm/cards/7')) return { status: 200, body: created };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [] };
      if (url.endsWith('/history')) return { status: 200, body: [] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await waitFor(() => expect(screen.getByTestId('crm-add')).toBeEnabled());
    await user.click(screen.getByTestId('crm-add'));
    await user.type(screen.getByTestId('crm-name'), 'Мария Ковальчук');
    await user.type(screen.getByTestId('crm-phone'), '+7 (921) 555-18-42');

    const search = screen.getByTestId('crm-responsible-search');
    await user.click(search);
    await user.type(search, 'анна');
    expect(screen.getByTestId('crm-responsible-option-11')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-responsible-option-12')).toBeNull();
    await user.click(screen.getByTestId('crm-responsible-option-11'));
    expect(search).toHaveValue('Анна Смирнова');
    await user.click(screen.getByTestId('crm-submit'));

    await screen.findByTestId('crm-card-drawer');
    expect(posted).toEqual([
      expect.objectContaining({
        responsible_user_id: 11,
        responsible_name: 'Анна Смирнова',
      }),
    ]);
  });

  it('правит, отменяет и очищает ответственного, отправляя только изменённую пару', async () => {
    const patches: Record<string, unknown>[] = [];
    let card: Record<string, unknown> = {
      ...INDIVIDUAL,
      revision: 4,
      responsible_user_id: 11,
      responsible_name: 'Анна Смирнова',
    };
    mockApi((url, init) => {
      if (url.endsWith('/api/crm/settings')) return { status: 200, body: schema };
      if (url.endsWith('/api/crm/statuses')) return { status: 200, body: statuses };
      if (url.endsWith('/api/crm/responsible-role')) return { status: 200, body: { role_id: 7 } };
      if (url.includes('/api/crm/directory/employees'))
        return { status: 200, body: DIRECTORY_EMPLOYEES };
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        patches.push(body);
        card = { ...card, ...body, revision: Number(card.revision) + 1 };
        return { status: 200, body: card };
      }
      if (url.endsWith('/api/crm/cards/1')) return { status: 200, body: card };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [card] };
      if (url.endsWith('/history')) return { status: 200, body: [] };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    const search = await screen.findByTestId('crm-edit-responsible-search');
    expect(search).toHaveValue('Анна Смирнова');
    expect(screen.getByTestId('crm-edit-submit')).toBeDisabled();

    await user.click(search);
    await user.type(search, 'Пётр');
    await user.click(screen.getByTestId('crm-responsible-option-12'));
    expect(screen.getByTestId('crm-edit-submit')).toBeEnabled();
    await user.click(screen.getByTestId('crm-edit-cancel'));
    expect(search).toHaveValue('Анна Смирнова');
    expect(screen.getByTestId('crm-edit-submit')).toBeDisabled();

    await user.click(search);
    await user.type(search, 'Пётр');
    await user.click(screen.getByTestId('crm-responsible-option-12'));
    await user.click(screen.getByTestId('crm-edit-submit'));
    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toMatchObject({
      responsible_user_id: 12,
      responsible_name: 'Пётр Иванов',
    });
    expect(search).toHaveValue('Пётр Иванов');

    await user.click(screen.getByTestId('crm-edit-responsible-clear'));
    await user.click(screen.getByTestId('crm-edit-submit'));
    await waitFor(() => expect(patches).toHaveLength(2));
    expect(patches[1]).toMatchObject({
      responsible_user_id: null,
      responsible_name: null,
    });
    expect(search).toHaveValue('');
  });

  it('ищет карточки в списке по имени ответственного', async () => {
    const card = {
      ...INDIVIDUAL,
      responsible_user_id: 12,
      responsible_name: 'Пётр Иванов',
    };
    mockFetch(() => ({ status: 200, body: [card] }));
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-list');
    const input = screen.getByRole('searchbox');
    await user.type(input, 'пётр');
    expect(screen.getByTestId('crm-card-1')).toBeInTheDocument();
    await user.clear(input);
    await user.type(input, 'Сидоров');
    expect(screen.queryByTestId('crm-card-1')).toBeNull();
  });
});
