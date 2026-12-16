import { useEffect } from 'react';

import type { PageMeta } from './meta';

/**
 * Применение метаданных страницы к `document.head`.
 *
 * Оболочку рисует сервер, но SPA меняет адрес без перезагрузки, поэтому теги
 * правятся точечно: существующий элемент обновляется, отсутствующий создаётся.
 * Так на странице всегда ровно один `description`, один `canonical` и один
 * `robots`, сколько бы переходов ни случилось.
 */

const DESCRIPTION = 'meta[name="description"]';
const ROBOTS = 'meta[name="robots"]';
const CANONICAL = 'link[rel="canonical"]';

function upsertMeta(selector: string, name: string, content: string): void {
  let element = document.head.querySelector<HTMLMetaElement>(selector);
  if (element === null) {
    element = document.createElement('meta');
    element.setAttribute('name', name);
    document.head.append(element);
  }
  element.setAttribute('content', content);
}

function upsertCanonical(href: string): void {
  let element = document.head.querySelector<HTMLLinkElement>(CANONICAL);
  if (element === null) {
    element = document.createElement('link');
    element.setAttribute('rel', 'canonical');
    document.head.append(element);
  }
  element.setAttribute('href', href);
}

/** Абсолютный адрес: canonical обязан быть абсолютным, относительный поисковик не примет. */
export function absoluteUrl(path: string): string {
  const origin = window.location.origin;
  if (path === '/') {
    return `${origin}/`;
  }
  return `${origin}${path.startsWith('/') ? path : `/${path}`}`;
}

/**
 * Записать метаданные в `document.head`.
 *
 * Поля со значением `null` не трогаются: экраны вроде кабинета или документа
 * ставят title сами, и общий слой не должен их затирать.
 */
export function applyPageMeta(meta: PageMeta): void {
  if (meta.title !== null) {
    document.title = meta.title;
  }
  if (meta.description !== null) {
    upsertMeta(DESCRIPTION, 'description', meta.description);
  }
  upsertMeta(ROBOTS, 'robots', meta.robots);
  upsertCanonical(absoluteUrl(meta.canonicalPath));
}

/**
 * Хук применения метаданных. Зависимости — поля, а не объект: `metaForPath`
 * возвращает новый объект на каждый вызов, и эффект по ссылке гонялся бы зря.
 */
export function usePageMeta(meta: PageMeta): void {
  const { title, description, canonicalPath, robots } = meta;

  useEffect(() => {
    applyPageMeta({ title, description, canonicalPath, robots });
  }, [title, description, canonicalPath, robots]);
}
