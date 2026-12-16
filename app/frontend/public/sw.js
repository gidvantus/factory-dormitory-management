// Сервис-воркер для браузерных пушей кабинета «Домовой».
//
// При push-событии показывает уведомление. При клике по уведомлению — открывает
// кабинет на странице уведомлений: фокусирует уже открытую вкладку этой страницы
// или открывает новое окно. Чужие вкладки не навигируются, чтобы клик не сбросил
// несохранённые правки в форме. Файл лежит в public/, поэтому отдаётся по
// адресу /sw.js, а область действия сервис-воркера — весь origin.

const CABINET_NOTIFICATIONS_PATH = '/cabinet/notifications';

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const title = typeof data.title === 'string' ? data.title : 'Домовой';
  const body = typeof data.body === 'string' ? data.body : '';

  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      icon: '/favicon.svg',
      badge: '/favicon.svg',
      tag: 'crm-dormitory-push',
      renotify: false,
    }),
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();

  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(async (clients) => {
      for (const client of clients) {
        const url = new URL(client.url);
        if (url.origin !== self.location.origin) continue;
        if (url.pathname === CABINET_NOTIFICATIONS_PATH) {
          if ('focus' in client) {
            await client.focus();
          }
          return;
        }
      }
      // Вкладку с кабинетом не навигируем: в ней могут быть несохранённые правки.
      if (self.clients.openWindow) {
        await self.clients.openWindow(CABINET_NOTIFICATIONS_PATH);
      }
    }),
  );
});
