import { createContext, useContext } from 'react';

export interface ExchangePermissions {
  import_enabled: boolean;
  export_enabled: boolean;
  overview_enabled?: boolean;
  dormitories_enabled?: boolean;
  personnel_enabled?: boolean;
  crm_individual_enabled?: boolean;
  crm_legal_entity_enabled?: boolean;
  statistics_enabled?: boolean;
  documents_enabled?: boolean;
  shop_enabled?: boolean;
  organization_enabled?: boolean;
  members_enabled?: boolean;
  profile_enabled?: boolean;
  dormitory_manage_enabled?: boolean;
  hostel_manage_enabled?: boolean;
  table_settings_enabled?: boolean;
  overview_edit_enabled?: boolean;
  personnel_edit_enabled?: boolean;
  statistics_edit_enabled?: boolean;
  personnel_card_edit_enabled?: boolean;
  report_structure_enabled?: boolean;
}

export type EditableSection = 'overview' | 'personnel' | 'statistics';

const EDIT_KEYS: Record<EditableSection, keyof ExchangePermissions> = {
  overview: 'overview_edit_enabled',
  personnel: 'personnel_edit_enabled',
  statistics: 'statistics_edit_enabled',
};

/** Раздел можно менять: отсутствие поля — старый ответ, право считается включённым. */
export function canEdit(permissions: ExchangePermissions, section: EditableSection): boolean {
  return permissions[EDIT_KEYS[section]] !== false;
}

export function canEditCard(permissions: ExchangePermissions): boolean {
  return permissions.personnel_card_edit_enabled !== false;
}

export const NO_EXCHANGE_PERMISSIONS: ExchangePermissions = {
  import_enabled: false,
  export_enabled: false,
};

export const ExchangePermissionsContext = createContext(NO_EXCHANGE_PERMISSIONS);

export function useExchangePermissions(): ExchangePermissions {
  return useContext(ExchangePermissionsContext);
}
