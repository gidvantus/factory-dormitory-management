# HTTPS, домен и сертификат (Let's Encrypt через Caddy)

Боевой стенд отдаётся наружу по HTTPS. TLS терминирует контейнер **caddy**
(корневой `docker-compose.yml`, профиль `tls`), он же получает и продлевает
сертификаты Let's Encrypt. На хосте ничего не устанавливается: nginx и certbot
на сервере не нужны, конфигурация живёт в репозитории (`caddy/Caddyfile`).

## Как устроено

```text
интернет
  │
  ├─ :80  ── acme-челлендж (Caddy обслуживает сам)
  │       ── /healthz → 200 «ok» без редиректа
  │       ── всё остальное → 301 на https://<домен>/…
  │
  └─ :443 ── TLS (сертификаты Let's Encrypt)
          ├─ <домен> ── reverse_proxy web:80 ── nginx фронта
          │                                  ├─ /      → SPA
          │                                  └─ /api/  → api:8000
          ├─ www.<домен> ── 301 → https://<домен>/… (канонический хост — apex)
          ├─ operator.<домен> ── reverse_proxy operator-web:80 ── nginx кабинета
          │                                             ├─ /      → SPA кабинета
          │                                             └─ /api/  → operator-api:8000
          └─ monitor.<домен> ── basic_auth ── reverse_proxy grafana:3000
          │                                   (стек monitor/, docs/monitoring.md)
          └─ logs.<домен> ── basic_auth ── reverse_proxy dozzle:8080
                                            (там же: живые логи контейнеров)
```

- Caddy выпускает сертификаты на `SITE_DOMAIN`, `www.SITE_DOMAIN`,
  `operator.SITE_DOMAIN`, `monitor.SITE_DOMAIN` и `logs.SITE_DOMAIN` сам, там же
  их и продлевает (за 30 дней до истечения).
  Это пять имён и пять отдельных сертификатов. Аккаунт ACME и сертификаты
  лежат в томе `caddy_data` и переживают пересборку контейнера.
- `www.SITE_DOMAIN` покрыт сертификатом, но контент по нему не отдаётся:
  отдельный блок `www.` в `caddy/Caddyfile` отвечает постоянным 301 на apex
  (`https://<домен>{uri}`). TLS-хендшейк на `www` проходит, а браузер и
  поисковик сразу получают канонический адрес без `www`.
- API проксируется с того же origin, что и SPA: `/api/` уводит на `api:8000`
  nginx фронта (`app/frontend/nginx.conf`), поэтому CORS и второй домен для API
  не нужны — `Access-Control-Allow-Origin` в API выключен намеренно.
- Локально профиль `tls` не поднимается: `docker compose up -d` не создаёт
  `caddy`, стенд разработчика работает как раньше и порты `FRONTEND_PORT` /
  `API_PORT` не меняются.

## Домен

- Домен **не вписан в `Caddyfile`**: он приходит из `.env` (`SITE_DOMAIN`) и
  подставляется в конфиг при старте контейнера. Один и тот же файл работает для
  любого домена, а в репозитории нет значения, которое пришлось бы менять перед
  каждым деплоем.
- `SITE_DOMAIN` — только имя: без схемы, без пути и без `www`. `www`-вариант
  Caddyfile добавляет сам (`www.{$SITE_DOMAIN}`) и отдаёт с него 301 на apex,
  поддомен кабинета оператора собирается как `operator.{$SITE_DOMAIN}` —
  отдельной переменной для него нет намеренно: любая новая обязательная
  переменная — ещё один способ уронить весь Caddyfile опечаткой, а вместе с
  ним и основной кабинет.
- Канонический хост — apex без `www`: `https://<домен>`. `www` — только
  редирект (301) на него с сохранением пути и query-string (`{uri}`).
- Запросы по нашим хостам (`<домен>`, `operator.<домен>`,
  `monitor.<домен>`, `logs.<домен>`) редиректятся **на тот же хост** по HTTPS:
  матчер `@ourhost` в блоке `:80` знает эти четыре имени,
  поэтому `http://operator.<домен>/login` уходит на
  `https://operator.<домен>/login`, а не на основной домен. `www` в матчере
  намеренно нет: `http://www.<домен>/…` уходит одним хопом на
  `https://<домен>/…` через catch-all ниже, а не на `https://www`, иначе
  получилась бы цепочка из двух редиректов. Запросы по IP или
  чужому `Host` уходят на канонический `https://<домен>`: сертификата на
  IP-адрес не существует, и без этого редиректа браузер показывал бы
  «Подключение не защищено» уже после перехода на HTTPS. `/healthz` в этом
  блоке отвечает 200 без редиректа — на нём healthcheck контейнера caddy.
- Если `SITE_DOMAIN` пуст, Caddyfile в этом месте не собирается и контейнер не
  стартует. Это защита от случайного запуска ACME без домена, а не дефект.

## DNS

Нужны **пять A-записей** на адрес сервера: apex, `www`, `operator`, `monitor` и
`logs`:

| Тип | Имя | Значение | TTL |
|---|---|---|---|
| A | `@` (или пусто) | адрес сервера | 600 |
| A | `www` | адрес сервера | 600 |
| A | `operator` | адрес сервера | 600 |
| A | `monitor` | адрес сервера | 600 |
| A | `logs` | адрес сервера | 600 |

`operator` — поддомен кабинета оператора; без него ACME не выпустит на него
сертификат, а шаг 18 деплоя покраснеет. `monitor` — вход в мониторинг, `logs` —
живой просмотр логов (`docs/monitoring.md`); без них сертификат на эти имена не
выпустится, но деплой мониторинга об этом только предупредит (`::warning::`), а
не покраснеет. Проверка резолва — та же, что ниже.

Правила:

- **AAAA-записи быть не должно** — если у сервера нет IPv6, лишняя запись ломает
  валидацию Let's Encrypt;
- не включать прокси/CDN: ACME нужен прямой ответ сервера на портах 80 и 443;
- проверка резолва: `nslookup <домен>` → адрес сервера. Кириллицу `nslookup` не
  понимает — имя надо проверять в punycode (`xn--…`), в таком же виде оно
  попадает в `SITE_DOMAIN`, если домен кириллический.

## `.env` на сервере

`.env` правится руками на сервере и деплоем не перезаписывается. Для HTTPS
нужны строки:

| Переменная | Значение | Зачем |
|---|---|---|
| `SITE_DOMAIN` | `<домен>` (без схемы и без `www`) | домен, на который выпускается сертификат |
| `ACME_EMAIL` | адрес почты в ASCII | письма об истечении сертификата от Let's Encrypt |
| `CADDY_ACME_CA` | `https://acme-v02.api.letsencrypt.org/directory` | боевая ACME-директория (staging — только для первой проверки) |
| `FRONTEND_PORT` | `127.0.0.1:8081` | **обязательно**: порт 80 нужен caddy, иначе `bind: address already in use` |
| `API_PORT` | `127.0.0.1:8001` | **обязательно**: иначе API остаётся опубликованным на всех интерфейсах в обход TLS (`http://<ip>:8001`), и пароль с cookie сессии ходят открытым текстом |
| `FRONTEND_BASE_URL` | `https://<домен>` | из него собирается ссылка активации в письме, иначе она остаётся `http://localhost:8080` |
| `SESSION_COOKIE_SECURE` | `true` | cookie сессии `crm_session` отдаётся только по https |
| `JWT_SECRET` | случайная строка, не короче 32 символов | **обязательно**: секрет подписи сессии `crm_session`. Заглушка `local-stand-only-secret-change-me-32-chars` из `.env.example` проходит проверку длины в коде, поэтому её отбивает деплой, а не приложение |
| `MONITOR_BASIC_AUTH_USER` | `monitor` | логин входа на `monitor.<домен>`; читается блоком `monitor.` в `caddy/Caddyfile` |
| `MONITOR_BASIC_AUTH_HASH` | bcrypt-хеш из `caddy hash-password`, **с удвоенными `$`** | пароль входа на `monitor.<домен>`. Пустое значение роняет конфиг caddy целиком; одиночные `$` compose съедает — подробности в `docs/monitoring.md`. Пару генерирует `deploy-monitoring.yml`, руками её не пишут |
| `LOGS_BASIC_AUTH_USER` | `logs` | логин входа на `logs.<домен>`; читается блоком `logs.` в `caddy/Caddyfile` |
| `LOGS_BASIC_AUTH_HASH` | тот же bcrypt-хеш, что у `MONITOR_BASIC_AUTH_HASH` | пароль входа на `logs.<домен>`: пароль общий, логин свой. Деплой копирует хеш из пары мониторинга, поэтому отдельного пароля в `monitor/.env` нет |

`FRONTEND_PORT=127.0.0.1:8081` публикует фронт только на локальный адрес
сервера — для отладки и проверок с самого сервера. Наружу его больше не
публикуем: снаружи всё идёт через caddy.

`API_PORT=127.0.0.1:8001` закрывает то же самое для API: по умолчанию compose
публикует его на всех интерфейсах (`"${API_PORT:-8001}:8000"`), и без этой
строки защищённый домен даёт второй, открытый вход в обход TLS — снаружи он
доступен любому сканеру портов. Caddy проксирует API внутри сети проекта
(`web` → `api:8000`), публикация на хост ему не нужна. На локальном стенде
`API_PORT` остаётся как был: это настройка сервера.

В `.env.example` в репозитории эти значения не включены намеренно:
`FRONTEND_PORT` по умолчанию `8080`, `SESSION_COOKIE_SECURE` — `false`, а
`SITE_DOMAIN` и `ACME_EMAIL` пусты. Это настройки сервера, а не локального
стенда.

`JWT_SECRET` — того же рода настройка сервера. В `.env.example` лежит заглушка
`local-stand-only-secret-change-me-32-chars`, и `env_file` с `required: true`
(`docker-compose.yml`) подставляет её в контейнер молча, если строки нет в
`.env` сервера. Длины заглушки хватает: `app/backend/app/config.py` требует
минимум 16 символов, поэтому приложение отличить её от боевого секрета не
может. Отбивает заглушку шаг 7 деплоя — он же называет ключ в сообщении об
ошибке. Боевой секрет: случайная строка не короче 32 символов, своя у каждого
стенда.

Отдельно от HTTPS стоит `TRUSTED_PROXY_NETWORKS` — сети, которым API верит как
прокси при определении IP клиента для журнала аудита
(`app/backend/app/main.py:client_ip`). В `.env.example` лежит умолчание из кода:
loopback и `10.0.0.0/8`, `172.16.0.0/12`. Если Docker на сервере раздаёт адреса
из другой сети (`default-address-pools` в `daemon.json`, например `192.168.x`),
или перед API стоит ещё один прокси в публичной сети, добавьте её значение
через запятую в `.env` сервера — иначе цепочка `X-Forwarded-For` не читается и
в журнале остаётся адрес контейнера nginx.

## Запуск и первый выпуск сертификата

На сервере, в каталоге проекта:

```bash
docker compose --profile tls up -d --build
```

**Первый выпуск делать на staging**, иначе неудачные попытки съедают лимиты
Let's Encrypt (5 неудачных валидаций в час на домен):

1. в `.env`: `CADDY_ACME_CA=https://acme-staging-v02.api.letsencrypt.org/directory`;
2. `docker compose --profile tls up -d --force-recreate caddy`;
3. убедиться, что сертификат выпущен (браузер на staging покажет
   предупреждение — это ожидаемо):

   ```bash
   docker logs <caddy-контейнер> --tail 30 | grep -i "certificate obtained"
   ```

4. вернуть боевой ACME (`https://acme-v02.api.letsencrypt.org/directory`) и
   пересоздать контейнер:

   ```bash
   docker compose --profile tls up -d --force-recreate caddy
   ```

Дальше продление автоматическое. Том `caddy_data` **удалять нельзя**: вместе с
ним уходят аккаунт ACME и сертификаты, а новый аккаунт упирается в лимиты.

## Проверка

С сервера (обращение к 127.0.0.1, но с настоящим `Host`/SNI домена):

```bash
curl -s -o /dev/null -w '%{http_code}\n' --resolve <домен>:443:127.0.0.1 https://<домен>/healthz   # 200
curl -s -o /dev/null -w '%{http_code}\n' --resolve <домен>:443:127.0.0.1 https://<домен>/api/health # 200
curl -s -o /dev/null -w '%{http_code}\n' http://localhost/healthz                                  # 200 (без редиректа!)
curl -sI http://<домен>/ | head -1                                                                 # 301 → https
curl -sI https://www.<домен>/pricing | head -1                                                    # 301 → https://<домен>/pricing
curl -sI 'https://www.<домен>/pricing?x=1' | grep -i '^location:'                                 # https://<домен>/pricing?x=1 (путь и query сохранены)
```

Кабинет оператора на поддомене и редирект на тот же хост:

```bash
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' --resolve operator.<домен>:80:127.0.0.1 http://operator.<домен>/login  # 301 https://operator.<домен>/login
curl -s -w '\n' --resolve operator.<домен>:443:127.0.0.1 https://operator.<домен>/healthz                                       # ok, 200
curl -s -o /dev/null -w '%{http_code}\n' --resolve operator.<домен>:443:127.0.0.1 https://operator.<домен>/api/health          # 200
```

Выпуск сертификата на поддомен должен быть **ровно один** — повторные прогоны
деплоя «на всякий случай» расходуют лимит Let's Encrypt (пять дублей в неделю):

```bash
docker compose --profile tls logs --timestamps caddy | grep 'certificate obtained successfully'
```

Срок и издатель сертификата:

```bash
echo | openssl s_client -connect <домен>:443 -servername <домен> 2>/dev/null | openssl x509 -noout -issuer -dates
```

Конфиг внутри контейнера без перезапуска:

```bash
docker logs <caddy-контейнер> --tail 50
docker exec <caddy-контейнер> caddy validate --config /etc/caddy/Caddyfile
docker exec <caddy-контейнер> caddy reload --config /etc/caddy/Caddyfile
```

## Как добавить ещё домен

1. A-запись на адрес сервера (AAAA — нет);
2. блок в `caddy/Caddyfile`:
   `example.ru { reverse_proxy <сервис>:<порт> }`;
3. применить конфиг: `docker exec <caddy-контейнер> caddy reload --config /etc/caddy/Caddyfile`
   — сертификат выпустится автоматически.

## Почему каталог `caddy/`, а не один файл

В compose примонтирован каталог (`./caddy:/etc/caddy:ro`). Если примонтировать
отдельный файл и заменить его снаружи, bind-mount продолжает указывать на старый
inode, и контейнер видит прежнюю версию — правки не применяются. С каталогом
конфиг всегда актуальный. Кроме того, работающий Caddy держит конфиг в памяти:
после обновления файла нужен `caddy reload` (или
`docker compose --profile tls up -d --force-recreate caddy`).

## Откат на HTTP

```bash
# на сервере
docker compose --profile tls stop caddy
# в .env: FRONTEND_PORT=80
# в .env: SESSION_COOKIE_SECURE=false, FRONTEND_BASE_URL=http://<адрес>
docker compose up -d web
```

Две последние строки обязательны вместе с откатом: при `SESSION_COOKIE_SECURE=true`
API отдаёт `Set-Cookie: crm_session=…; Secure` (`app/backend/app/security.py`), и
браузер по `http://` такую cookie выбрасывает — кабинет будет бесконечно просить
вход; а `FRONTEND_BASE_URL=https://<домен>` отправляет в письме ссылку активации
на домен, которого при откате больше нет. При повторном включении TLS оба
значения возвращают: `SESSION_COOKIE_SECURE=true`, `FRONTEND_BASE_URL=https://<домен>`.

Стенд снова доступен по `http://<адрес>:80` без TLS, как до внедрения. Том
`caddy_data` при откате не удаляется: сертификаты дождутся следующего включения.

## Частые причины сбоя

| Симптом | Причина |
|---|---|
| `bind: address already in use` в логах caddy | порт 80/443 занят: в `.env` не выставлен `FRONTEND_PORT=127.0.0.1:8081` |
| `http://<ip>:8001/api/…` открывается снаружи, в обход домена | в `.env` не выставлен `API_PORT=127.0.0.1:8001`: API опубликован на всех интерфейсах |
| сертификат не выпускается | нет A-записи, есть лишняя AAAA, закрыт порт 80/443 у провайдера, DNS ещё не разошёлся |
| в браузере «не защищено» | выпущен staging-сертификат (вернуть боевой `CADDY_ACME_CA` и пересоздать caddy); сертификат при этом валиден |
| `/healthz` отвечает не 200 | сломан блок `:80` в `caddy/Caddyfile` — он обязан отдавать 200 без редиректа |
| правки `Caddyfile` не применяются | конфиг не перечитан: `caddy reload`; если не помогло — `--force-recreate caddy`. Переменные окружения (`MONITOR_BASIC_AUTH_HASH` и прочие) `reload` не перечитывает вообще: они читаются при старте контейнера, поэтому после правки `.env` нужен `docker compose --profile tls up -d --no-deps caddy` |
| `http://<IP>` ведёт на `https://<IP>`, браузер ругается | в блоке `:80` нет редиректа неизвестных хостов на канонический домен |
| `http://operator.<домен>/…`, `http://monitor.<домен>/…` или `http://logs.<домен>/…` уводит на основной домен | в матчере `@ourhost` блока `:80` нет нужного имени: `operator.{$SITE_DOMAIN}` / `monitor.{$SITE_DOMAIN}` / `logs.{$SITE_DOMAIN}` |
| `operator.<домен>` отдаёт 502 | упал контейнер `operator-web` в сети проекта |
| `logs.<домен>` отдаёт 502 | упал контейнер `dozzle` в сети проекта: `docker compose -f monitor/docker-compose.monitor.yml --env-file monitor/.env logs dozzle` |
| `logs.<домен>` открывается без пароля | в `.env` сервера пустой `LOGS_BASIC_AUTH_HASH`, и Caddy взял заглушку… которой пароль неизвестен, то есть 401 обязан быть при любом значении; открытый адрес означает, что блок `logs.` в `caddy/Caddyfile` не доехал — проверить `docker compose --profile tls exec -T caddy cat /etc/caddy/Caddyfile | grep -c logs` |
| шаг 18 красный только на операторском хосте | нет A-записи `operator.<домен>` или DNS ещё не разошёлся: проверить `dig +short operator.<домен>`, затем `docker compose --profile tls up -d --force-recreate caddy` |
| `monitor.<домен>` или `logs.<домен>` отдают 401 при верном пароле | соответствующий `*_BASIC_AUTH_HASH` попал в `.env` с одиночными `$`: compose интерполирует их и обрезает хеш. Значение в контейнере (`docker compose --profile tls run --rm --no-deps --entrypoint env caddy`) должно быть 60 символов — `docs/monitoring.md` |
| сайт отдаёт 502 | упал контейнер `web` в сети проекта |
| в журнале аудита IP контейнера вместо клиента | сеть прокси не входит в `TRUSTED_PROXY_NETWORKS`: по умолчанию API верит loopback и `10.0.0.0/8`, `172.16.0.0/12`, и на другой сети Docker (`default-address-pools`) цепочка `X-Forwarded-For` игнорируется — добавьте сеть в `TRUSTED_PROXY_NETWORKS` в `.env` |
| caddy не стартует, в логах пустой адрес | не задан `SITE_DOMAIN` в `.env` |

Логи: `docker logs <caddy-контейнер> --tail 100`.

## Порты 80/443 на сервере Vahta

Порты 80 и 443 на сервере проекта Vahta уже заняты её собственным caddy.
CRMDormitory нужен **отдельный сервер** (или отдельная цепочка прокси перед
ним): второй контейнер caddy с теми же портами на той же машине не поднимется.
Адрес сервера и домен выбирает человек; в репозитории их нет.

## Изменения

- 2026-12-07 — `www.<SITE_DOMAIN>` вынесен из блока `reverse_proxy` в отдельный
  блок с постоянным 301 на apex (`redir https://<домен>{uri} permanent`),
  канонический хост — apex без `www`; `www` убран из матчера `@ourhost` блока
  `:80`, поэтому `http://www` идёт на apex одним хопом. Сертификат на `www`
  по-прежнему выпускается (SEO #312, issue #313).
- 2026-11-16 — второй поддомен мониторинга: `logs.<SITE_DOMAIN>` за своим basic
  auth проксирует на `dozzle:8080` (живой просмотр логов), имя добавлено в
  матчер `@ourhost` блока `:80`; сертификатов стало пять, A-записей — тоже.
- 2026-11-05 — кабинет оператора выведен на `operator.<SITE_DOMAIN>` тем же
  caddy: третий сертификат, хост в матчере редиректа блока `:80`, отдельный
  site-блок на `operator-web:80`. Loopback-порты кабинета остаются резервом.
- 2026-10-29 — внедрён TLS-слой: caddy (профиль `tls`) терминирует HTTPS для
  `SITE_DOMAIN` и `www`, сертификат Let's Encrypt с автопродлением,
  `/healthz` по HTTP отвечает 200 без редиректа. Без профиля `tls` стенд
  работает как раньше, порты `FRONTEND_PORT`/`API_PORT` не менялись.
