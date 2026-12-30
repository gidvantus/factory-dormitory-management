import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { UserProfile } from '../api/client';
import { SessionProvider } from '../auth/SessionProvider';
import { mockFetch } from '../test/mockFetch';
import { PersonalData } from './PersonalData';
import { SolutionsProvider } from './SolutionsProvider';

afterEach(() => vi.unstubAllGlobals());

const PROFILE: UserProfile = {
  email: 'worker@example.com',
  full_name: 'Иванов Иван Иванович',
  created_at: '2026-01-01T00:00:00Z',
  is_active: true,
  role: 'commandant',
  permissions: { import: 'edit', export: 'edit', profile: 'edit' },
};

function show(
  onPatch: (body: unknown) => { status: number; body: unknown } = () => ({
    status: 200,
    body: { ...PROFILE, full_name: 'Петров Пётр Петрович' },
  }),
): ReturnType<typeof vi.fn> {
  const fetchMock = mockFetch((url, init) => {
    if (url.endsWith('/api/me') && init?.method === 'PATCH') {
      return onPatch(JSON.parse(String(init.body)));
    }
    if (url.endsWith('/api/me')) return { status: 200, body: PROFILE };
    return { status: 404, body: { detail: 'Не найдено' } };
  });
  render(
    <MemoryRouter>
      <SessionProvider>
        <PersonalData />
      </SessionProvider>
    </MemoryRouter>,
  );
  return fetchMock;
}

describe('Личные данные', () => {
  it('правит ФИО, показывает успех и обновляет карточку без перезагрузки', async () => {
    const fetchMock = show();
    const user = userEvent.setup();
    await waitFor(() =>
      expect(screen.getByTestId('cabinet-full-name')).toHaveTextContent('Иванов Иван Иванович'),
    );

    await user.click(screen.getByTestId('profile-edit-button'));
    expect(screen.getByTestId('profile-email-readonly')).toHaveTextContent('worker@example.com');
    const input = screen.getByTestId('profile-full-name-input');
    await user.clear(input);
    await user.type(input, 'Петров  Пётр Петрович');
    await user.click(screen.getByTestId('profile-save'));

    expect(await screen.findByTestId('profile-success')).toHaveTextContent('ФИО сохранено.');
    expect(screen.getByTestId('cabinet-full-name')).toHaveTextContent('Петров Пётр Петрович');
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/me'),
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ full_name: 'Петров Пётр Петрович' }),
      }),
    );
  });

  it('показывает текст отказа сервера и не теряет введённое ФИО', async () => {
    show(() => ({
      status: 403,
      body: { detail: 'Нет права на изменение раздела «Личные данные»' },
    }));
    const user = userEvent.setup();
    await waitFor(() => expect(screen.getByTestId('profile-edit-button')).toBeInTheDocument());

    await user.click(screen.getByTestId('profile-edit-button'));
    const input = screen.getByTestId('profile-full-name-input');
    await user.clear(input);
    await user.type(input, 'Новое Имя');
    await user.click(screen.getByTestId('profile-save'));

    expect(await screen.findByTestId('profile-error')).toHaveTextContent(
      'Нет права на изменение раздела «Личные данные»',
    );
    expect(screen.getByTestId('profile-full-name-input')).toHaveValue('Новое Имя');
  });

  it('скрывает кнопку редактирования при праве профиля только на просмотр', async () => {
    const viewOnlyProfile: UserProfile = {
      ...PROFILE,
      permissions: { ...PROFILE.permissions, profile: 'view' },
    };
    mockFetch((url) => {
      if (url.endsWith('/api/me')) return { status: 200, body: viewOnlyProfile };
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    render(
      <MemoryRouter>
        <SessionProvider>
          <PersonalData />
        </SessionProvider>
      </MemoryRouter>,
    );
    await waitFor(() =>
      expect(screen.getByTestId('cabinet-full-name')).toHaveTextContent('Иванов Иван Иванович'),
    );
    expect(screen.queryByTestId('profile-edit-button')).not.toBeInTheDocument();
  });

  it('пустое ФИО не отправляет запрос', async () => {
    const fetchMock = show();
    const user = userEvent.setup();
    await waitFor(() => expect(screen.getByTestId('profile-edit-button')).toBeInTheDocument());

    await user.click(screen.getByTestId('profile-edit-button'));
    await user.clear(screen.getByTestId('profile-full-name-input'));
    await user.click(screen.getByTestId('profile-save'));

    expect(screen.getByTestId('profile-error')).toHaveTextContent('ФИО не может быть пустым');
    expect(
      fetchMock.mock.calls.some(
        ([, init]) => (init as RequestInit | undefined)?.method === 'PATCH',
      ),
    ).toBe(false);
  });

  it('«Отмена» возвращает прежнее значение', async () => {
    show();
    const user = userEvent.setup();
    await waitFor(() => expect(screen.getByTestId('profile-edit-button')).toBeInTheDocument());

    await user.click(screen.getByTestId('profile-edit-button'));
    const input = screen.getByTestId('profile-full-name-input');
    await user.clear(input);
    await user.type(input, 'Черновик');
    await user.click(screen.getByTestId('profile-cancel'));

    expect(screen.getByTestId('cabinet-full-name')).toHaveTextContent('Иванов Иван Иванович');
    expect(screen.queryByTestId('profile-full-name-input')).not.toBeInTheDocument();
  });

  it('показывает карточку браузерных пушей при праве организации push_notifications', async () => {
    mockFetch((url) => {
      if (url.endsWith('/api/me')) return { status: 200, body: PROFILE };
      if (url.endsWith('/api/solutions')) {
        return {
          status: 200,
          body: {
            items: [
              {
                id: 7,
                code: 'push_notifications',
                name: 'Push-уведомления',
                description: '',
                amount: '500.00',
                currency: 'RUB',
                period: 'once',
                price_label: '500 ₽ разово',
                is_owned: true,
                expires_at: null,
              },
            ],
          },
        };
      }
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    render(
      <MemoryRouter>
        <SessionProvider>
          <SolutionsProvider>
            <PersonalData />
          </SolutionsProvider>
        </SessionProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('browser-push-card')).toBeInTheDocument();
    expect(await screen.findByTestId('browser-push-status')).toHaveTextContent('Не подписано');
  });

  it('не показывает карточку браузерных пушей без права организации', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.endsWith('/api/me')) return { status: 200, body: PROFILE };
      if (url.endsWith('/api/solutions')) return { status: 200, body: { items: [] } };
      return { status: 404, body: { detail: 'Не найдено' } };
    });
    render(
      <MemoryRouter>
        <SessionProvider>
          <SolutionsProvider>
            <PersonalData />
          </SolutionsProvider>
        </SessionProvider>
      </MemoryRouter>,
    );
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith('/api/solutions'))).toBe(
        true,
      ),
    );
    expect(screen.queryByTestId('browser-push-card')).not.toBeInTheDocument();
  });
});
