import type { ExchangePermissions } from './exchangePermissions';

export const sections = [
  { path: '/cabinet', key: 'overview_enabled', label: 'Обзор' },
  { path: '/cabinet/dormitories', key: 'dormitories_enabled', label: 'Общежития' },
  { path: '/cabinet/personnel', key: 'personnel_enabled', label: 'Персонал' },
  { path: '/cabinet/crm', key: 'crm', label: 'CRM' },
  { path: '/cabinet/statistics', key: 'statistics_enabled', label: 'Статистика' },
  { path: '/cabinet/documents', key: 'documents_enabled', label: 'Документы' },
  { path: '/cabinet/shop', key: 'shop_enabled', label: 'Магазин улучшений' },
  { path: '/cabinet/organization', key: 'organization_enabled', label: 'Организация' },
  { path: '/cabinet/organization/members', key: 'members_enabled', label: 'Сотрудники' },
  { path: '/cabinet/profile', key: 'profile_enabled', label: 'Личные данные' },
] as const;

/** CRM открыт, если разрешён хотя бы один вид карточек; отсутствие поля — разрешение. */
export function canOpenCrm(permissions: ExchangePermissions | undefined): boolean {
  return (
    permissions?.crm_individual_enabled !== false || permissions?.crm_legal_entity_enabled !== false
  );
}

export function hasSectionAccess(
  permissions: ExchangePermissions | undefined,
  key: (typeof sections)[number]['key'],
  role?: string | null,
): boolean {
  if (role === 'owner') return true;
  if (key === 'crm') return canOpenCrm(permissions);
  return permissions?.[key] !== false;
}

export function sectionForPath(path: string): (typeof sections)[number] | undefined {
  // Доступ к «Правам и доступам» решает сервер (`OwnerMembership`), и прямой
  // заход не-владельца должен дойти до страницы с 403, а не упираться в общий
  // экран «Раздел недоступен» родительского раздела «Организация».
  if (
    path === '/cabinet/organization/access-rights' ||
    path.startsWith('/cabinet/organization/access-rights/')
  ) {
    return undefined;
  }
  return [...sections]
    .sort((a, b) => b.path.length - a.path.length)
    .find(
      (section) =>
        path === section.path ||
        (section.key !== 'overview_enabled' && path.startsWith(section.path + '/')),
    );
}
