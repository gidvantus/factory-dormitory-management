import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import { NGINX_CONFIG, location } from './test/nginxConfig';

/**
 * SEO-контракт раздачи: robots/sitemap отдаются файлами, canonical подставляет
 * сервер, noindex служебных путей — заголовком.
 *
 * Проверяется текстом, как `nginx-cache.test.ts`: nginx в jsdom не запустить, а
 * ошибка в `map` или `sub_filter` видна только на стенде или в поиске — то есть
 * слишком поздно. Чтение и разбор `location` живут в `test/nginxConfig.ts`.
 */
const ROBOTS = readFileSync(resolve(process.cwd(), 'public/robots.txt'), 'utf8');
const SITEMAP = readFileSync(resolve(process.cwd(), 'public/sitemap.xml'), 'utf8');
const SHELL = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8');

describe('robots.txt и sitemap.xml — настоящие файлы, а не SPA-фолбэк', () => {
  it.each(['= /robots.txt', '= /sitemap.xml'])(
    '%s отдаётся статикой с подстановкой домена',
    (path) => {
      const block = location(path);
      expect(block).toContain("sub_filter '__SITE_ORIGIN__'");
      expect(block).toContain('sub_filter_once off');
      expect(block).not.toContain('try_files');
      expect(block).not.toContain('proxy_pass');
    },
  );

  it('robots.txt закрывает кабинет, макеты, вход под пользователем и API', () => {
    for (const path of ['/cabinet/', '/preview/', '/su/', '/api/']) {
      expect(ROBOTS).toContain(`Disallow: ${path}`);
    }
  });

  it('robots.txt ссылается на sitemap с плейсхолдером домена', () => {
    expect(ROBOTS).toContain('Sitemap: __SITE_ORIGIN__/sitemap.xml');
  });

  it('sitemap.xml содержит ровно шесть публичных адресов', () => {
    expect(SITEMAP).toContain('xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"');
    expect(SITEMAP.match(/<loc>/g)).toHaveLength(6);
    for (const path of [
      '/',
      '/pricing',
      '/documents/privacy-policy',
      '/documents/personal-data-consent',
      '/documents/terms-of-use',
      '/documents/offer',
    ]) {
      expect(SITEMAP).toContain(`<loc>__SITE_ORIGIN__${path}</loc>`);
    }
  });

  it('в sitemap.xml нет lastmod, который нечем подтвердить', () => {
    expect(SITEMAP).not.toContain('<lastmod>');
  });
});

describe('canonical и X-Robots-Tag подставляет сервер', () => {
  it('canonical считается по $request_uri, а не по $uri', () => {
    expect(NGINX_CONFIG).toMatch(/map\s+\$request_uri\s+\$canonical_path\s*\{/);
    // `$request_uri` переживает внутренний редирект `try_files` на /index.html.
    expect(NGINX_CONFIG).toMatch(/map\s+\$request_uri\s+\$canonical_path\s*\{[^}]*\$request_uri/);
  });

  it('canonical срезает хвостовой слэш и прячет токен одноразового входа', () => {
    const map = /map\s+\$request_uri\s+\$canonical_path\s*\{([^}]*)\}/.exec(NGINX_CONFIG);
    expect(map).not.toBeNull();
    const body = map?.[1] ?? '';
    // `/pricing/` не должен объявлять себя каноническим отдельно от `/pricing`.
    expect(body).toContain('~^(?<trimmed>.+?)/+');
    // `/su/:token` и `/activate/:token` не попадают в canonical и `og:url`.
    expect(body).toContain('~^/(?:su|activate)(?:[/?]|$)');
  });

  it('карта noindex объявлена и различает служебные пути', () => {
    const map = /map\s+\$request_uri\s+\$robots_tag\s*\{([^}]*)\}/.exec(NGINX_CONFIG);
    expect(map).not.toBeNull();
    const body = map?.[1] ?? '';
    expect(body).toMatch(/\^\/preview\/\s+"noindex, nofollow"/);
    expect(body).toMatch(/\^\/cabinet\(\?:\[\/\?\]\|\$\)\s+"noindex, nofollow"/);
    expect(body).toMatch(/\^\/su\(\?:\[\/\?\]\|\$\)\s+"noindex, nofollow"/);
    expect(body).toMatch(/\^\/activate\(\?:\[\/\?\]\|\$\)\s+"noindex, nofollow"/);
    expect(body).toMatch(/\^\/forgot-password\(\?:\[\/\?\]\|\$\)\s+"noindex, nofollow"/);
    expect(body).toMatch(/\^\/login\(\?:\[\/\?\]\|\$\)\s+"noindex, follow"/);
    expect(body).toMatch(/\^\/register\(\?:\[\/\?\]\|\$\)\s+"noindex, follow"/);
    // Граница пути — `?` тоже: `/login?next=/cabinet` обязан остаться noindex.
    expect(body).toContain('[/?]');
  });

  it('оболочка получает canonical и robots-заголовок', () => {
    const block = location('= /index.html');
    expect(block).toContain("sub_filter '__SITE_ORIGIN__' 'https://$host'");
    expect(block).toContain("sub_filter '__SITE_PATH__' '$canonical_path'");
    expect(block).toContain('add_header X-Robots-Tag $robots_tag always');
    expect(block).toContain('add_header Cache-Control "no-cache"');
  });

  it('служебные пути не проксируются в API', () => {
    for (const path of ['= /robots.txt', '= /sitemap.xml', '= /index.html']) {
      expect(location(path)).not.toContain('proxy_pass');
    }
  });
});

describe('оболочка index.html', () => {
  it('несёт canonical и og:url с плейсхолдерами домена и пути', () => {
    expect(SHELL).toContain('<link rel="canonical" href="__SITE_ORIGIN____SITE_PATH__" />');
    expect(SHELL).toContain('<meta property="og:url" content="__SITE_ORIGIN____SITE_PATH__" />');
    expect(SHELL).toContain('<meta property="og:type" content="website" />');
    expect(SHELL).toContain('<meta property="og:site_name" content="Домовой" />');
    expect(SHELL).toContain('<meta property="og:locale" content="ru_RU" />');
    expect(SHELL).toContain('<meta name="twitter:card" content="summary" />');
  });

  it('несёт JSON-LD Organization и SoftwareApplication с абсолютным адресом', () => {
    expect(SHELL).toContain('<script type="application/ld+json">');
    expect(SHELL).toContain('"@type": "Organization"');
    expect(SHELL).toContain('"@type": "SoftwareApplication"');
    expect(SHELL).toContain('"url": "__SITE_ORIGIN__/"');
  });

  it('не тянет og:image, которого нет в репозитории', () => {
    expect(SHELL).not.toContain('og:image');
  });
});
