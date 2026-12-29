import { ApiError, type CrmCard, type CrmCardUpdateInput } from '../api/client';
import type { Contact, Entry, Values } from './cards/model';

export function errorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  return error.status === 401 ? 'Сессия завершилась. Войдите в аккаунт снова.' : error.message;
}

export function asContact(card: CrmCard, history: Entry[] = []): Contact {
  return {
    id: String(card.id),
    values: {
      ...card.custom_values,
      name: card.name,
      phone: card.phone ?? '',
      email: card.email ?? '',
    },
    history,
  };
}

// Базовые поля остаются в прежних колонках CRM. Для остальных важен ID, а не заголовок.
export function cardPatch(card: CrmCard, values: Values): CrmCardUpdateInput {
  const { name, phone, email, ...custom } = values;
  const patch: CrmCardUpdateInput = { revision: card.revision };
  const normalized = name.replace(/\s+/g, ' ');
  if (normalized !== card.name) patch.name = normalized;
  if (phone !== (card.phone ?? '')) patch.phone = phone || null;
  if (email !== (card.email ?? '')) patch.email = email || null;
  const changed = Object.entries(custom).filter(
    ([id, value]) => (card.custom_values?.[id] ?? '') !== value,
  );
  if (changed.length) patch.custom_values = Object.fromEntries(changed);
  return patch;
}
