import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockFetch } from '../test/mockFetch';
import type { MockHandler, MockResponse } from '../test/mockFetch';
import { SessionProvider } from '../auth/SessionProvider';
import { Notifications } from './Notifications';
import { SolutionsProvider } from './SolutionsProvider';

const OWNER_PROFILE = {
  email: 'owner@example.com',
  full_name: 'Иванов Иван Иванович',
  created_at: '2026-01-01T00:00:0Z',
  is_active: true,
  role: 'owner' as const,
};

/**
 * Строка каталога: с #195 период в ответе всегда `once`, а `expires_at` — конец
 * действующего тарифа организации, не срок права.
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
  is_owned: true,
  expires_at: '2026-11-14T10:00:00Z',
};

const TELEGRAM_STATUS: MockResponse = {
  status: 200,
  body: {
    connected: false,
    username: null,
    bot_username: 'DormitoryNotifyBot',
  },
};

const NOT_FOUND: MockResponse = { status: 404, body: { detail: 'Не найдено' } };

/** Каталог решений, профиль владельца и состояние Telegram: остальное — 404. */
function pageRoutes(catalog: MockResponse, telegram: MockResponse = TELEGRAM_STATUS): MockHandler {
  return (url) => {
    if (url.endsWith('/api/me')) return { status: 200, body: OWNER_PROFILE };
    if (url.endsWith('/api/solutions')) return catalog;
    if (url.endsWith('/api/telegram/status')) return telegram;
    if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
    return NOT_FOUND;
  };
}

function renderNotifications(handler: MockHandler): void {
  mockFetch(handler);
  render(
    <MemoryRouter initialEntries={['/cabinet/notifications']}>
      <SessionProvider>
        <SolutionsProvider>
          <Routes>
            <Route path="/cabinet/notifications" element={<Notifications />} />
            <Route path="/cabinet/shop" element={<p>Страница магазина</p>} />
          </Routes>
        </SolutionsProvider>
      </SessionProvider>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('раздел «Push-уведомления»', () => {
  it('показывает карточку Push-уведомлений при действующем праве', async () => {
    renderNotifications(pageRoutes({ status: 200, body: { items: [SOLUTION] } }));

    expect(await screen.findByTestId('notifications-page')).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Push-уведомления' })).toBeInTheDocument();
    expect(await screen.findByTestId('push-card')).toBeInTheDocument();
    expect(screen.getByTestId('push-notifications-name')).toHaveTextContent('Push-уведомления');
    expect(screen.queryByTestId('notifications-no-solution')).not.toBeInTheDocument();
  });

  it('без права показывает «Решение не подключено» и ссылку в магазин', async () => {
    renderNotifications(
      pageRoutes({
        status: 200,
        body: { items: [{ ...SOLUTION, is_owned: false, expires_at: null }] },
      }),
    );

    expect(await screen.findByTestId('notifications-no-solution')).toHaveTextContent(
      'Решение не подключено',
    );
    const link = screen.getByRole('link', { name: 'В магазин улучшений' });
    expect(link).toHaveAttribute('href', '/cabinet/shop');
    // Настройки платной функции без права не показываются вовсе.
    expect(screen.queryByTestId('push-card')).not.toBeInTheDocument();
  });

  it('сбой загрузки каталога читается как «права нет», а не как падение страницы', async () => {
    renderNotifications(pageRoutes({ status: 500, body: { detail: 'Ошибка' } }));

    expect(await screen.findByTestId('notifications-no-solution')).toBeInTheDocument();
  });

  it('показывает загрузку, пока каталог не ответил', () => {
    renderNotifications(pageRoutes({ status: 200, body: { items: [SOLUTION] } }));

    expect(screen.getByTestId('notifications-loading')).toBeInTheDocument();
  });
});
