import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';

import type { UserProfile } from '../api/client';
import { SessionProvider } from '../auth/SessionProvider';
import { mockFetch } from '../test/mockFetch';
import { Cabinet } from './Cabinet';

afterEach(() => vi.unstubAllGlobals());

const NO_TARIFF = { tariff: null, ends_at: null, days_left: 0, is_expiring: false, next: null };
const NO_TRIAL = {
  ends_at: null,
  days_left: 0,
  is_active: false,
  locked: false,
  member_limit: null,
};

/** Комендант: обзор закрыт, из разделов доступны общежития и личные данные. */
const COMMANDANT: UserProfile = {
  email: 'commandant@example.com',
  full_name: 'Комендант Комендант',
  created_at: '2026-01-01T00:00:00Z',
  is_active: true,
  role: 'commandant',
  permissions: {
    import_enabled: true,
    export_enabled: true,
    overview_enabled: false,
    dormitories_enabled: true,
    profile_enabled: true,
    dormitory_manage_enabled: false,
    hostel_manage_enabled: false,
    table_settings_enabled: false,
  },
};

function show(profile: UserProfile): void {
  mockFetch((url) => {
    if (url.endsWith('/api/me')) return { status: 200, body: profile };
    if (url.endsWith('/api/trial')) return { status: 200, body: NO_TRIAL };
    if (url.endsWith('/api/tariffs/current')) return { status: 200, body: NO_TARIFF };
    if (url.endsWith('/api/solutions')) return { status: 200, body: { items: [] } };
    return { status: 404, body: { detail: 'Не найдено' } };
  });
  render(
    <MemoryRouter initialEntries={['/cabinet']}>
      <SessionProvider>
        <Routes>
          <Route path="/cabinet" element={<Cabinet />}>
            <Route index element={<p>Обзор кабинета</p>} />
            <Route path="dormitories" element={<p>Страница общежитий</p>} />
            <Route path="profile" element={<p>Страница профиля</p>} />
          </Route>
        </Routes>
      </SessionProvider>
    </MemoryRouter>,
  );
}

it('без обзора уводит коменданта в общежития', async () => {
  show(COMMANDANT);

  expect(await screen.findByText('Страница общежитий')).toBeInTheDocument();
  expect(screen.queryByText('Обзор кабинета')).not.toBeInTheDocument();
});

it('если общежития тоже закрыты — ведёт в личные данные', async () => {
  show({
    ...COMMANDANT,
    permissions: { ...COMMANDANT.permissions!, dormitories_enabled: false },
  });

  expect(await screen.findByText('Страница профиля')).toBeInTheDocument();
});

it('при открытом обзоре остаётся на нём', async () => {
  show({
    ...COMMANDANT,
    permissions: { ...COMMANDANT.permissions!, overview_enabled: true },
  });

  expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
});
