/**
 * Отключённый доступ сотрудника организации: общий сигнал для `client.ts`
 * (403 с рабочей ручки) и `SessionProvider` (перечитывает `/api/me`, экран
 * `access-disabled` показывает `RequireAuth`). Разметку модуль не знает.
 */

/** Текст 403 с рабочих ручек: доступ сотрудника отключён. */
export const MEMBER_ACCESS_DISABLED_DETAIL = 'Доступ отключён';

type Listener = () => void;

const listeners = new Set<Listener>();

/** Рабочая ручка ответила 403 «Доступ отключён»: профиль нужно перечитать. */
export function notifyAccessDisabled(): void {
  for (const listener of listeners) {
    listener();
  }
}

/** Подписка на такой 403. Возвращает функцию отписки. */
export function subscribeToAccessDisabled(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
