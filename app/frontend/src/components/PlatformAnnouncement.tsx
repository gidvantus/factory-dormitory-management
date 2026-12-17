import { useCallback, useState } from 'react';

import { api } from '../api/client';
import type { PlatformAnnouncement } from '../api/client';
import { WorkspaceIcon } from '../workspace/WorkspaceIcon';

/**
 * Баннер платформенных объявлений в кабинете пользователя.
 *
 * Монтируется в `Cabinet.tsx` первым блоком внутри `<main>`, до `<Outlet />`.
 * При пустом массиве не рендерится вовсе — пустого отступа не остаётся.
 *
 * Не модальный: не перекрывает интерфейс, не забирает фокус, закрытие только
 * кнопкой. `position: sticky` держит стопку у верха окна; на ширине до 760 px
 * кнопка «Закрыть» на всю ширину (стили — в `app/frontend/src/index.css` и
 * `Workspace.module.css`).
 */
export function PlatformAnnouncement({
  announcements,
}: {
  announcements: PlatformAnnouncement[];
}): JSX.Element | null {
  const [closing, setClosing] = useState<Set<number>>(new Set());
  const [closed, setClosed] = useState<Set<number>>(new Set());
  const [errors, setErrors] = useState<Record<number, string>>({});

  const handleClose = useCallback(
    async (id: number): Promise<void> => {
      setClosing((current) => new Set([...current, id]));
      setErrors((current) => {
        const next = { ...current };
        delete next[id];
        return next;
      });
      try {
        await api.markAnnouncementRead(id);
        setClosing((current) => {
          const next = new Set(current);
          next.delete(id);
          return next;
        });
        setClosed((current) => new Set([...current, id]));
      } catch {
        setClosing((current) => {
          const next = new Set(current);
          next.delete(id);
          return next;
        });
        setErrors((current) => ({
          ...current,
          [id]: 'Не удалось закрыть объявление. Проверьте соединение и попробуйте ещё раз.',
        }));
      }
    },
    [],
  );

  const items: PlatformAnnouncement[] = Array.isArray(announcements)
    ? announcements.filter((item) => !closed.has(item.id))
    : [];
  if (items.length === 0) return null;

  return (
    <section
      className="platform-announcements"
      aria-label="Объявления платформы"
      data-testid="platform-announcement-bar"
    >
      {items.map((item) => (
        <article
          key={item.id}
          className="platform-announcement"
          aria-labelledby={`platform-announcement-title-${item.id}`}
          data-testid="platform-announcement"
        >
          <span className="platform-announcement__icon" aria-hidden="true">
            <WorkspaceIcon name="info" />
          </span>
          <div className="platform-announcement__body">
            <h2
              className="platform-announcement__title"
              id={`platform-announcement-title-${item.id}`}
              data-testid="platform-announcement-title"
            >
              {item.title}
            </h2>
            <p className="platform-announcement__text" data-testid="platform-announcement-text">
              {item.text}
            </p>
          </div>
          <button
            className="btn btn--ghost btn--compact platform-announcement__close"
            type="button"
            disabled={closing.has(item.id)}
            aria-busy={closing.has(item.id) ? true : undefined}
            data-testid="platform-announcement-close"
            onClick={() => void handleClose(item.id)}
          >
            {closing.has(item.id) ? 'Закрываем…' : 'Закрыть'}
          </button>
          {errors[item.id] !== undefined && (
            <p
              className="platform-announcement__error"
              role="alert"
              data-testid="platform-announcement-error"
            >
              {errors[item.id]}
            </p>
          )}
        </article>
      ))}
    </section>
  );
}
