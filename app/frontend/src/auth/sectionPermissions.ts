import type { ExchangePermissions } from './exchangePermissions';
import { canView } from './exchangePermissions';

export const sections = [
  { path: '/cabinet', key: 'overview', label: 'Обзор' },
  { path: '/cabinet/dormitories', key: 'dormitories', label: 'Общежития' },
  { path: '/cabinet/personnel', key: 'personnel', label: 'Персонал' },
  { path: '/cabinet/crm', key: 'crm', label: 'CRM' },
  { path: '/cabinet/statistics', key: 'statistics', label: 'Статистика' },
  { path: '/cabinet/documents', key: 'documents', label: 'Документы' },
  { path: '/cabinet/shop', key: 'shop', label: 'Магазин улучшений' },
  { path: '/cabinet/organization', key: 'organization', label: 'Организация' },
  { path: '/cabinet/organization/members', key: 'members', label: 'Сотрудники' },
  { path: '/cabinet/profile', key: 'profile', label: 'Личные данные' },
] as const;

/** CRM открыт, если разрешён просмотр хотя бы одного вида карточек. */
export function canOpenCrm(permissions: ExchangePermissions | undefined): boolean {
  if (!permissions) return true;
  return canView(permissions, 'crm_individual') || canView(permissions, 'crm_legal_entity');
}

export function hasSectionAccess(
  permissions: ExchangePermissions | undefined,
  key: (typeof sections)[number]['key'],
  role?: string | null,
): boolean {
  if (role === 'owner') return true;
  if (key === 'crm') return canOpenCrm(permissions);
  return permissions ? canView(permissions, key) : true;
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
        (section.key !== 'overview' && path.startsWith(section.path + '/')),
    );
}
