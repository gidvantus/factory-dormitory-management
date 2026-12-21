import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockFetch, type MockResponse } from '../test/mockFetch';
import {
  PUSH_NOTIFICATIONS_CODE_EXPIRED_TEXT,
  PUSH_NOTIFICATIONS_ERROR_TEXT,
  PUSH_NOTIFICATIONS_TEST_SENT_TEXT,
  PushNotifications,
} from './PushNotifications';

/**
 * Ответ статуса в неподключённом состоянии.
 *
 * Ровно три ключа: подписок на события у карточки больше нет, единственный
 * механизм подписки — конструктор персональных правил.
 */
const DISCONNECTED = {
  connected: false,
  username: null,
  bot_username: 'DormitoryNotifyBot',
};

const CONNECTED = { ...DISCONNECTED, connected: true, username: 'ivan' };

/**
 * Срок действия в фикстурах считается от текущего момента, а не берётся датой из
 * литерала: иначе тест «код действует» через полгода молча превратился бы в тест
 * «код истёк».
 */
const TEN_MINUTES_MS = 10 * 60 * 1000;

/** Код выдан: срок ещё не вышел. */
const PENDING = {
  code: 'код-из-кабинета',
  deep_link: 'https://t.me/DormitoryNotifyBot?start=код-из-кабинета',
  expires_at: new Date(Date.now() + TEN_MINUTES_MS).toISOString(),
};

/** Код выдан, но срок уже вышел. */
const PENDING_EXPIRED = {
  ...PENDING,
  code: 'просроченный-код',
  expires_at: new Date(Date.now() - TEN_MINUTES_MS).toISOString(),
};

/** Сколько ждать тика, который должен переключить карточку в «код истёк». */
const EXPIRY_WAIT_MS = 5000;

/** Второй код: его выдаёт сервер после «Получить новый код». */
const PENDING_RENEWED = {
  ...PENDING,
  code: 'код-второй',
  deep_link: 'https://t.me/DormitoryNotifyBot?start=код-второй',
};

/**
 * Ответы `GET /api/telegram/status` по порядку вызовов.
 *
 * Последний элемент повторяется: карточка переспрашивает статус, пока чат не
 * подключён, и тест не должен от этого зависеть. Последовательность нужна там,
 * где состояние меняется по ходу сценария, — например, после отключения.
 */
type StatusAnswers = MockResponse[];
type ConnectAnswers = MockResponse[];

interface MountOptions {
  status?: StatusAnswers;
  /** Ответы `POST /api/telegram/connect` по порядку вызовов. */
  connect?: ConnectAnswers;
  /** Перехват остальных маршрутов; вызывается перед ответом по умолчанию. */
  extra?: (url: string, init?: RequestInit) => MockResponse | null;
}

/** Подсчёт вызовов маршрута: по нему видно, что кнопка действительно сходила на сервер. */
function countCalls(fetchMock: ReturnType<typeof mockFetch>, path: string): number {
  return fetchMock.mock.calls.filter((call) => String(call[0]).endsWith(path)).length;
}

function mountPushNotifications(options: MountOptions = {}): ReturnType<typeof mockFetch> {
  const answers = options.status ?? [{ status: 200, body: DISCONNECTED }];
  const connectAnswers = options.connect ?? [{ status: 200, body: PENDING }];
  let served = 0;
  let connected = 0;
  const fetchMock = mockFetch((url, init) => {
    const custom = options.extra?.(url, init);
    if (custom) return custom;
    if (url.endsWith('/api/telegram/status')) {
      const response = answers[Math.min(served, answers.length - 1)];
      served += 1;
      return response;
    }
    if (url.endsWith('/api/telegram/connect')) {
      const response = connectAnswers[Math.min(connected, connectAnswers.length - 1)];
      connected += 1;
      return response;
    }
    if (url.endsWith('/api/telegram/disconnect'))
      return { status: 200, body: { connected: false } };
    if (url.endsWith('/api/telegram/test-message')) return { status: 200, body: { queued: true } };
    return { status: 404, body: { detail: 'нет такого маршрута' } };
  });
  render(<PushNotifications />);
  return fetchMock;
}

/** Открыть карточку в состоянии «код выдан»: нажать «Подключить уведомления». */
async function issueCode(): Promise<void> {
  const user = userEvent.setup();
  await user.click(await screen.findByTestId('push-connect-button'));
  await screen.findByTestId('push-steps');
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('карточка Push-уведомлений', () => {
  it('в неподключённом состоянии показывает кнопку и ни одного чекбокса подписки', async () => {
    mountPushNotifications();

    expect(await screen.findByTestId('push-card')).toBeInTheDocument();
    expect(screen.getByTestId('push-notifications-name')).toHaveTextContent('Push-уведомления');
    expect(await screen.findByTestId('push-status')).toHaveTextContent('Не подключено');
    expect(screen.getByTestId('push-connect-button')).toBeInTheDocument();
    expect(screen.queryByTestId('push-code')).not.toBeInTheDocument();
    expect(screen.queryByTestId('push-steps')).not.toBeInTheDocument();
    // Блока подписок нет ни в одном состоянии: единственный способ подписаться —
    // конструктор персональных правил, и карточка его не дублирует.
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
    expect(screen.queryByTestId(/^push-subscription-/)).not.toBeInTheDocument();
    expect(screen.queryByTestId('push-disconnect-button')).not.toBeInTheDocument();
  });

  it('после нажатия «Подключить» показывает код и ссылку на бота', async () => {
    const fetchMock = mountPushNotifications();
    await issueCode();

    expect(screen.getByTestId('push-code')).toHaveTextContent('код-из-кабинета');
    const link = screen.getByTestId('push-deep-link');
    expect(link).toHaveAttribute('href', PENDING.deep_link);
    // Ссылка открывается в новой вкладке: текущая страница кабинета не теряется.
    expect(link).toHaveAttribute('target', '_blank');
    expect(countCalls(fetchMock, '/api/telegram/connect')).toBe(1);
  });

  it('в состоянии «код выдан» показывает четыре шага с именем бота', async () => {
    mountPushNotifications();
    await issueCode();

    const steps = screen.getByTestId('push-steps');
    // Настоящий `ol`: номера шагов — часть смысла инструкции.
    expect(steps.tagName).toBe('OL');
    const items = within(steps).getAllByRole('listitem');
    expect(items).toHaveLength(4);
    expect(items[0]).toHaveTextContent('Откройте приложение для уведомлений.');
    expect(items[1]).toHaveTextContent(/найдите\s+@DormitoryNotifyBot\s+и откройте этого бота/);
    expect(items[2]).toHaveTextContent('Нажмите «Start» (в русском интерфейсе — «Запустить»).');
    expect(items[3]).toHaveTextContent('/start');
    expect(items[3]).toHaveTextContent('код из полосы ниже');

    // Имя бота пришло из ответа сервера, а не зашито в компонент.
    expect(screen.getByTestId('push-bot-username')).toHaveTextContent('@DormitoryNotifyBot');
    // Шаги — основной путь: фразы «отправьте боту» без имени бота на экране нет.
    expect(screen.getByTestId('push-card')).not.toHaveTextContent(/отправьте боту/i);
  });

  it('показывает срок действия кода в локальном времени', async () => {
    mountPushNotifications();
    await issueCode();

    const localTime = new Intl.DateTimeFormat('ru-RU', {
      hour: '2-digit',
      minute: '2-digit',
    }).format(new Date(PENDING.expires_at));
    expect(screen.getByTestId('push-code-expiry')).toHaveTextContent(
      `Код действует до ${localTime}`,
    );
    expect(screen.getByTestId('push-copy-button')).toBeEnabled();
  });

  it('истёкший код: строка «Код истёк» и «Получить новый код» остаётся доступной', async () => {
    mountPushNotifications({ connect: [{ status: 200, body: PENDING_EXPIRED }] });
    await issueCode();

    expect(screen.getByTestId('push-code-expiry')).toHaveTextContent(
      PUSH_NOTIFICATIONS_CODE_EXPIRED_TEXT,
    );
    expect(screen.getByTestId('push-code')).toHaveTextContent('просроченный-код');
    const renew = screen.getByTestId('push-renew-button');
    expect(renew).toBeEnabled();
    // Мёртвый код не предлагаем отправить.
    expect(screen.getByTestId('push-copy-button')).toBeDisabled();
    expect(screen.getByTestId('push-deep-link')).toHaveAttribute('aria-disabled', 'true');
    // Порядок как в макете, кадр «Код истёк»: главное действие первым — на узком
    // экране действия встают в столбик, и порядок в разметке виден на экране.
    expect(renew.parentElement?.firstElementChild).toBe(renew);
  });

  it(
    'карточка сама переключается в «Код истёк», когда срок вышел на экране',
    async () => {
      // Срок выходит через две с половиной секунды после выдачи кода: карточка уже
      // открыта и показывает действующий код, а «Код истёк» появляется по тику
      // интервала. Без `setInterval`/`setNow` в эффекте срока этот тест падает:
      // снимок `now`, снятый при монтировании, так и остался бы меньше `expires_at`.
      const expiresSoon = {
        ...PENDING,
        code: 'истекающий-код',
        expires_at: new Date(Date.now() + 2500).toISOString(),
      };
      mountPushNotifications({ connect: [{ status: 200, body: expiresSoon }] });
      await issueCode();

      expect(screen.getByTestId('push-code-expiry')).toHaveTextContent('Код действует до');
      expect(screen.getByTestId('push-copy-button')).toBeEnabled();

      // Ни нажатия, ни перезагрузки: строка меняется сама, по времени сервера.
      expect(
        await screen.findByText(PUSH_NOTIFICATIONS_CODE_EXPIRED_TEXT, undefined, {
          timeout: EXPIRY_WAIT_MS,
        }),
      ).toBeInTheDocument();
      expect(screen.getByTestId('push-copy-button')).toBeDisabled();
      expect(screen.getByTestId('push-code')).toHaveTextContent('истекающий-код');
      // Таймаут с запасом над ожиданием: без тика тест падает на тексте, а не на
      // общем лимите вит-раннера.
    },
    EXPIRY_WAIT_MS * 2,
  );

  it('в действующем состоянии первым идёт «Открыть в приложении»', async () => {
    mountPushNotifications();
    await issueCode();

    const link = screen.getByTestId('push-deep-link');
    expect(link.parentElement?.firstElementChild).toBe(link);
  });

  it('«Получить новый код» просит у сервера второй код и заменяет карточку', async () => {
    const user = userEvent.setup();
    const fetchMock = mountPushNotifications({
      connect: [
        { status: 200, body: PENDING_EXPIRED },
        { status: 200, body: PENDING_RENEWED },
      ],
    });
    await issueCode();

    await user.click(screen.getByTestId('push-renew-button'));

    await screen.findByText('код-второй');
    expect(screen.getByTestId('push-code')).toHaveTextContent('код-второй');
    // Новый код вместо истёкшего: срок снова действует, подсказка об истечении ушла.
    expect(screen.getByTestId('push-code-expiry')).toHaveTextContent('Код действует до');
    expect(screen.getByTestId('push-code-expiry')).not.toHaveTextContent(
      PUSH_NOTIFICATIONS_CODE_EXPIRED_TEXT,
    );
    expect(countCalls(fetchMock, '/api/telegram/connect')).toBe(2);
    // Старый код сервер не аннулирует — карточка об этом и не обещает.
    expect(screen.getByTestId('push-card')).not.toHaveTextContent(/аннулир|недействит/i);
  });

  it('в подключённом состоянии показывает имя, отключение и тестовое сообщение', async () => {
    const user = userEvent.setup();
    mountPushNotifications({ status: [{ status: 200, body: CONNECTED }] });

    expect(await screen.findByTestId('push-status')).toHaveTextContent('Подключено: @ivan');
    expect(screen.getByTestId('push-disconnect-button')).toBeInTheDocument();
    await user.click(screen.getByTestId('push-test-button'));
    expect(await screen.findByTestId('push-test-sent')).toHaveTextContent(
      PUSH_NOTIFICATIONS_TEST_SENT_TEXT,
    );
  });

  it('отключение возвращает карточку в неподключённое состояние', async () => {
    const user = userEvent.setup();
    mountPushNotifications({
      status: [
        { status: 200, body: CONNECTED },
        { status: 200, body: DISCONNECTED },
      ],
    });

    await user.click(await screen.findByTestId('push-disconnect-button'));

    expect(await screen.findByTestId('push-status')).toHaveTextContent('Не подключено');
    expect(await screen.findByTestId('push-connect-button')).toBeInTheDocument();
  });

  it('ошибка подключения показывается общим текстом без технических деталей', async () => {
    const user = userEvent.setup();
    mountPushNotifications({
      extra: (url) =>
        url.endsWith('/api/telegram/connect')
          ? { status: 503, body: { detail: 'Telegram не настроен' } }
          : null,
    });

    await user.click(await screen.findByTestId('push-connect-button'));

    expect(await screen.findByTestId('push-error')).toHaveTextContent(
      PUSH_NOTIFICATIONS_ERROR_TEXT,
    );
    expect(screen.queryByText('Telegram не настроен')).not.toBeInTheDocument();
  });
});
