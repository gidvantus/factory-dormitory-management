import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

import { personnelApi } from '../../api/personnel';
import type { LegacyReport, PersonnelData } from '../../api/personnel';
import * as session from '../../auth/SessionProvider';
import { mockPersonnelServer } from '../../test/personnelServer';
import { renderWithExchangePermissions as render } from '../../test/renderWithExchangePermissions';
import { Personnel } from '../Personnel';

afterEach(() => vi.restoreAllMocks());

const data: PersonnelData = {
  today: '2026-10-10',
  dormitories: [],
  employees: [],
  plans: [],
  arrival_plans: [],
  preferences: { revision: 0, blocks: null, lists: [] },
};

const report: LegacyReport = {
  generated_at: '2026-12-10T10:00:00Z',
  summary: {
    total: 0,
    with_number: 0,
    without_number: 0,
    ready: 0,
    missing_number: 0,
    unknown_number: 0,
    ambiguous_number: 0,
  },
  items: [],
  total: 0,
  page: 1,
  per_page: 100,
  pages: 0,
};

function prepare(): void {
  mockPersonnelServer(data);
  vi.spyOn(personnelApi, 'legacy').mockResolvedValue(report);
  vi.spyOn(session, 'useSession').mockReturnValue({
    status: 'authenticated',
    user: null,
    setUser: vi.fn(),
    refresh: vi.fn(),
    logout: vi.fn(),
  });
}

const extension = { active: false, tabs: null, content: () => null };

it('открывает «Старые строки» на встроенной вкладке с расширением', async () => {
  prepare();
  render(
    <MemoryRouter initialEntries={['/cabinet/personnel?view=workspace']}>
      <Personnel extension={extension} />
    </MemoryRouter>,
  );
  await userEvent.click(await screen.findByRole('tab', { name: 'Старые строки' }));
  expect(await screen.findByTestId('personnel-legacy')).toBeInTheDocument();
});

it('не сбрасывает ?view=legacy даже при активном расширении', async () => {
  prepare();
  render(
    <MemoryRouter initialEntries={['/cabinet/personnel?view=legacy']}>
      <Personnel extension={{ ...extension, active: true }} />
    </MemoryRouter>,
  );
  expect(await screen.findByTestId('personnel-legacy')).toBeInTheDocument();
});
