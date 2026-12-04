import { describe, expect, it } from 'vitest';

import { NGINX_CONFIG, location } from './test/nginxConfig';

/**
 * Проверка адреса API в nginx.
 *
 * Без `resolver` nginx запоминает IP `api` при старте. После пересоздания
 * контейнера старый IP может достаться другому сервису (так `/api/` попал в
 * `operator-api`, и вход сломался). Переменная в `proxy_pass` вместе с
 * `resolver` заставляет nginx разрешать имя заново.
 */
describe('API upstream в nginx: имя резолвится заново', () => {
  it('в конфиге есть Docker resolver', () => {
    expect(NGINX_CONFIG).toContain('resolver 127.0.0.11 valid=10s;');
  });

  it('/api/ проксируется через переменную, а не через закэшированный IP', () => {
    const api = location('/api/');
    expect(api).toContain('set $api_upstream api;');
    expect(api).toContain('proxy_pass http://$api_upstream:8000;');
    expect(api).not.toContain('proxy_pass http://api:8000;');
  });
});
