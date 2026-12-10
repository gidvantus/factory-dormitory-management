import type { TableColumn } from '../../api/client';
import type { IdentityFields } from '../../api/personnel';

/**
 * Системные поля карточки сотрудника в таблицах общежитий (#350).
 *
 * ФИО, табельный номер и телефон не редактируются в строке — значения
 * приходят из карточки. Признак столбца зависит от таблицы:
 *
 * - у «Проживающих», «Притока» и «Оттока» это `builtin_key`;
 * - у притока и оттока телефон — named-столбец, сервер отдаёт `system_named`;
 * - в архиве и пользовательских вкладках роль задаёт связь с персоналом
 *   (`personnelFields`, роль → id столбца).
 *
 * Одна функция на все вкладки, чтобы правило чтения было единым.
 */
export const systemIdentityRoles = ['full_name', 'personnel_number', 'phone'] as const;
export type SystemIdentityRole = (typeof systemIdentityRoles)[number];

export function isSystemIdentityRole(
  value: string | null | undefined,
): value is SystemIdentityRole {
  return (systemIdentityRoles as readonly (string | null | undefined)[]).includes(value);
}

export function systemColumnRole(
  column: TableColumn,
  personnelFields?: Record<string, number> | null,
): SystemIdentityRole | null {
  if (isSystemIdentityRole(column.builtin_key)) return column.builtin_key;
  if (column.system_named) return 'phone';
  if (personnelFields) {
    const bound = systemIdentityRoles.find((role) => personnelFields[role] === column.id);
    if (bound) return bound;
  }
  return null;
}

/** Значение системного столбца для отображения в строке (только чтение). */
export function systemColumnValue(
  role: SystemIdentityRole,
  fields: Partial<IdentityFields> | undefined,
): string {
  const value = fields?.[role];
  return value === null || value === undefined ? '' : String(value);
}
