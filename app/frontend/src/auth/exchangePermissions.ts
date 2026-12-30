import { createContext, useContext } from 'react';

/** Уровень права из каталога: «Просмотр / Изменение». */
export type PermissionLevel = 'none' | 'view' | 'edit';

/**
 * Эффективные права роли: словарь уровней по ключам каталога.
 *
 * Старые булевы флаги больше не читаются. Сервер всегда присылает полный
 * словарь по каталогу; `undefined` встречается только в частичных фикстурах
 * и трактуется как разрешение (см. `canView`/`canEdit`).
 */
export type ExchangePermissions = Record<string, PermissionLevel | undefined>;

export type EditableSection = 'overview' | 'personnel' | 'statistics';

/**
 * Просмотр раздела: `view` или `edit` (изменение всегда подразумевает просмотр).
 * Отсутствующий ключ в частичном ответе считается разрешением — как в прежнем
 * контракте, пока сервер не прислал словарь целиком.
 */
export function canView(permissions: ExchangePermissions, key: string): boolean {
  const level = permissions[key];
  return level === undefined || level === 'view' || level === 'edit';
}

/** Изменение раздела или действия: только уровень `edit`. */
export function canEdit(permissions: ExchangePermissions, key: EditableSection | string): boolean {
  const level = permissions[key];
  return level === undefined || level === 'edit';
}

export function canEditCard(permissions: ExchangePermissions): boolean {
  return canEdit(permissions, 'personnel_card');
}

export const NO_EXCHANGE_PERMISSIONS: ExchangePermissions = {
  import: 'none',
  export: 'none',
};

export const ExchangePermissionsContext = createContext(NO_EXCHANGE_PERMISSIONS);

export function useExchangePermissions(): ExchangePermissions {
  return useContext(ExchangePermissionsContext);
}
