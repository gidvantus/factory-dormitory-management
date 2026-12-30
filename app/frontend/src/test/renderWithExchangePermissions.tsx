import { render } from '@testing-library/react';
import type { ReactElement, ReactNode } from 'react';

import { ExchangePermissionsContext } from '../auth/exchangePermissions';
import type { ExchangePermissions } from '../auth/exchangePermissions';

export const ALL_EDIT_PERMISSIONS: ExchangePermissions = {
  overview: 'edit',
  dormitories: 'edit',
  table_settings: 'edit',
  export: 'edit',
  report_structure: 'edit',
  hostels: 'edit',
  personnel: 'edit',
  personnel_card: 'edit',
  import: 'edit',
  documents: 'edit',
  statistics: 'edit',
  crm_individual: 'edit',
  crm_legal_entity: 'edit',
  shop: 'edit',
  organization: 'edit',
  members: 'edit',
  profile: 'edit',
};

export function renderWithExchangePermissions(
  ui: ReactElement,
  permissions: ExchangePermissions = {},
): ReturnType<typeof render> {
  const value = { ...ALL_EDIT_PERMISSIONS, ...permissions };
  return render(ui, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <ExchangePermissionsContext.Provider value={value}>
        {children}
      </ExchangePermissionsContext.Provider>
    ),
  });
}
