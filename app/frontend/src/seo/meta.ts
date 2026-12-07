/**
 * Метаданные страниц по маршруту — один источник истины для title, description,
 * canonical и robots.
 *
 * Сервер (`nginx.conf`) уже отдаёт `X-Robots-Tag` и canonical в оболочке, но это
 * адрес *запроса*: SPA дальше живёт без перезагрузки, а `document.title` и
 * `<link rel=canonical>` остаются от первой загрузки. Поэтому карта продублирована
 * на клиенте и применяется на каждый переход (`RouteSeo`). Значения здесь
 * совпадают с `index.html` для `/`: расхождение означает, что сервер и клиент
 * говорят поисковику разное.
 *
 * Правила (issue #312):
 * - `/` и `/pricing` — индексируются, canonical на себя;
 * - `/login`, `/register` — `noindex, follow`, canonical на `/` (тот же лендинг);
 * - `/forgot-password`, `/activate*`, `/preview/*`, `/su/*`, `/cabinet/*` — закрыты;
 * - `/documents/*` — индексируются, canonical на себя, title ставит `Document`;
 * - неизвестный путь — закрыт (мягкий 404 не должен попасть в индекс).
 */

export type RobotsDirective = 'index, follow' | 'noindex, follow' | 'noindex, nofollow';

export interface PageMeta {
  /** `null` — title не трогать: его ставит сам экран (кабинет, документ). */
  title: string | null;
  /** `null` — description не трогать. */
  description: string | null;
  /** Путь канонического адреса без query-string. */
  canonicalPath: string;
  robots: RobotsDirective;
}

export const SITE_TITLE = 'Домовой — CRM учёта проживающих в общежитиях';

export const SITE_DESCRIPTION =
  'Домовой — CRM для учёта рабочих, проживающих в общежитиях: реестр проживающих, комнаты и места, заселение и выселение, отчёты по занятости.';

const PRICING_TITLE = 'Тарифы и цены — Домовой';

const PRICING_DESCRIPTION =
  'Две лицензии — на 6 и на 12 месяцев. Если сотрудников больше, чем включено, докупите места: скидка растёт за каждый полный десяток.';

/** Путь без query-string и без хвостового слэша: `/pricing/` и `/pricing` — один адрес. */
export function normalizePath(pathname: string): string {
  const [path = '/'] = pathname.split(/[?#]/);
  if (path.length > 1 && path.endsWith('/')) {
    return path.replace(/\/+$/, '');
  }
  return path === '' ? '/' : path;
}

function isSection(path: string, section: string): boolean {
  return path === section || path.startsWith(`${section}/`);
}

export function metaForPath(pathname: string): PageMeta {
  const path = normalizePath(pathname);

  if (path === '/') {
    return {
      title: SITE_TITLE,
      description: SITE_DESCRIPTION,
      canonicalPath: '/',
      robots: 'index, follow',
    };
  }

  if (path === '/pricing') {
    return {
      title: PRICING_TITLE,
      description: PRICING_DESCRIPTION,
      canonicalPath: '/pricing',
      robots: 'index, follow',
    };
  }

  // Вход и регистрация открывают тот же лендинг модальным окном: индексировать
  // их незачем, а canonical уводит вес на главную.
  if (path === '/login' || path === '/register') {
    return {
      title: SITE_TITLE,
      description: SITE_DESCRIPTION,
      canonicalPath: '/',
      robots: 'noindex, follow',
    };
  }

  if (path === '/forgot-password') {
    return {
      title: 'Восстановление пароля — Домовой',
      description: null,
      canonicalPath: path,
      robots: 'noindex, nofollow',
    };
  }

  if (isSection(path, '/activate')) {
    return {
      title: 'Активация аккаунта — Домовой',
      description: null,
      canonicalPath: path,
      robots: 'noindex, nofollow',
    };
  }

  if (isSection(path, '/preview')) {
    return { title: null, description: null, canonicalPath: path, robots: 'noindex, nofollow' };
  }

  // В адресе `/su/:token` лежит одноразовый токен входа: в canonical его не
  // выносим, иначе бот, исполнивший JS, прочитает чужой токен из разметки.
  if (isSection(path, '/su')) {
    return { title: null, description: null, canonicalPath: '/', robots: 'noindex, nofollow' };
  }

  // Заголовок кабинета ставит `Cabinet.tsx` по разделу; здесь его не перетираем.
  if (isSection(path, '/cabinet')) {
    return { title: null, description: null, canonicalPath: path, robots: 'noindex, nofollow' };
  }

  // Юридические документы индексируются, но title и description у них свои —
  // из ответа API, поэтому их ставит `Document.tsx`.
  if (isSection(path, '/documents')) {
    return { title: null, description: null, canonicalPath: path, robots: 'index, follow' };
  }

  return {
    title: 'Страница не найдена — Домовой',
    description: null,
    canonicalPath: path,
    robots: 'noindex, nofollow',
  };
}
