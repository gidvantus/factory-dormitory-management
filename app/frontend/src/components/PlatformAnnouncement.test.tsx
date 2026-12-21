import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { PlatformAnnouncement } from './PlatformAnnouncement';
import { callsTo, mockFetch, type MockResponse } from '../test/mockFetch';

const ANNOUNCEMENTS = [
  {
    id: 7,
    title: 'Плановые работы 18 декабря',
    text: 'В ночь с 18 на 19 декабря с 01:00 до 05:00 кабинет будет недоступен.',
    published_at: '2026-12-16T12:00:00Z',
    expires_at: '2026-12-19T09:00:00Z',
    is_active: true,
    author_id: 1,
    organization_id: null,
    created_at: '2026-12-16T10:00:00Z',
    updated_at: '2026-12-16T10:00:00Z',
  },
  {
    id: 3,
    title: 'Тарифы с 1 января',
    text: 'С 1 января 2027 года минимальный тариф — 3 900 ₽ в месяц.',
    published_at: null,
    expires_at: null,
    is_active: true,
    author_id: 1,
    organization_id: null,
    created_at: '2026-12-10T10:00:00Z',
    updated_at: '2026-12-10T10:00:00Z',
  },
];

function handlerFor(response: MockResponse) {
  return () => response;
}

describe('баннер платформенных объявлений в кабинете', () => {
  it('рисует карточки с заголовком, текстом и иконкой', () => {
    render(<PlatformAnnouncement announcements={ANNOUNCEMENTS} />);

    expect(screen.getByTestId('platform-announcement-bar')).toHaveAttribute(
      'aria-label',
      'Объявления платформы',
    );
    expect(screen.getAllByTestId('platform-announcement')).toHaveLength(2);
    expect(screen.getByText('Плановые работы 18 декабря')).toBeInTheDocument();
    expect(screen.getByText('Тарифы с 1 января')).toBeInTheDocument();
    expect(screen.getByText(/В ночь с 18 на 19 декабря/)).toBeInTheDocument();
    expect(screen.getByText(/С 1 января 2027 года/)).toBeInTheDocument();
    expect(screen.getAllByTestId('platform-announcement-close')).toHaveLength(2);
    expect(screen.getAllByTestId('platform-announcement-close')[0]).not.toBeDisabled();
    expect(screen.getAllByTestId('platform-announcement-close')[1]).not.toBeDisabled();
  });

  it('при пустом массиве не рендерится вовсе', () => {
    render(<PlatformAnnouncement announcements={[]} />);

    expect(screen.queryByTestId('platform-announcement-bar')).not.toBeInTheDocument();
    expect(screen.queryByTestId('platform-announcement')).not.toBeInTheDocument();
  });

  it('закрытие отправляет POST /read и убирает карточку', async () => {
    const fetchMock = mockFetch(handlerFor({ status: 204, body: undefined }));
    render(<PlatformAnnouncement announcements={ANNOUNCEMENTS} />);
    const user = userEvent.setup();

    await user.click(screen.getAllByTestId('platform-announcement-close')[0]);

    expect(screen.queryAllByTestId('platform-announcement')).toHaveLength(1);
    expect(screen.getByText('Тарифы с 1 января')).toBeInTheDocument();
    const readCalls = callsTo(fetchMock, '/api/platform/announcements/7/read');
    expect(readCalls).toHaveLength(1);
    expect(readCalls[0][1]).toMatchObject({ method: 'POST', credentials: 'include' });
  });

  it('отказ закрытия — карточка остаётся, ошибка под ней, кнопка активна', async () => {
    mockFetch(
      handlerFor({
        status: 502,
        body: { detail: 'Основной API недоступен' },
      }),
    );
    render(<PlatformAnnouncement announcements={ANNOUNCEMENTS} />);
    const user = userEvent.setup();

    await user.click(screen.getAllByTestId('platform-announcement-close')[0]);

    await screen.findByTestId('platform-announcement-error');
    expect(screen.getByTestId('platform-announcement-error')).toHaveTextContent(
      'Не удалось закрыть объявление. Проверьте соединение и попробуйте ещё раз.',
    );
    expect(screen.getAllByTestId('platform-announcement')).toHaveLength(2);
    const closeButton = screen.getAllByTestId('platform-announcement-close')[0];
    expect(closeButton).not.toBeDisabled();
    expect(closeButton).toHaveTextContent('Закрыть');
  });
});
