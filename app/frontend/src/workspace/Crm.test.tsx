import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockFetch } from '../test/mockFetch';
import { Crm } from './Crm';

afterEach(() => vi.unstubAllGlobals());

const INDIVIDUAL = {
  id: 1,
  kind: 'individual' as const,
  name: 'Мария Ковальчук',
  phone: '+7 (921) 555-18-42',
  email: 'maria@example.com',
  inn: null,
  created_at: '2026-12-24T10:00:00Z',
};

const LEGAL = {
  id: 2,
  kind: 'legal_entity' as const,
  name: 'ООО «Вектор Фасад»',
  phone: null,
  email: 'office@example.com',
  inn: '7707083893',
  created_at: '2026-12-23T09:00:00Z',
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

  it('показывает текст 422 под формой и не переводит на карточку', async () => {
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
