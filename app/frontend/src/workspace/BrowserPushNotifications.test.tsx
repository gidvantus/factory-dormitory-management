import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mockFetch } from '../test/mockFetch';
import {
  BrowserPushNotifications,
  PUSH_ERROR_TEXT,
  PUSH_HELP_SUMMARY,
  PUSH_IPHONE_HELP_STEPS,
  PUSH_NOT_SUPPORTED_TEXT,
  PUSH_OTHER_HELP_TEXT,
  PUSH_TEST_ERROR_TEXT,
  PUSH_TEST_SENT_TEXT,
  PUSH_UNSUBSCRIBE_ERROR_TEXT,
} from './BrowserPushNotifications';

const VAPID_PUBLIC_KEY =
  'BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U';

function bytesToBase64(bytes: Uint8Array): string {
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return window.btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function makeSubscription(): PushSubscription {
  const p256dh = new Uint8Array([1, 2, 3]).buffer;
  const auth = new Uint8Array([4, 5]).buffer;
  return {
    endpoint: 'https://push.example.test/send/abc',
    getKey: (name: PushEncryptionKeyName) =>
      name === 'p256dh' ? p256dh : name === 'auth' ? auth : null,
    unsubscribe: vi.fn(async () => true),
  } as unknown as PushSubscription;
}

interface BrowserMock {
  permission: NotificationPermission;
  requestPermission?: ReturnType<typeof vi.fn>;
  subscribe?: ReturnType<typeof vi.fn>;
  existingSubscription?: boolean;
}

function installBrowser(browser: BrowserMock = { permission: 'default' }): {
  requestPermission: ReturnType<typeof vi.fn>;
  subscribe: ReturnType<typeof vi.fn>;
  getSubscription: ReturnType<typeof vi.fn>;
  existingSubscription: ReturnType<typeof makeSubscription> | null;
} {
  const requestPermission =
    browser.requestPermission ?? vi.fn(async () => browser.permission as NotificationPermission);
  const subscription = makeSubscription();
  const subscribe = browser.subscribe ?? vi.fn(async () => subscription);
  const existingSubscription = browser.existingSubscription ? makeSubscription() : null;
  const getSubscription = vi.fn(async () => existingSubscription);

  vi.stubGlobal('Notification', {
    permission: browser.permission,
    requestPermission,
  });
  vi.stubGlobal('PushManager', function PushManager() {
    return undefined;
  });
  vi.stubGlobal('navigator', {
    serviceWorker: {
      ready: Promise.resolve({
        pushManager: { subscribe, getSubscription },
      }),
    },
  });
  return { requestPermission, subscribe, getSubscription, existingSubscription };
}

function mount(handler: (url: string) => { status: number; body?: unknown }) {
  const fetchMock = mockFetch(handler);
  render(<BrowserPushNotifications />);
  return fetchMock;
}

beforeEach(() => {
  vi.stubEnv('VITE_VAPID_PUBLIC_KEY', VAPID_PUBLIC_KEY);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe('Карточка браузерных пушей', () => {
  it('показывает загрузку, затем статус «Не подписано» и активную кнопку подписки', async () => {
    installBrowser({ permission: 'default' });
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      return { status: 404, body: { detail: 'не найдено' } };
    });

    expect(await screen.findByTestId('browser-push-card')).toBeInTheDocument();
    expect(await screen.findByTestId('browser-push-status')).toHaveTextContent('Не подписано');
    // До первого запроса разрешение «default»: кнопка обязана быть активной,
    // иначе пользователь никогда не сможет запросить разрешение браузера.
    expect(screen.getByTestId('browser-push-subscribe-button')).toBeEnabled();
    expect(screen.getByTestId('browser-push-subscribe-button')).toHaveTextContent(
      'Разрешить уведомления',
    );
    expect(screen.queryByTestId('browser-push-test-button')).not.toBeInTheDocument();
  });

  it('подписывает: спрашивает разрешение, вызывает PushManager и отправляет ключи на сервер', async () => {
    const browser = installBrowser({ permission: 'default' });
    browser.requestPermission.mockResolvedValue('granted');
    const fetchMock = mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      if (url.endsWith('/api/push/subscribe')) return { status: 200, body: { subscribed: true } };
      return { status: 404, body: { detail: 'не найдено' } };
    });
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('browser-push-subscribe-button'));

    expect(browser.requestPermission).toHaveBeenCalledTimes(1);
    expect(browser.subscribe).toHaveBeenCalledTimes(1);
    const subscribeOptions = browser.subscribe.mock.calls[0][0];
    expect(subscribeOptions.userVisibleOnly).toBe(true);
    expect(subscribeOptions.applicationServerKey).toBeInstanceOf(Uint8Array);
    expect(Array.from(subscribeOptions.applicationServerKey as Uint8Array).length).toBeGreaterThan(
      0,
    );

    const post = fetchMock.mock.calls.find((call) =>
      String(call[0]).endsWith('/api/push/subscribe'),
    );
    expect(post).toBeDefined();
    expect(JSON.parse(String((post?.[1] as RequestInit | undefined)?.body))).toEqual({
      endpoint: 'https://push.example.test/send/abc',
      p256dh: bytesToBase64(new Uint8Array([1, 2, 3])),
      auth: bytesToBase64(new Uint8Array([4, 5])),
    });
    expect(await screen.findByTestId('browser-push-status')).toHaveTextContent('Подписано');
    expect(screen.getByTestId('browser-push-unsubscribe-button')).toBeInTheDocument();
    expect(screen.getByTestId('browser-push-test-button')).toBeInTheDocument();
  });

  it('показывает отказ браузера в разрешении и не подписывает', async () => {
    const browser = installBrowser({ permission: 'default' });
    browser.requestPermission.mockResolvedValue('denied');
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      return { status: 404, body: { detail: 'не найдено' } };
    });
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('browser-push-subscribe-button'));

    expect(await screen.findByTestId('browser-push-error')).toHaveTextContent(
      'Разрешение на уведомления не получено.',
    );
    expect(browser.subscribe).not.toHaveBeenCalled();
    expect(await screen.findByTestId('browser-push-status')).toHaveTextContent('Не подписано');
  });

  it('отписывает и возвращает кнопку подписки', async () => {
    const browser = installBrowser({ permission: 'granted', existingSubscription: true });
    const fetchMock = mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: true } };
      if (url.endsWith('/api/push/unsubscribe')) {
        return { status: 200, body: { subscribed: false } };
      }
      return { status: 404, body: { detail: 'не найдено' } };
    });
    const user = userEvent.setup();

    await screen.findByTestId('browser-push-unsubscribe-button');
    await user.click(screen.getByTestId('browser-push-unsubscribe-button'));

    expect(
      fetchMock.mock.calls.some((call) => String(call[0]).endsWith('/api/push/unsubscribe')),
    ).toBe(true);
    // Подписка в браузере тоже снимается, иначе после перезагрузки она остаётся живой.
    expect(browser.existingSubscription?.unsubscribe).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId('browser-push-status')).toHaveTextContent('Не подписано');
    expect(screen.getByTestId('browser-push-subscribe-button')).toBeInTheDocument();
    expect(screen.queryByTestId('browser-push-test-button')).not.toBeInTheDocument();
  });

  it('ошибка отписки показывает сообщение и оставляет статус подписанным', async () => {
    installBrowser({ permission: 'granted' });
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: true } };
      if (url.endsWith('/api/push/unsubscribe')) {
        return { status: 500, body: { detail: 'ошибка' } };
      }
      return { status: 404, body: { detail: 'не найдено' } };
    });
    const user = userEvent.setup();

    await screen.findByTestId('browser-push-unsubscribe-button');
    await user.click(screen.getByTestId('browser-push-unsubscribe-button'));

    expect(await screen.findByTestId('browser-push-error')).toHaveTextContent(
      PUSH_UNSUBSCRIBE_ERROR_TEXT,
    );
    expect(screen.getByTestId('browser-push-status')).toHaveTextContent('Подписано');
  });

  it('отправляет тестовый пуш и показывает подтверждение', async () => {
    installBrowser({ permission: 'granted' });
    const fetchMock = mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: true } };
      if (url.endsWith('/api/push/test-message')) {
        return { status: 200, body: { queued: true } };
      }
      return { status: 404, body: { detail: 'не найдено' } };
    });
    const user = userEvent.setup();

    await screen.findByTestId('browser-push-test-button');
    await user.click(screen.getByTestId('browser-push-test-button'));

    expect(await screen.findByTestId('browser-push-test-sent')).toHaveTextContent(
      PUSH_TEST_SENT_TEXT,
    );
    expect(
      fetchMock.mock.calls.some((call) => String(call[0]).endsWith('/api/push/test-message')),
    ).toBe(true);
  });

  it('сообщает, если пуш-сервис не принял тестовое уведомление', async () => {
    installBrowser({ permission: 'granted' });
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: true } };
      if (url.endsWith('/api/push/test-message')) {
        return { status: 200, body: { queued: false } };
      }
      return { status: 404, body: { detail: 'не найдено' } };
    });
    const user = userEvent.setup();

    await screen.findByTestId('browser-push-test-button');
    await user.click(screen.getByTestId('browser-push-test-button'));

    expect(await screen.findByTestId('browser-push-error')).toHaveTextContent(PUSH_TEST_ERROR_TEXT);
  });

  it('показывает ошибку загрузки статуса', async () => {
    installBrowser({ permission: 'granted' });
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 500, body: { detail: 'ошибка' } };
      return { status: 404, body: { detail: 'не найдено' } };
    });

    expect(await screen.findByTestId('browser-push-error')).toHaveTextContent(PUSH_ERROR_TEXT);
    expect(screen.getByTestId('browser-push-status')).toHaveTextContent('Не подписано');
  });

  it('предупреждает, если браузер не поддерживает пуши', async () => {
    installBrowser({ permission: 'granted' });
    vi.stubGlobal('navigator', {});
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      return { status: 404, body: { detail: 'не найдено' } };
    });

    expect(await screen.findByTestId('browser-push-not-supported')).toHaveTextContent(
      PUSH_NOT_SUPPORTED_TEXT,
    );
    expect(screen.queryByTestId('browser-push-subscribe-button')).not.toBeInTheDocument();
  });

  it('не рендерит лишние действия, пока статус загружается', () => {
    installBrowser({ permission: 'granted' });
    mockFetch(() => ({ status: 200, body: { subscribed: false } }));
    render(<BrowserPushNotifications />);

    expect(screen.getByTestId('browser-push-loading')).toBeInTheDocument();
    expect(screen.queryByTestId('browser-push-status')).not.toBeInTheDocument();
    expect(screen.getByTestId('browser-push-help')).toBeInTheDocument();
  });

  it('держит справку свёрнутой по умолчанию и раскрывает её по клику', async () => {
    installBrowser({ permission: 'default' });
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      return { status: 404, body: { detail: 'не найдено' } };
    });
    const user = userEvent.setup();

    const help = await screen.findByTestId('browser-push-help');
    const summary = screen.getByTestId('browser-push-help-summary');
    expect(help.tagName).toBe('DETAILS');
    expect(summary.tagName).toBe('SUMMARY');
    expect(summary).toHaveTextContent(PUSH_HELP_SUMMARY);
    expect(help).not.toHaveAttribute('open');
    expect(screen.getAllByTestId('browser-push-help')).toHaveLength(1);

    await user.click(summary);
    expect(help).toHaveAttribute('open');

    await user.click(summary);
    expect(help).not.toHaveAttribute('open');
  });

  it('показывает шаги для iPhone и строку для Android и компьютера', async () => {
    installBrowser({ permission: 'default' });
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      return { status: 404, body: { detail: 'не найдено' } };
    });
    const user = userEvent.setup();

    const help = await screen.findByTestId('browser-push-help');
    await user.click(screen.getByTestId('browser-push-help-summary'));

    const items = within(help).getAllByRole('listitem');
    expect(items).toHaveLength(PUSH_IPHONE_HELP_STEPS.length);
    PUSH_IPHONE_HELP_STEPS.forEach((step, index) => {
      expect(items[index]).toHaveTextContent(step);
    });
    expect(within(help).getByText(PUSH_OTHER_HELP_TEXT)).toBeInTheDocument();
    expect(help).toHaveTextContent(
      '«Настройки» → «Домовой» → «Уведомления» → «Разрешить уведомления»',
    );
    // Для iPhone ссылку не копируют: путь один — значок с экрана «Домой».
    expect(help).not.toHaveTextContent(/QR|скопир/i);
  });

  it('оставляет справку видимой, когда браузер не поддерживает пуши', async () => {
    installBrowser({ permission: 'granted' });
    vi.stubGlobal('navigator', {});
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      return { status: 404, body: { detail: 'не найдено' } };
    });

    expect(await screen.findByTestId('browser-push-not-supported')).toBeInTheDocument();
    const help = screen.getByTestId('browser-push-help');
    expect(help).toBeInTheDocument();
    expect(help).not.toHaveAttribute('open');
    expect(screen.queryByTestId('browser-push-subscribe-button')).not.toBeInTheDocument();
  });

  it('оставляет справку видимой при отозванном разрешении', async () => {
    installBrowser({ permission: 'denied' });
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: false } };
      return { status: 404, body: { detail: 'не найдено' } };
    });

    const help = await screen.findByTestId('browser-push-help');
    expect(help).toBeInTheDocument();
    expect(help).not.toHaveAttribute('open');
    const button = await screen.findByTestId('browser-push-subscribe-button');
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent('Разрешение отозвано');
  });

  it('оставляет справку видимой при активной подписке', async () => {
    installBrowser({ permission: 'granted' });
    mount((url) => {
      if (url.endsWith('/api/push/status')) return { status: 200, body: { subscribed: true } };
      return { status: 404, body: { detail: 'не найдено' } };
    });

    expect(await screen.findByTestId('browser-push-test-button')).toBeInTheDocument();
    const help = screen.getByTestId('browser-push-help');
    expect(help).toBeInTheDocument();
    expect(help).not.toHaveAttribute('open');
  });
});
