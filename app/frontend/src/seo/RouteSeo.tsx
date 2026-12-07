import { useMemo } from 'react';
import { useLocation } from 'react-router-dom';

import { metaForPath } from './meta';
import { usePageMeta } from './usePageMeta';

/**
 * Клиентские метаданные по маршруту: компонент без разметки, `return null`.
 *
 * Стоит рядом с `MetrikaGate` и по той же причине: он живёт вне маршрутов, поэтому
 * видит каждый переход, включая внутренние (без перезагрузки). Серверные
 * `canonical` и `X-Robots-Tag` из `nginx.conf` описывают только первую загрузку —
 * после SPA-перехода заголовок и теги обязаны догнать новый адрес.
 *
 * `metaForPath` для кабинета возвращает `title: null`: заголовок раздела ставит
 * `Cabinet.tsx`, и общий слой не должен его перетирать.
 */
export function RouteSeo(): null {
  const { pathname } = useLocation();
  const meta = useMemo(() => metaForPath(pathname), [pathname]);

  usePageMeta(meta);

  return null;
}
