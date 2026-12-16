import { useEffect, useState } from 'react';

const QUERY = '(prefers-reduced-motion: reduce)';

/** Медиазапрос, если браузер его умеет; в jsdom `matchMedia` может не быть. */
function reducedMotionQuery(): MediaQueryList | null {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return null;
  return window.matchMedia(QUERY);
}

/**
 * Признак «уменьшить движение» с подпиской на изменение настройки.
 *
 * Переключение системной настройки должно гасить новогоднее оформление без
 * перезагрузки страницы: `matchMedia` шлёт `change`, а хук отдаёт новое значение
 * в тот же рендер. Без `matchMedia` (jsdom) считаем, что уменьшения движения нет.
 */
export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => reducedMotionQuery()?.matches ?? false);

  useEffect(() => {
    const query = reducedMotionQuery();
    if (query === null) return;
    setReduced(query.matches);
    const onChange = (event: MediaQueryListEvent): void => setReduced(event.matches);
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
  }, []);

  return reduced;
}
