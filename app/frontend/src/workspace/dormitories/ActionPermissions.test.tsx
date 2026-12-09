import { screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Dormitory, UserProfile } from '../../api/client';
import { mockFetch } from '../../test/mockFetch';
import { renderApp } from '../../test/renderApp';
import { renderWithExchangePermissions } from '../../test/renderWithExchangePermissions';
import { HostelPlaces } from './HostelPlaces';

afterEach(() => vi.unstubAllGlobals());

const DORMITORY: Dormitory = {
  id: 7,
  name: 'Северное',
  client_name: 'Стройкомплект',
  is_archived: false,
  created_at: '2026-10-04T10:00:00Z',
};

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

function mockCommandant(): void {
  mockFetch((url) => {
    if (url.endsWith('/api/me')) return { status: 200, body: COMMANDANT };
    if (url.endsWith('/api/dormitories')) return { status: 200, body: [DORMITORY] };
    if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
    if (url.endsWith('/api/report-templates'))
      return {
        status: 200,
        body: [{ id: 4, name: 'Стандарт', row_count: 2, created_at: '2026-10-05T10:00:00Z' }],
      };
    if (url.includes('/api/dormitories/7/report?'))
      return { status: 200, body: { from_date: '2026-12-01', to_date: '2026-12-31', rows: [] } };
    if (url.includes('/api/dormitories/7/hostels?')) return { status: 200, body: { months: [] } };
    return { status: 404, body: { detail: 'Не найдено' } };
  });
}

describe('Действия, закрытые должности', () => {
  it('в списке общежитий нет создания, правки и архива, но карточка открывается', async () => {
    mockCommandant();
    renderApp('/cabinet/dormitories');

    const card = await screen.findByTestId('dormitory-card-7');
    expect(within(card).getByRole('link')).toHaveAttribute('href', '/cabinet/dormitories/7');
    expect(screen.queryByTestId('create-dormitory-button')).not.toBeInTheDocument();
    expect(screen.queryByTestId('dormitory-edit-button')).not.toBeInTheDocument();
    expect(screen.queryByTestId('dormitory-archive-button')).not.toBeInTheDocument();
    // Шаблоны отчёта — часть настроек таблиц: без флага нет ни удаления, ни
    // «Сохранить как шаблон» (он проверяется на экране самого отчёта).
    expect((await screen.findAllByText('Стандарт')).length).toBeGreaterThan(0);
    expect(
      screen.queryByRole('button', { name: 'Удалить шаблон Стандарт' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByTestId('report-template-delete-4')).not.toBeInTheDocument();
  });

  it('внутри общежития нет кнопки настроек таблиц', async () => {
    mockCommandant();
    renderApp('/cabinet/dormitories/7');

    await screen.findByTestId('dormitory-details-page');
    await waitFor(() =>
      expect(screen.queryByTestId('dormitory-details-heading')).toBeInTheDocument(),
    );
    expect(screen.queryByTestId('dormitory-settings-button')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Настроить' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('report-save-template')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Сохранить как шаблон' })).not.toBeInTheDocument();
  });

  it('в размещении персонала нет добавления и удаления хостела', async () => {
    mockFetch((url) => {
      if (url.includes('/api/dormitories/7/hostels?'))
        return {
          status: 200,
          body: {
            months: [
              {
                month: '2025-10-01',
                days: ['2025-10-01'],
                hostels: [{ id: 9, name: 'Хостел', values: {} }],
              },
            ],
          },
        };
      return { status: 404, body: {} };
    });
    renderWithExchangePermissions(
      <HostelPlaces dormitoryId="7" month="2025-10" onMonthChange={vi.fn()} />,
      { import_enabled: true, export_enabled: true, hostel_manage_enabled: false },
    );

    await screen.findByTestId('hostel-9-2025-10-01');
    expect(screen.queryByTestId('add-hostel-button')).not.toBeInTheDocument();
    expect(screen.queryByTestId('hostel-remove-9')).not.toBeInTheDocument();
  });
});
