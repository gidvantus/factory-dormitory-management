import { describe, expect, it } from 'vitest';

import { metaForPath, normalizePath } from './meta';

/**
 * Карта метаданных по маршруту: что поисковик увидит на каждой странице.
 * Правила — из issue #312: публичные индексируются, служебные закрыты, вход и
 * регистрация отдают canonical на главную.
 */
describe('публичные страницы индексируются и канонизируются на себя', () => {
  it.each(['/', '/pricing'])('%s: index и canonical на себя', (path) => {
    const meta = metaForPath(path);
    expect(meta.robots).toBe('index, follow');
    expect(meta.canonicalPath).toBe(path);
    expect(meta.title).toBeTruthy();
    expect(meta.description).toBeTruthy();
  });

  it('/documents/offer: index и canonical на себя, title ставит страница', () => {
    const meta = metaForPath('/documents/offer');
    expect(meta.robots).toBe('index, follow');
    expect(meta.canonicalPath).toBe('/documents/offer');
    expect(meta.title).toBeNull();
  });
});

describe('вход и регистрация закрыты, вес уходит на главную', () => {
  it.each(['/login', '/register'])('%s: noindex, follow и canonical /', (path) => {
    const meta = metaForPath(path);
    expect(meta.robots).toBe('noindex, follow');
    expect(meta.canonicalPath).toBe('/');
  });
});

describe('служебные страницы закрыты от индексации', () => {
  it.each([
    '/forgot-password',
    '/activate',
    '/activate/token-123',
    '/preview/pricing',
    '/preview/constructors/project/x',
    '/cabinet',
    '/cabinet/dormitories',
    '/su/token-123',
  ])('%s: noindex, nofollow', (path) => {
    expect(metaForPath(path).robots).toBe('noindex, nofollow');
  });

  it('канонический адрес кабинета остаётся адресом кабинета', () => {
    expect(metaForPath('/cabinet/shop').canonicalPath).toBe('/cabinet/shop');
  });

  it('токен входа под пользователем не попадает в canonical', () => {
    expect(metaForPath('/su/secret-token').canonicalPath).toBe('/');
  });

  it('title кабинета карта не задаёт: его ставит Cabinet.tsx', () => {
    expect(metaForPath('/cabinet/dormitories').title).toBeNull();
  });
});

describe('неизвестный путь не индексируется', () => {
  it('noindex, nofollow и заголовок 404', () => {
    const meta = metaForPath('/no-such-page');
    expect(meta.robots).toBe('noindex, nofollow');
    expect(meta.title).toContain('не найдена');
  });
});

describe('нормализация адреса', () => {
  it('хвостовой слэш не создаёт второй адрес', () => {
    expect(normalizePath('/pricing/')).toBe('/pricing');
    expect(metaForPath('/pricing/').canonicalPath).toBe('/pricing');
  });

  it('главная остаётся главной', () => {
    expect(normalizePath('/')).toBe('/');
  });

  it('query-string не попадает в путь', () => {
    expect(normalizePath('/pricing?utm=1')).toBe('/pricing');
  });
});
