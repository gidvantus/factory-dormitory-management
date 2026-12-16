// Сервис-воркер для браузерных пушей кабинета «Домовой».
//
// При push-событии показывает уведомление. При клике по уведомлению — открывает
// кабинет на странице уведомлений. Файл лежит в public/, поэтому отдаётся по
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
  const targetUrl = new URL(CABINET_NOTIFICATIONS_PATH, self.location.origin).href;

  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(async (clients) => {
      for (const client of clients) {
        if (new URL(client.url).origin !== self.location.origin) continue;
        if (client.url !== targetUrl && 'navigate' in client) {
          try {
            const navigated = await client.navigate(targetUrl);
            if (navigated && 'focus' in navigated) {
              await navigated.focus();
              return;
            }
          } catch {
            // Навигация недоступна — просто фокусируем открытое окно.
          }
        }
        if ('focus' in client) {
          await client.focus();
          return;
        }
      }
      if (self.clients.openWindow) {
        await self.clients.openWindow(CABINET_NOTIFICATIONS_PATH);
      }
    }),
  );
});
