import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ExchangePermissionsContext } from '../auth/exchangePermissions';
import type { ExchangePermissions } from '../auth/exchangePermissions';
import { mockFetch } from '../test/mockFetch';
import { Crm } from './Crm';

afterEach(() => vi.unstubAllGlobals());

interface TestCard {
  id: number;
  kind: 'individual' | 'legal_entity';
  name: string;
  phone: string | null;
  email: string | null;
  inn: string | null;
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
    <MemoryRouter initialEntries={initial}>
      <LocationProbe />
      <Routes>
        <Route path="/cabinet/crm" element={<Crm />} />
        <Route path="/cabinet/crm/:cardId" element={<Crm />} />
      </Routes>
    </MemoryRouter>,
  );
}

function renderCrmWithPermissions(
  permissions: Partial<ExchangePermissions>,
  ...initial: string[]
): ReturnType<typeof render> {
  return render(
    <ExchangePermissionsContext.Provider
      value={{ import_enabled: true, export_enabled: true, ...permissions }}
    >
      <MemoryRouter initialEntries={initial}>
        <LocationProbe />
        <Routes>
          <Route path="/cabinet/crm" element={<Crm />} />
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
    expect(screen.getByTestId('crm-card-1')).toHaveTextContent('Физическое лицо');
    expect(screen.getByTestId('crm-card-2')).toHaveTextContent('ООО «Вектор Фасад»');
    expect(screen.getByTestId('crm-card-2')).toHaveTextContent('7707083893');
    expect(screen.getByText('2 контакта')).toBeInTheDocument();
    // Доступное имя строки — её видимый текст: отдельный aria-label его не подменяет.
    expect(screen.getByTestId('crm-card-1')).not.toHaveAttribute('aria-label');
    expect(screen.getByTestId('crm-card-1')).toHaveAccessibleName(
      /Мария Ковальчук.*Физическое лицо.*\+7 \(921\) 555-18-42.*maria@example\.com/,
    );
    expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument();
  });

  it('склоняет счётчик контактов по числу', async () => {
    mockFetch(() => ({ status: 200, body: [INDIVIDUAL] }));

    renderCrm('/cabinet/crm');

    await screen.findByTestId('crm-list');
    expect(screen.getByText('1 контакт')).toBeInTheDocument();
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
    expect(screen.getByRole('heading', { name: 'Контакты' })).toBeInTheDocument();
    expect(screen.getByText('2 контакта')).toBeInTheDocument();

    const section = screen.getByTestId('crm-archive-section');
    expect(section).not.toHaveAttribute('open');
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (1)');
    const archivedRow = screen.getByTestId('crm-card-3');
    expect(section).toContainElement(archivedRow);
    expect(archivedRow).toHaveAttribute('data-archived', 'true');
    expect(archivedRow).toHaveTextContent('Архив');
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
    expect(screen.getByText('0 контактов')).toBeInTheDocument();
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

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(drawer).toHaveAttribute('role', 'dialog');
    expect(drawer).toHaveAccessibleName('Карточка CRM');
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/1');
    // Список остался тем же смонтированным элементом, а не перерисовался заново.
    expect(screen.getByTestId('crm-list')).toBe(list);
    expect(screen.getByTestId('crm-card-1')).toHaveAttribute('aria-current', 'true');
    expect(within(drawer).getByTestId('crm-card')).toBeInTheDocument();
    expect(within(drawer).getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
    expect(within(drawer).getByTestId('crm-card-kind')).toHaveTextContent('Физическое лицо');
    expect(within(drawer).getByTestId('crm-card-phone')).toHaveTextContent('+7 (921) 555-18-42');
    expect(within(drawer).getByTestId('crm-card-email')).toHaveTextContent('maria@example.com');
    expect(within(drawer).getByTestId('crm-card-inn')).toHaveTextContent('Не указан');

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

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(await within(drawer).findByTestId('crm-card')).toBeInTheDocument();
    expect(within(drawer).getByTestId('crm-card-inn')).toHaveTextContent('7707083893');
    expect(screen.getByTestId('crm-list')).toBeInTheDocument();

    await user.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.getByTestId('crm-list')).toBeInTheDocument();
    expect(row).toHaveFocus();
  });

  it('оставляет фокус в окне после эффекта оболочки и удерживает Tab внутри диалога', async () => {
    mockFetch(listRoutes);
    const user = userEvent.setup();

    renderCrmInShell('/cabinet/crm');
    await screen.findByTestId('crm-list');
    await user.click(screen.getByTestId('crm-card-1'));

    const drawer = await screen.findByTestId('crm-card-drawer');
    const heading = screen.getByRole('heading', { level: 1, name: 'CRM' });
    await waitFor(() => expect(drawer).toHaveFocus());
    expect(heading).not.toHaveFocus();

    await user.tab();
    expect(drawer.contains(document.activeElement)).toBe(true);
    await user.tab();
    expect(drawer.contains(document.activeElement)).toBe(true);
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

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/2');
    expect(await within(drawer).findByTestId('crm-card-name')).toHaveTextContent(
      'ООО «Вектор Фасад»',
    );
    expect(within(drawer).getByTestId('crm-card-kind')).toHaveTextContent('Юридическое лицо');
    const list = await screen.findByTestId('crm-list');
    expect(list).toContainElement(screen.getByTestId('crm-card-1'));
    expect(list).toContainElement(screen.getByTestId('crm-card-2'));

    await user.click(screen.getByTestId('crm-card-drawer-close'));

    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.getByTestId('crm-list')).toBe(list);
  });

  it('показывает загрузку карточки внутри окна, оставляя список на месте', async () => {
    mockFetch(listRoutes);

    renderCrm('/cabinet/crm/1');

    const drawer = screen.getByTestId('crm-card-drawer');
    expect(within(drawer).getByTestId('crm-card-drawer-status')).toHaveTextContent(
      'Загружаем карточку…',
    );
    // У списка и окна разные test id: в документе не два crm-status одновременно.
    expect(screen.getAllByTestId('crm-status')).toHaveLength(1);
    expect(screen.getByTestId('crm-page')).toBeInTheDocument();
    expect(await screen.findByTestId('crm-list')).toBeInTheDocument();
    expect(await within(drawer).findByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-list')).toBeInTheDocument();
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

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(await within(drawer).findByTestId('crm-card-drawer-error')).toHaveTextContent(
      'Запрос не удался (500)',
    );
    expect(await screen.findByTestId('crm-list')).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/2');

    await user.click(within(drawer).getByTestId('crm-card-drawer-retry'));

    expect(await within(drawer).findByTestId('crm-card')).toBeInTheDocument();
    expect(within(drawer).getByTestId('crm-card-inn')).toHaveTextContent('7707083893');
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

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(await within(drawer).findByTestId('crm-card-drawer-error')).toHaveTextContent(
      'Карточка не найдена',
    );
    expect(within(drawer).queryByTestId('crm-card-drawer-retry')).not.toBeInTheDocument();
    expect(await screen.findByTestId('crm-list')).toBeInTheDocument();

    await user.click(within(drawer).getByTestId('crm-back'));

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

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(await within(drawer).findByTestId('crm-card-name')).toHaveTextContent(
      'ООО «Вектор Фасад»',
    );
    expect(await screen.findByTestId('crm-error')).toHaveTextContent('Запрос не удался (500)');
    expect(screen.getAllByTestId('crm-error')).toHaveLength(1);
    expect(screen.getAllByTestId('crm-retry')).toHaveLength(1);
    expect(within(drawer).queryByTestId('crm-error')).not.toBeInTheDocument();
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

    const drawer = await screen.findByTestId('crm-card-drawer');
    await within(drawer).findByTestId('crm-card-drawer-error');
    await user.click(within(drawer).getByTestId('crm-back'));
    await waitFor(() => expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument());
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');

    await user.click(screen.getByTestId('history-back'));
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm');
    expect(screen.queryByTestId('crm-card-drawer')).not.toBeInTheDocument();
  });
});

describe('создание CRM-карточки', () => {
  it('по умолчанию выбирает физлицо, отправляет поля и открывает карточку в окне', async () => {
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

    expect(screen.getByTestId('crm-kind-individual')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('crm-kind-legal')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByTestId('crm-name')).toHaveFocus();
    expect(screen.queryByTestId('crm-inn')).not.toBeInTheDocument();
    await user.type(screen.getByTestId('crm-name'), 'Мария Ковальчук');
    await user.type(screen.getByTestId('crm-phone'), '+7 (921) 555-18-42');
    await user.type(screen.getByTestId('crm-email'), 'maria@example.com');
    await user.click(screen.getByTestId('crm-submit'));

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(await within(drawer).findByTestId('crm-card')).toBeInTheDocument();
    expect(within(drawer).getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
    expect(within(drawer).getByTestId('crm-card-kind')).toHaveTextContent('Физическое лицо');
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/7');
    // Форма создания закрылась, а список под окном перезагрузился с новой карточкой.
    expect(screen.queryByTestId('crm-submit')).not.toBeInTheDocument();
    expect(await screen.findByTestId('crm-card-7')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-empty')).not.toBeInTheDocument();
    expect(listCalls).toBe(2);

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
          name: 'Мария Ковальчук',
          phone: '+7 (921) 555-18-42',
          email: 'maria@example.com',
          inn: null,
        },
      },
    ]);
  });

  it('показывает поле ИНН для юрлица и отправляет его', async () => {
    const requests: unknown[] = [];
    const created = { ...LEGAL, id: 9, phone: null, email: null };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        requests.push(JSON.parse(String(init.body)));
        return { status: 201, body: created };
      }
      if (url.endsWith('/api/crm/cards/9')) return { status: 200, body: created };
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));
    await user.click(screen.getByTestId('crm-kind-legal'));

    expect(screen.getByTestId('crm-kind-legal')).toHaveAttribute('aria-pressed', 'true');
    await user.type(screen.getByTestId('crm-name'), 'ООО «Вектор Фасад»');
    await user.type(screen.getByTestId('crm-inn'), '7707083893');
    await user.click(screen.getByTestId('crm-submit'));

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(await within(drawer).findByTestId('crm-card')).toBeInTheDocument();
    expect(within(drawer).getByTestId('crm-card-kind')).toHaveTextContent('Юридическое лицо');
    expect(within(drawer).getByTestId('crm-card-inn')).toHaveTextContent('7707083893');
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/9');
    expect(requests).toEqual([
      {
        kind: 'legal_entity',
        name: 'ООО «Вектор Фасад»',
        phone: null,
        email: null,
        inn: '7707083893',
      },
    ]);
  });

  it('показывает текст 422 под формой и не открывает карточку', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        return { status: 422, body: { detail: 'Укажите телефон для физического лица' } };
      }
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));
    await user.type(screen.getByTestId('crm-name'), 'Иван');
    await user.click(screen.getByTestId('crm-submit'));

    expect(await screen.findByTestId('crm-error')).toHaveTextContent(
      'Укажите телефон для физического лица',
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

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(await within(drawer).findByTestId('crm-card')).toBeInTheDocument();
    expect(within(drawer).getByTestId('crm-edit')).toHaveTextContent('Редактировать');
    expect(within(drawer).getByTestId('crm-archive')).toHaveTextContent('В архив');
    expect(within(drawer).queryByTestId('crm-restore')).not.toBeInTheDocument();
    expect(within(drawer).queryByTestId('crm-card-archive-badge')).not.toBeInTheDocument();
  });

  it('показывает бейдж и восстановление на архивной карточке', async () => {
    mockFetch((url) => {
      if (url.endsWith('/api/crm/cards/3')) return { status: 200, body: ARCHIVED_INDIVIDUAL };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [ARCHIVED_INDIVIDUAL] };
      return { status: 404, body: {} };
    });

    renderCrm('/cabinet/crm/3');

    const drawer = await screen.findByTestId('crm-card-drawer');
    expect(await within(drawer).findByTestId('crm-card')).toBeInTheDocument();
    expect(within(drawer).getByTestId('crm-card-archive-badge')).toHaveTextContent('Архив');
    expect(within(drawer).getByTestId('crm-restore')).toHaveTextContent('Восстановить');
    expect(within(drawer).queryByTestId('crm-edit')).not.toBeInTheDocument();
    expect(within(drawer).queryByTestId('crm-archive')).not.toBeInTheDocument();
  });
});

describe('редактирование CRM-карточки', () => {
  it('предзаполняет и сохраняет физлицо, отправляя только изменённые поля', async () => {
    const { patches } = mutableCrm([INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));

    expect(screen.getByTestId('crm-edit-modal')).toBeInTheDocument();
    expect(screen.getByText('Редактировать карточку')).toBeInTheDocument();
    expect(screen.getByTestId('crm-edit-kind')).toHaveTextContent('Физическое лицо');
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

  it('предзаполняет и сохраняет юрлицо с ИНН', async () => {
    const { patches } = mutableCrm([LEGAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/2');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));

    expect(screen.getByTestId('crm-edit-kind')).toHaveTextContent('Юридическое лицо');
    expect(screen.getByTestId('crm-edit-name')).toHaveValue('ООО «Вектор Фасад»');
    expect(screen.getByTestId('crm-edit-inn')).toHaveValue('7707083893');
    expect(screen.getByTestId('crm-edit-phone')).toHaveValue('');
    expect(screen.getByTestId('crm-edit-email')).toHaveValue('office@example.com');
    expect(screen.getByTestId('crm-edit-submit')).toBeDisabled();

    await user.clear(screen.getByTestId('crm-edit-inn'));
    await user.type(screen.getByTestId('crm-edit-inn'), '7707083894');
    await user.click(screen.getByTestId('crm-edit-submit'));

    await waitFor(() => expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument());
    expect(patches).toEqual([{ url: '/api/crm/cards/2', body: { inn: '7707083894' } }]);
    expect(screen.getByTestId('crm-card-inn')).toHaveTextContent('7707083894');
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('ООО «Вектор Фасад»');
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
    await user.click(screen.getByTestId('crm-edit'));
    await user.clear(screen.getByTestId('crm-edit-name'));
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Укажите ФИО или наименование',
    );
    expect(screen.getByTestId('crm-edit-modal')).toBeInTheDocument();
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
    await user.click(screen.getByTestId('crm-edit'));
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
    await user.click(screen.getByTestId('crm-edit'));
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Не удалось сохранить карточку. Проверьте соединение и попробуйте ещё раз.',
    );
  });

  it('закрывает по Escape только модалку правки, оставляя карточку в окне', async () => {
    const { patches } = mutableCrm([INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    // Клик мимо поля уводит фокус на body: вложенный диалог всё равно
    // должен закрыть только свой обработчик Esc.
    await user.click(screen.getByText('Редактировать карточку'));
    (document.activeElement as HTMLElement | null)?.blur();
    expect(document.body).toHaveFocus();

    await user.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument());
    expect(screen.getByTestId('crm-card-drawer')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
    expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/1');
    expect(patches).toEqual([]);
  });

  it('закрывает модалку правки по «Отмена» без запроса', async () => {
    const { patches } = mutableCrm([INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-cancel'));

    expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument();
    expect(patches).toHaveLength(0);
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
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
      'Карточка уйдёт в архив. Данные сохранятся, восстановить можно в любой момент.',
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

    expect(await screen.findByTestId('crm-archive-error')).toHaveTextContent(
      'Доступ к разделу «CRM» отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-archive-modal')).toBeInTheDocument();
    expect(screen.getByTestId('crm-edit')).toBeInTheDocument();
  });

  it('восстанавливает карточку без подтверждения', async () => {
    const { patches } = mutableCrm([ARCHIVED_INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/3');
    await screen.findByTestId('crm-card');
    expect(screen.getByTestId('crm-card-archive-badge')).toBeInTheDocument();
    await user.click(screen.getByTestId('crm-restore'));

    await waitFor(() => expect(screen.getByTestId('crm-edit')).toBeInTheDocument());
    expect(patches).toEqual([{ url: '/api/crm/cards/3', body: { is_archived: false } }]);
    expect(screen.queryByTestId('crm-card-archive-badge')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-restore')).not.toBeInTheDocument();
    expect(screen.getByTestId('crm-archive')).toBeInTheDocument();

    // Список вернул карточку в активные и убрал архивный блок.
    await waitFor(() =>
      expect(screen.getByTestId('crm-list')).toContainElement(screen.getByTestId('crm-card-3')),
    );
    expect(screen.queryByTestId('crm-archive-section')).not.toBeInTheDocument();
    expect(screen.getByText('1 контакт')).toBeInTheDocument();
  });

  it('показывает ошибку восстановления в crm-action-error', async () => {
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

    expect(await screen.findByTestId('crm-action-error')).toHaveTextContent(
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
      { crm_individual_enabled: true, crm_legal_entity_enabled: true },
      '/cabinet/crm/1',
    );
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Доступ к карточкам физических лиц отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-edit-modal')).toBeInTheDocument();
  });

  it('показывает 403 вида при архивации дословно в crm-archive-error', async () => {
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
      { crm_individual_enabled: true, crm_legal_entity_enabled: true },
      '/cabinet/crm/1',
    );
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));

    expect(await screen.findByTestId('crm-archive-error')).toHaveTextContent(
      'Доступ к карточкам физических лиц отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-archive-modal')).toBeInTheDocument();
  });

  it('показывает 403 вида при восстановлении дословно в crm-action-error', async () => {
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
      { crm_individual_enabled: true, crm_legal_entity_enabled: true },
      '/cabinet/crm/4',
    );
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-restore'));

    expect(await screen.findByTestId('crm-action-error')).toHaveTextContent(
      'Доступ к карточкам юридических лиц отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-card-archive-badge')).toBeInTheDocument();
  });

  it('пересчитывает счётчики списка после архивации и восстановления', async () => {
    const { patches } = mutableCrm([INDIVIDUAL, ARCHIVED_INDIVIDUAL]);
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await waitFor(() => expect(screen.getByText('1 контакт')).toBeInTheDocument());
    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));
    await waitFor(() => expect(screen.queryByTestId('crm-archive-modal')).not.toBeInTheDocument());

    expect(await screen.findByTestId('crm-empty-active')).toHaveTextContent(
      'Активных контактов нет',
    );
    expect(screen.getByText('0 контактов')).toBeInTheDocument();
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (2)');
    expect(screen.getByTestId('crm-archive-section')).toHaveAttribute('open');

    await user.click(screen.getByTestId('crm-restore'));
    await waitFor(() => expect(screen.getByTestId('crm-edit')).toBeInTheDocument());

    expect(await screen.findByTestId('crm-list')).toContainElement(
      screen.getByTestId('crm-card-1'),
    );
    expect(screen.getByText('1 контакт')).toBeInTheDocument();
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (1)');
    expect(screen.queryByTestId('crm-empty-active')).not.toBeInTheDocument();
    expect(patches).toEqual([
      { url: '/api/crm/cards/1', body: { is_archived: true } },
      { url: '/api/crm/cards/1', body: { is_archived: false } },
    ]);
  });
});

describe('права на виды CRM', () => {
  const KIND_CASES: [string, Partial<ExchangePermissions>, string, string][] = [
    [
      'оба вида',
      { crm_individual_enabled: true, crm_legal_entity_enabled: true },
      'Карточки физических и юридических лиц',
      'Добавьте первую карточку физического или юридического лица.',
    ],
    [
      'только физлица',
      { crm_individual_enabled: true, crm_legal_entity_enabled: false },
      'Карточки физических лиц',
      'Добавьте первую карточку физического лица.',
    ],
    [
      'только юрлица',
      { crm_individual_enabled: false, crm_legal_entity_enabled: true },
      'Карточки юридических лиц',
      'Добавьте первую карточку юридического лица.',
    ],
  ];

  it.each(KIND_CASES)(
    'подзаголовок и пустой текст соответствуют доступным видам (%s)',
    async (_label, rights, subtitle, emptyText) => {
      mockFetch(() => ({ status: 200, body: [] }));

      renderCrmWithPermissions(rights, '/cabinet/crm');

      const empty = await screen.findByTestId('crm-empty');
      expect(screen.getByText(subtitle)).toBeInTheDocument();
      expect(empty).toHaveTextContent(emptyText);
    },
  );

  it('при праве только физлица форма показывает только кнопку физлица и отправляет individual', async () => {
    const requests: unknown[] = [];
    const created = { ...INDIVIDUAL, id: 7 };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        requests.push(JSON.parse(String(init.body)));
        return { status: 201, body: created };
      }
      if (url.endsWith('/api/crm/cards/7')) return { status: 200, body: created };
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrmWithPermissions(
      { crm_individual_enabled: true, crm_legal_entity_enabled: false },
      '/cabinet/crm',
    );
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));

    expect(screen.getByTestId('crm-kind-individual')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByTestId('crm-kind-legal')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-inn')).not.toBeInTheDocument();
    await user.type(screen.getByTestId('crm-name'), 'Мария Ковальчук');
    await user.type(screen.getByTestId('crm-phone'), '+7 (921) 555-18-42');
    await user.click(screen.getByTestId('crm-submit'));

    await screen.findByTestId('crm-card-drawer');
    expect(requests).toEqual([
      {
        kind: 'individual',
        name: 'Мария Ковальчук',
        phone: '+7 (921) 555-18-42',
        email: null,
        inn: null,
      },
    ]);
  });

  it('при праве только юрлица форма показывает только юрлицо и ИНН сразу', async () => {
    const requests: unknown[] = [];
    const created = { ...LEGAL, id: 9 };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        requests.push(JSON.parse(String(init.body)));
        return { status: 201, body: created };
      }
      if (url.endsWith('/api/crm/cards/9')) return { status: 200, body: created };
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrmWithPermissions(
      { crm_individual_enabled: false, crm_legal_entity_enabled: true },
      '/cabinet/crm',
    );
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));

    expect(screen.getByTestId('crm-kind-legal')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByTestId('crm-kind-individual')).not.toBeInTheDocument();
    expect(screen.getByTestId('crm-inn')).toBeInTheDocument();
    await user.type(screen.getByTestId('crm-name'), 'ООО «Вектор Фасад»');
    await user.type(screen.getByTestId('crm-inn'), '7707083893');
    await user.type(screen.getByTestId('crm-email'), 'office@example.com');
    await user.click(screen.getByTestId('crm-submit'));

    await screen.findByTestId('crm-card-drawer');
    expect(requests).toEqual([
      {
        kind: 'legal_entity',
        name: 'ООО «Вектор Фасад»',
        phone: null,
        email: 'office@example.com',
        inn: '7707083893',
      },
    ]);
  });

  it('при обоих правах форма оставляет обе кнопки и позволяет выбрать юрлицо', async () => {
    mockFetch(() => ({ status: 200, body: [] }));
    const user = userEvent.setup();

    renderCrmWithPermissions(
      { crm_individual_enabled: true, crm_legal_entity_enabled: true },
      '/cabinet/crm',
    );
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));

    expect(screen.getByTestId('crm-kind-individual')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('crm-kind-legal')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByTestId('crm-inn')).not.toBeInTheDocument();
    await user.click(screen.getByTestId('crm-kind-legal'));
    expect(screen.getByTestId('crm-kind-legal')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('crm-kind-individual')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByTestId('crm-inn')).toBeInTheDocument();
  });

  it.each([
    [
      'физлицами',
      { crm_individual_enabled: true, crm_legal_entity_enabled: false },
      LEGAL,
      'Доступ к карточкам юридических лиц отключён для вашей должности',
    ],
    [
      'юрлицами',
      { crm_individual_enabled: false, crm_legal_entity_enabled: true },
      INDIVIDUAL,
      'Доступ к карточкам физических лиц отключён для вашей должности',
    ],
  ])(
    'прямой адрес карточки запрещённого вида показывает 403 (%s) без повтора',
    async (_label, rights, card, detail) => {
      mockFetch((url) => {
        if (url.endsWith(`/api/crm/cards/${card.id}`)) {
          return { status: 403, body: { detail } };
        }
        if (url.endsWith('/api/crm/cards')) return { status: 200, body: [card] };
        return { status: 404, body: {} };
      });

      renderCrmWithPermissions(rights, `/cabinet/crm/${card.id}`);

      const drawer = await screen.findByTestId('crm-card-drawer');
      expect(await within(drawer).findByTestId('crm-card-drawer-error')).toHaveTextContent(detail);
      expect(within(drawer).queryByTestId('crm-card-drawer-retry')).not.toBeInTheDocument();
      expect(within(drawer).queryByTestId('crm-card')).not.toBeInTheDocument();
    },
  );
});
