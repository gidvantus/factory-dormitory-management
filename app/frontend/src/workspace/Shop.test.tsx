import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '../api/client';
import type { Invoice } from '../api/client';
import { ExchangePermissionsContext } from '../auth/exchangePermissions';
import type { ExchangePermissions } from '../auth/exchangePermissions';
import { callsTo, mockFetch } from '../test/mockFetch';
import type { MockHandler, MockResponse } from '../test/mockFetch';
import { ALL_EDIT_PERMISSIONS } from '../test/renderWithExchangePermissions';
import { Shop } from './Shop';
import { SolutionsProvider } from './SolutionsProvider';

/**
 * Решение каталога: цена и подпись цены приходят с сервера.
 *
 * `period` в ответе всегда `once` (#195): своего срока у решения нет, а
 * `expires_at` — конец действующего тарифа организации, не срок права.
 */
const SOLUTION = {
  id: 7,
  code: 'push_notifications',
  name: 'Push-уведомления',
  description: 'Сообщения о событиях, которые вас касаются',
  amount: '500.00',
  currency: 'RUB',
  period: 'once',
  price_label: '500 ₽ разово',
  is_owned: false,
  expires_at: null,
};

/** Счёт за решение: сервер отвечает им на покупку. */
const INVOICE: MockResponse = {
  status: 201,
  body: {
    id: 11,
    number: 'СЧ-2026-11',
    status: 'new',
    status_label: 'Новый',
    item_kind: 'solution',
    amount: '500.00',
    currency: 'RUB',
    amount_label: '500 ₽ разово',
    tariff_name: 'Push-уведомления',
    tariff_period: 'once',
    buyer_name: 'ООО «Домовой»',
    buyer_inn: '7701234567',
    buyer_kpp: null,
    buyer_ogrn: null,
    buyer_address: null,
    has_act: false,
    can_manage: true,
    paid_at: null,
    created_at: '2026-01-01T00:00:00Z',
  },
};

const NOT_FOUND: MockResponse = { status: 404, body: { detail: 'Не найдено' } };

/**
 * Строка каталога «Дополнительные сотрудники»: места докупаются отдельным
 * предметом счёта, поэтому это не право доступа — цены за место и количества.
 */
const SEATS_SOLUTION = {
  id: 12,
  code: 'extra_member',
  name: 'Дополнительные сотрудники',
  description: 'Каждый дополнительный сотрудник сверх мест тарифа.',
  amount: '900.00',
  currency: 'RUB',
  period: 'once',
  price_label: '900 ₽ разово',
  is_owned: false,
  expires_at: null,
};

/** Счёт за три места: количество и сумму считает сервер. */
const SEATS_INVOICE: MockResponse = {
  status: 201,
  body: {
    id: 12,
    number: 'СЧ-2026-12',
    status: 'new',
    status_label: 'Новый',
    item_kind: 'seats',
    quantity: 3,
    amount: '2700.00',
    currency: 'RUB',
    amount_label: '2 700 ₽ разово',
    tariff_name: 'Дополнительные сотрудники',
    tariff_period: 'once',
    buyer_name: 'ООО «Домовой»',
    buyer_inn: '7701234567',
    buyer_kpp: null,
    buyer_ogrn: null,
    buyer_address: null,
    has_act: false,
    can_manage: true,
    paid_at: null,
    created_at: '2026-01-01T00:00:00Z',
  },
};

/** Магазин без сессии: каталог мокается отдельно, всё остальное — 404. */
function shopRoutes(catalog: MockResponse, purchase: MockResponse = INVOICE): MockHandler {
  return (url, init) => {
    if (url.endsWith('/api/solutions')) return catalog;
    if (url.endsWith('/api/billing/invoices') && init?.method === 'POST') return purchase;
    return NOT_FOUND;
  };
}

/**
 * Магазин целиком: провайдер отдаёт права организации, маршрут документов —
 * цель перехода после покупки.
 */
function renderShop(
  handler: MockHandler,
  permissions: ExchangePermissions = {},
): ReturnType<typeof mockFetch> {
  const fetchMock = mockFetch(handler);
  render(
    <MemoryRouter initialEntries={['/cabinet/shop']}>
      <ExchangePermissionsContext.Provider value={{ ...ALL_EDIT_PERMISSIONS, ...permissions }}>
        <SolutionsProvider>
          <Routes>
            <Route path="/cabinet/shop" element={<Shop />} />
            <Route path="/cabinet/documents" element={<p>Страница документов</p>} />
            <Route path="/cabinet/notifications" element={<p>Настройки уведомлений</p>} />
          </Routes>
        </SolutionsProvider>
      </ExchangePermissionsContext.Provider>
    </MemoryRouter>,
  );
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('магазин улучшений', () => {
  it('показывает карточку решения с ценой и описанием от сервера', async () => {
    renderShop(shopRoutes({ status: 200, body: { items: [SOLUTION] } }));

    const card = await screen.findByTestId('solution-card');
    expect(within(card).getByTestId('solution-name')).toHaveTextContent('Push-уведомления');
    // Цену собирает сервер: страница показывает `price_label` как есть.
    expect(within(card).getByTestId('solution-price')).toHaveTextContent('500 ₽ разово');
    // Подпись над ценой говорит, в каком сроке живёт решение (#195).
    expect(within(card).getByText('В рамках действующего тарифа')).toBeInTheDocument();
    expect(within(card).getByTestId('solution-description')).toHaveTextContent(
      'Сообщения о событиях, которые вас касаются',
    );
    expect(within(card).getByTestId('solution-buy')).toBeInTheDocument();
    expect(within(card).getByTestId('solution-push-example')).toHaveTextContent(
      'Пример уведомления',
    );
    expect(
      within(card).queryByRole('link', { name: 'Настроить уведомления' }),
    ).not.toBeInTheDocument();
    // Права нет — метки «Подключено» и срока быть не должно.
    expect(screen.queryByTestId('solution-owned')).not.toBeInTheDocument();
    expect(screen.queryByTestId('solution-expiry')).not.toBeInTheDocument();
  });

  it('не показывает кнопок покупки при праве магазина только на просмотр', async () => {
    renderShop(shopRoutes({ status: 200, body: { items: [SOLUTION, SEATS_SOLUTION] } }), {
      shop: 'view',
    });

    const cards = await screen.findAllByTestId('solution-card');
    expect(cards).toHaveLength(2);
    expect(screen.queryByTestId('solution-buy')).not.toBeInTheDocument();
    expect(screen.queryByTestId('seats-buy')).not.toBeInTheDocument();
    expect(screen.queryByTestId('seats-quantity')).not.toBeInTheDocument();
  });

  it('показывает загрузку, пока каталог не ответил', () => {
    renderShop(shopRoutes({ status: 200, body: { items: [SOLUTION] } }));

    expect(screen.getByTestId('shop-loading')).toBeInTheDocument();
  });

  it('объясняет пустой каталог', async () => {
    renderShop(shopRoutes({ status: 200, body: { items: [] } }));

    expect(await screen.findByTestId('shop-empty')).toHaveTextContent(
      'Решения ещё не опубликованы',
    );
    expect(screen.queryByTestId('solution-card')).not.toBeInTheDocument();
  });

  it('на ошибке каталога показывает повтор, который перечитывает список', async () => {
    const user = userEvent.setup();
    let attempt = 0;
    const fetchMock = renderShop((url) => {
      if (url.endsWith('/api/solutions')) {
        attempt += 1;
        return attempt === 1
          ? { status: 500, body: { detail: 'Ошибка' } }
          : { status: 200, body: { items: [SOLUTION] } };
      }
      return NOT_FOUND;
    });

    expect(await screen.findByTestId('shop-error')).toBeInTheDocument();

    await user.click(screen.getByTestId('shop-retry'));

    expect(await screen.findByTestId('solution-card')).toBeInTheDocument();
    expect(callsTo(fetchMock, '/api/solutions')).toHaveLength(2);
  });

  it('заводит счёт за решение и уводит в «Документы»', async () => {
    const user = userEvent.setup();
    const fetchMock = renderShop(shopRoutes({ status: 200, body: { items: [SOLUTION] } }));

    await user.click(await screen.findByTestId('solution-buy'));

    expect(await screen.findByText('Страница документов')).toBeInTheDocument();
    const calls = callsTo(fetchMock, '/api/billing/invoices');
    expect(calls).toHaveLength(1);
    // В теле — именно предмет-решение: счёт за тариф выставляется другой ручкой.
    expect(JSON.parse(String((calls[0][1] as RequestInit).body))).toEqual({ solution_id: 7 });
  });

  it('показывает отказ сервера на покупке и не уводит со страницы', async () => {
    const user = userEvent.setup();
    renderShop(
      shopRoutes(
        { status: 200, body: { items: [SOLUTION] } },
        // Контрактный отказ #195: покупка решения без действующего тарифа.
        { status: 409, body: { detail: 'Купить решение можно после оплаты тарифа' } },
      ),
    );

    await user.click(await screen.findByTestId('solution-buy'));

    expect(await screen.findByTestId('shop-buy-error')).toHaveTextContent(
      'Купить решение можно после оплаты тарифа',
    );
    expect(screen.getByTestId('shop-page')).toBeInTheDocument();
    expect(screen.queryByText('Страница документов')).not.toBeInTheDocument();
  });

  it('показывает повторную покупку отказом «Решение уже подключено» дословно', async () => {
    const user = userEvent.setup();
    renderShop(
      shopRoutes(
        { status: 200, body: { items: [SOLUTION] } },
        { status: 409, body: { detail: 'Решение уже подключено' } },
      ),
    );

    await user.click(await screen.findByTestId('solution-buy'));

    // Текст отказа принадлежит серверу: экран его не переписывает.
    expect(await screen.findByTestId('shop-buy-error')).toHaveTextContent('Решение уже подключено');
  });

  it('у подключённого решения нет кнопок, а сроком показан конец тарифа', async () => {
    const fetchMock = renderShop(
      shopRoutes({
        status: 200,
        body: {
          items: [{ ...SOLUTION, is_owned: true, expires_at: '2026-12-31T10:00:00Z' }],
        },
      }),
    );

    const card = await screen.findByTestId('solution-card');
    expect(card).toHaveAttribute('data-owned', 'true');
    expect(within(card).getByTestId('solution-owned')).toHaveTextContent('Подключено');
    // Своего срока у права нет: подпись называет тариф и показывает его конец.
    const expiry = within(card).getByTestId('solution-expiry');
    expect(expiry).toHaveTextContent('Действует, пока действует тариф');
    expect(expiry).toHaveTextContent('31.12.2026');
    // Ни «Купить», ни «Продлить»: купленное решение второй раз не продаётся.
    expect(within(card).queryByTestId('solution-buy')).not.toBeInTheDocument();
    expect(within(card).queryByRole('button', { name: /Продлить/ })).not.toBeInTheDocument();
    expect(callsTo(fetchMock, '/api/billing/invoices')).toHaveLength(0);
  });

  it('пишет «Действует, пока действует тариф» без даты у бессрочного тарифа', async () => {
    renderShop(
      shopRoutes({
        status: 200,
        body: { items: [{ ...SOLUTION, is_owned: true, expires_at: null }] },
      }),
    );

    const expiry = await screen.findByTestId('solution-expiry');
    expect(expiry).toHaveTextContent('Действует, пока действует тариф');
    // Даты нет — и подписи «до» тоже: выдумывать срок не из чего.
    expect(expiry).not.toHaveTextContent('до');
  });

  it('у подключённого решения нет ссылки «Настроить уведомления»', async () => {
    renderShop(
      shopRoutes({
        status: 200,
        body: { items: [{ ...SOLUTION, is_owned: true }] },
      }),
    );

    const card = await screen.findByTestId('solution-card');
    expect(within(card).getByTestId('solution-owned')).toHaveTextContent('Подключено');
    expect(
      within(card).queryByRole('link', { name: 'Настроить уведомления' }),
    ).not.toBeInTheDocument();
    expect(within(card).queryByRole('link')).not.toBeInTheDocument();
  });

  it('показывает другие решения с их ценой и ID без чужих возможностей Push-уведомлений', async () => {
    const other = {
      ...SOLUTION,
      id: 91,
      code: 'additional_solution',
      name: 'Дополнительное решение',
      description: 'Описание другого решения из каталога.',
      price_label: '1 250 ₽ разово',
      period: 'once',
    };
    const user = userEvent.setup();
    const fetchMock = renderShop(shopRoutes({ status: 200, body: { items: [SOLUTION, other] } }));
    const cards = await screen.findAllByTestId('solution-card');
    const second = within(cards[1]);
    expect(second.getByTestId('solution-name')).toHaveTextContent(other.name);
    expect(second.getByTestId('solution-description')).toHaveTextContent(other.description);
    expect(second.getByTestId('solution-price')).toHaveTextContent(other.price_label);
    expect(second.queryByTestId('solution-push-example')).not.toBeInTheDocument();
    expect(second.queryByText('Выбор нужных уведомлений')).not.toBeInTheDocument();
    expect(second.queryByRole('link')).not.toBeInTheDocument();
    await user.click(second.getByTestId('solution-buy'));
    expect(await screen.findByText('Страница документов')).toBeInTheDocument();
    const calls = callsTo(fetchMock, '/api/billing/invoices');
    expect(JSON.parse(String((calls[0][1] as RequestInit).body))).toEqual({
      solution_id: other.id,
    });
  });
});

describe('докупка мест в магазине', () => {
  it('показывает счётчик, цену за место и итог по одному месту', async () => {
    renderShop(shopRoutes({ status: 200, body: { items: [SEATS_SOLUTION] } }));

    const card = await screen.findByTestId('solution-card');
    expect(within(card).getByTestId('solution-name')).toHaveTextContent(
      'Дополнительные сотрудники',
    );
    // Цена за место приходит с сервера готовой подписью.
    expect(within(card).getByTestId('solution-price')).toHaveTextContent('900 ₽ разово');
    // По умолчанию одно место: итог — цена за место.
    expect(within(card).getByTestId('seats-quantity')).toHaveValue(1);
    expect(within(card).getByTestId('seats-total')).toHaveTextContent('900 ₽ × 1 = 900 ₽');
    // Места — не право доступа: «Подключено», срока и кнопки решения нет.
    expect(within(card).queryByTestId('solution-owned')).not.toBeInTheDocument();
    expect(within(card).queryByTestId('solution-expiry')).not.toBeInTheDocument();
    expect(within(card).queryByTestId('solution-buy')).not.toBeInTheDocument();
    // Счётчик доступен с клавиатуры: у каждой кнопки есть подпись, минус на
    // нижней границе задизейблен.
    expect(within(card).getByLabelText('Количество мест')).toHaveValue(1);
    expect(within(card).getByRole('button', { name: 'Уменьшить количество мест' })).toBeDisabled();
    expect(within(card).getByRole('button', { name: 'Увеличить количество мест' })).toBeEnabled();
    expect(within(card).getByTestId('seats-buy')).toBeEnabled();
  });

  it('считает итог по выбранному количеству и отправляет только количество', async () => {
    const user = userEvent.setup();
    const fetchMock = renderShop(
      shopRoutes({ status: 200, body: { items: [SEATS_SOLUTION] } }, SEATS_INVOICE),
    );

    const card = await screen.findByTestId('solution-card');
    const plus = within(card).getByRole('button', { name: 'Увеличить количество мест' });
    await user.click(plus);
    await user.click(plus);

    expect(within(card).getByTestId('seats-quantity')).toHaveValue(3);
    expect(within(card).getByTestId('seats-total')).toHaveTextContent('900 ₽ × 3 = 2 700 ₽');

    await user.click(within(card).getByTestId('seats-buy'));

    expect(await screen.findByText('Страница документов')).toBeInTheDocument();
    const calls = callsTo(fetchMock, '/api/billing/invoices');
    expect(calls).toHaveLength(1);
    // Сумму счёта считает сервер: в теле только количество мест.
    expect(JSON.parse(String((calls[0][1] as RequestInit).body))).toEqual({ seats: 3 });
  });

  it('принимает количество с клавиатуры и не пускает дальше ста мест', async () => {
    const user = userEvent.setup();
    renderShop(shopRoutes({ status: 200, body: { items: [SEATS_SOLUTION] } }));

    const card = await screen.findByTestId('solution-card');
    const quantity = within(card).getByTestId('seats-quantity');

    await user.clear(quantity);
    await user.type(quantity, '100');
    expect(within(card).getByTestId('seats-total')).toHaveTextContent('900 ₽ × 100 = 90 000 ₽');
    expect(within(card).getByTestId('seats-buy')).toBeEnabled();
    expect(within(card).getByRole('button', { name: 'Увеличить количество мест' })).toBeDisabled();

    await user.clear(quantity);
    await user.type(quantity, '101');
    // Верхняя граница — контракт сервера (`le=100`): счёт не выставляется,
    // а поле объясняет предел и помечено невалидным.
    expect(within(card).getByTestId('seats-quantity-error')).toHaveTextContent(
      'Введите целое число от 1 до 100',
    );
    expect(quantity).toHaveAttribute('aria-invalid', 'true');
    expect(within(card).getByTestId('seats-buy')).toBeDisabled();
    expect(within(card).getByTestId('seats-total')).toHaveTextContent('—');
  });

  it('показывает отказ сервера на покупке мест дословно и остаётся в магазине', async () => {
    const user = userEvent.setup();
    renderShop(
      shopRoutes(
        { status: 200, body: { items: [SEATS_SOLUTION] } },
        {
          status: 409,
          body: { detail: 'Тариф без ограничения по сотрудникам: докупать места не нужно' },
        },
      ),
    );

    await user.click(await screen.findByTestId('seats-buy'));

    // Текст отказа принадлежит серверу: экран его не переписывает.
    expect(await screen.findByTestId('shop-buy-error')).toHaveTextContent(
      'Тариф без ограничения по сотрудникам: докупать места не нужно',
    );
    expect(screen.getByTestId('shop-page')).toBeInTheDocument();
    expect(screen.queryByText('Страница документов')).not.toBeInTheDocument();
  });

  it('блокирует вторую покупку и пишет «Выставляем счёт…», пока идёт запрос', async () => {
    const user = userEvent.setup();
    renderShop(shopRoutes({ status: 200, body: { items: [SEATS_SOLUTION] } }));
    let settle!: (invoice: Invoice) => void;
    const purchase = vi.spyOn(api, 'purchaseInvoice').mockImplementation(
      () =>
        new Promise<Invoice>((done) => {
          settle = done;
        }),
    );

    const card = await screen.findByTestId('solution-card');
    const buy = within(card).getByTestId('seats-buy');
    await user.click(buy);

    await waitFor(() => expect(buy).toBeDisabled());
    expect(buy).toHaveTextContent('Выставляем счёт…');
    // Второй клик по занятой кнопке не выставляет второй счёт.
    await user.click(buy);
    expect(purchase).toHaveBeenCalledTimes(1);
    expect(purchase).toHaveBeenCalledWith({ seats: 1 });

    settle(SEATS_INVOICE.body as Invoice);
    await waitFor(() => expect(screen.getByText('Страница документов')).toBeInTheDocument());
  });
});
