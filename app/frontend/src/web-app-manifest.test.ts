import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import { NGINX_CONFIG, location } from './test/nginxConfig';

/**
 * Имя установленного веб-приложения на iPhone (#435). iOS берёт подпись под
 * иконкой на домашнем экране из `apple-mobile-web-app-title` и web manifest, а
 * не из `document.title` вкладки («Обзор — Домовой»). Без этих файлов системная
 * строка пуша показывала «from Обзор — Домовой».
 *
 * Тест текстовый, как `home-screen-icon.test.ts` и `nginx-cache.test.ts`:
 * манифест и отдачу nginx иначе видно только на iPhone или на стенде.
 */
const SHELL = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8');
const MANIFEST_PATH = resolve(process.cwd(), 'public/manifest.webmanifest');
const MANIFEST_TEXT = existsSync(MANIFEST_PATH) ? readFileSync(MANIFEST_PATH, 'utf8') : '';
const ICON_PATH = resolve(process.cwd(), 'public/apple-touch-icon.png');

interface Manifest {
  name?: unknown;
  short_name?: unknown;
  start_url?: unknown;
  scope?: unknown;
  display?: unknown;
  background_color?: unknown;
  theme_color?: unknown;
  icons?: Array<{ src?: unknown; sizes?: unknown; type?: unknown }>;
}

describe('web manifest установленного приложения', () => {
  it('public/manifest.webmanifest существует и содержит валидный JSON', () => {
    expect(existsSync(MANIFEST_PATH)).toBe(true);
    expect(() => JSON.parse(MANIFEST_TEXT) as unknown).not.toThrow();
  });

  it('имя и короткое имя — «Домовой», старт — кабинет', () => {
    const manifest = JSON.parse(MANIFEST_TEXT) as Manifest;
    expect(manifest.name).toBe('Домовой');
    expect(manifest.short_name).toBe('Домовой');
    expect(manifest.start_url).toBe('/cabinet');
    expect(manifest.scope).toBe('/');
    expect(manifest.display).toBe('standalone');
  });

  it('цвета взяты из брендовых токенов: cream-50 и ink-900', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf8');
    expect(css).toContain('--cream-50: #fffdf9;');
    expect(css).toContain('--ink-900: #27313d;');
    const manifest = JSON.parse(MANIFEST_TEXT) as Manifest;
    expect(manifest.background_color).toBe('#fffdf9');
    expect(manifest.theme_color).toBe('#27313d');
  });

  it('иконка — существующий apple-touch-icon.png 180×180', () => {
    const manifest = JSON.parse(MANIFEST_TEXT) as Manifest;
    expect(Array.isArray(manifest.icons)).toBe(true);
    expect(manifest.icons).toContainEqual({
      src: '/apple-touch-icon.png',
      sizes: '180x180',
      type: 'image/png',
    });
    expect(existsSync(ICON_PATH)).toBe(true);
  });
});

describe('оболочка index.html подключает имя «Домовой»', () => {
  it('подключает web manifest ровно одной ссылкой', () => {
    expect(SHELL).toContain('<link rel="manifest" href="/manifest.webmanifest" />');
    expect(SHELL.match(/rel="manifest"/g)).toHaveLength(1);
  });

  it('задаёт apple-mobile-web-app-title «Домовой» ровно одним мета-тегом', () => {
    expect(SHELL).toContain('<meta name="apple-mobile-web-app-title" content="Домовой" />');
    expect(SHELL.match(/name="apple-mobile-web-app-title"/g)).toHaveLength(1);
  });

  it('сохраняет существующие apple-touch-icon, canonical и og-теги', () => {
    expect(SHELL).toContain('<link rel="apple-touch-icon" href="/apple-touch-icon.png" />');
    expect(SHELL).toContain('<link rel="canonical" href="__SITE_ORIGIN____SITE_PATH__" />');
    expect(SHELL).toContain('<meta property="og:site_name" content="Домовой" />');
  });
});

describe('nginx отдаёт манифест файлом с типом application/manifest+json', () => {
  it('есть точный location для /manifest.webmanifest', () => {
    expect(NGINX_CONFIG).toMatch(/location\s+=\s+\/manifest\.webmanifest\s*\{/);
    const block = location('= /manifest.webmanifest');
    expect(block).toContain('application/manifest+json');
    expect(block).not.toContain('try_files');
    expect(block).not.toContain('proxy_pass');
  });

  it('SPA-фолбэк для остальных путей не сломан', () => {
    expect(NGINX_CONFIG).toMatch(/try_files\s+\$uri\s+\$uri\/\s+\/index\.html/);
  });
});
