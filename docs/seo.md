# SEO: индексация сайта

Сайт — SPA: `index.html` отдаёт пустую оболочку, контент рисует JS. Поэтому
индексацию держат три слоя, и все они обязаны совпадать:

1. **Файлы `public/robots.txt` и `public/sitemap.xml`** — Vite копирует их в
   `dist/` как есть. В репозитории вместо домена стоит плейсхолдер
   `__SITE_ORIGIN__`.
2. **nginx** (`app/frontend/nginx.conf`) — подставляет `https://$host` вместо
   плейсхолдера в `robots.txt`, `sitemap.xml` и `index.html`; считает canonical
   по `$request_uri` (а не по `$uri`, который после `try_files` равен
   `/index.html`); отдаёт `X-Robots-Tag` из карты `$robots_tag`.
3. **Клиент** (`src/seo/*`) — повторяет то же для SPA-переходов: `title`,
   `description`, `canonical`, `meta[name=robots]` меняются без перезагрузки.

Домен в репозитории не хранится: он приходит из `$host`. Ни `build-arg`, ни
переменная сборки для этого не нужны.

## Карта путей

| Путь | robots | canonical |
|---|---|---|
| `/`, `/pricing`, `/documents/*` | `index, follow` | на себя |
| `/login`, `/register` | `noindex, follow` | `/` |
| `/cabinet/*`, `/preview/*`, `/su/*`, `/activate*`, `/forgot-password` | `noindex, nofollow` | адрес запроса (`/su/*` — `/`) |
| неизвестный путь | `noindex, nofollow` | адрес запроса |

`/su/:token` намеренно канонизируется на `/`: в адресе лежит одноразовый токен
входа, и он не должен попадать в разметку для ботов.

## Как проверить на стенде

`BASE` — адрес стенда с TLS (`https://<apex-домен>`). На локальном стенде без
TLS canonical будет `https://localhost` — это нормально только локально.

```bash
BASE=https://<apex-домен>

# robots и sitemap — настоящие файлы, а не SPA-фолбэк
curl -sS -o /dev/null -w '%{http_code} %{content_type}\n' "$BASE/robots.txt"   # 200 text/plain
curl -sS -o /dev/null -w '%{http_code} %{content_type}\n' "$BASE/sitemap.xml"  # 200 application/xml
curl -sS "$BASE/robots.txt" | grep -E 'Disallow: /(cabinet|preview|su)/'
curl -sS "$BASE/robots.txt" | grep -F "Sitemap: $BASE/sitemap.xml"
test "$(curl -sS "$BASE/sitemap.xml" | grep -c '<loc>')" = 6

# canonical подставляется сервером и различается по путям
curl -sS "$BASE/" | grep -F "<link rel=\"canonical\" href=\"$BASE/\""
curl -sS "$BASE/pricing" | grep -F "<link rel=\"canonical\" href=\"$BASE/pricing\""
curl -sS "$BASE/" | grep -F '__SITE_ORIGIN__' && echo 'ПЛЕЙСХОЛДЕР НЕ ПОДСТАВЛЕН'

# noindex служебных
curl -sSI "$BASE/preview/pricing" | grep -i '^x-robots-tag: noindex'
curl -sSI "$BASE/cabinet/" | grep -i '^x-robots-tag: noindex'
curl -sSI "$BASE/su/abc" | grep -i '^x-robots-tag: noindex'
curl -sSI "$BASE/login" | grep -i '^x-robots-tag: noindex, follow'
curl -sSI "$BASE/" | grep -i '^x-robots-tag: all'

# регресс: метрики по-прежнему закрыты
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/metrics"   # 404
```

## Ручная часть вне кода

1. **Яндекс.Вебмастер**: добавить `https://<apex-домен>`, подтвердить права
   (DNS TXT или файл), проверить «Индексирование → Страницы в поиске» и
   «Диагностика», отправить `https://<apex-домен>/sitemap.xml`.
2. **Google Search Console**: добавить домен (Domain property через DNS TXT),
   подтвердить, отправить sitemap, проверить URL Inspection для `/` и `/pricing`.
3. **DNS**: A/AAAA для apex и `www` (или CNAME `www` → apex), TTL; `www` и apex
   указывают на один сервер.
4. **TLS**: сертификат валиден для apex и `www`; цепочки `http → https`,
   `www → apex` без циклов.
5. **Логи Caddy/nginx**: приходят ли YandexBot и Googlebot, какие коды получают
   на `/`, `/robots.txt`, `/sitemap.xml`.
6. **PageSpeed Insights**: снять реальные Core Web Vitals по прод-URL.
7. Через 2–4 недели: `site:<apex-домен>` в Яндексе и Google, «Страницы в
   поиске» в Вебмастере. Если страниц мало — отдельная задача на пререндер.

## Ограничения

- `sub_filter` не применяется к ответу с `Content-Encoding`: в `nginx.conf`
  сжатие выключено, его делает Caddy снаружи. Если включить `gzip on` в nginx,
  подстановка домена и canonical сломается — проверять curl-ом, тест этого не
  поймает.
- `og:image` нет: растрового ассета 1200×630 в репозитории не существует.
  Это отдельная задача дизайнеру.
- Пререндер/SSR и ленивые чанки кабинета не входили в эту задачу.
- `www → apex` (301) реализован в `caddy/Caddyfile` (#313): `www` отдаёт 301 с
  сохранением пути и query; DNS `www` и сертификат на проде — ручная проверка
  после деплоя.
