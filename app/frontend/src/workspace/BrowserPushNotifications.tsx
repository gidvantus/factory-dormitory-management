import { useEffect, useState } from 'react';

import { api } from '../api/client';
import type { PushStatus, PushSubscriptionRequest, PushTestResponse } from '../api/client';
import styles from './Workspace.module.css';

/** Общий текст ошибки: технических подробностей пользователю не показываем. */
export const PUSH_ERROR_TEXT = 'Не удалось подписаться на браузерные пуши.';
export const PUSH_UNSUBSCRIBE_ERROR_TEXT = 'Не удалось отписаться от браузерных пушей.';
export const PUSH_TEST_ERROR_TEXT = 'Не удалось отправить тестовое пуш-уведомление.';
export const PUSH_TEST_SENT_TEXT = 'Тестовое пуш-уведомление отправлено.';
export const PUSH_NOT_SUPPORTED_TEXT = 'Ваш браузер не поддерживает браузерные пуши.';

/** Сворачиваемая справка «как настроить пуши» (#436): на iPhone пуши работают
 *  только у веб-приложения с экрана «Домой», поэтому блок виден в любом
 *  состоянии карточки, а не только при ошибке. */
export const PUSH_HELP_SUMMARY = 'Как настроить уведомления на iPhone?';
export const PUSH_IPHONE_HELP_STEPS = [
  'Откройте сайт в Safari на iPhone.',
  'Нажмите «Поделиться» → «На экран “Домой”» → «Добавить».',
  'Откройте приложение с иконки на домашнем экране (не из вкладки Safari).',
  'Перейдите в «Личные данные» и нажмите «Разрешить уведомления» или «Подписаться на пуши».',
  'В запросе iOS выберите «Разрешить». Если уведомления уже запрещены: «Настройки» → «Домовой» → «Уведомления» → «Разрешить уведомления».',
] as const;
export const PUSH_OTHER_HELP_TEXT =
  'На Android и компьютере: нажмите кнопку в карточке и разрешите уведомления в браузере. Если запрет был раньше — включите уведомления для сайта в настройках браузера.';

/**
 * Карточка «Браузерные пуши» в «Личных данных» сотрудника.
 *
 * Состояния: подписан, не подписан, ошибка. При подписке фронт запрашивает
 * разрешение у браузера, получает подписку (endpoint + ключи) и отправляет её
 * на сервер. Тестовый пуш проверяет цепочку «кабинет → сервер → пуш-сервис
 * браузера → экран пользователя».
 *
 * Отдельный компонент, а не часть `PersonalData`: у него своя загрузка, свои
 * ошибки и всё это не должно влиять на остальную страницу.
 */
export function BrowserPushNotifications(): JSX.Element {
  const [status, setStatus] = useState<PushStatus | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [permission, setPermission] = useState<NotificationPermission | null>(null);

  const subscribed = status?.subscribed === true;
  const supported =
    'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

  useEffect(() => {
    const controller = new AbortController();
    void api
      .pushStatus(controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setStatus(value);
        setLoaded(true);
        setError('');
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setLoaded(true);
        setError(PUSH_ERROR_TEXT);
      });
    return () => controller.abort();
  }, []);

  // Разрешение браузера на показывать уведомления.
  useEffect(() => {
    if ('Notification' in window) {
      setPermission(Notification.permission);
    }
  }, []);

  async function subscribe(): Promise<void> {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');

    if (!supported) {
      setError(PUSH_NOT_SUPPORTED_TEXT);
      setBusy(false);
      return;
    }

    // Просим разрешение у браузера.
    let result: NotificationPermission;
    try {
      result = await Notification.requestPermission();
    } catch {
      setError(PUSH_ERROR_TEXT);
      setBusy(false);
      return;
    }
    setPermission(result);

    if (result !== 'granted') {
      setError('Разрешение на уведомления не получено.');
      setBusy(false);
      return;
    }

    // Получаем подписку из сервис-воркера.
    let subscription: PushSubscription;
    try {
      const registration = await navigator.serviceWorker.ready;
      const serverKey = urlBase64ToUint8Array(import.meta.env.VITE_VAPID_PUBLIC_KEY ?? '');
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: serverKey as unknown as BufferSource,
      });
    } catch {
      setError(PUSH_ERROR_TEXT);
      setBusy(false);
      return;
    }

    const p256dhKey = subscription.getKey('p256dh');
    const authKey = subscription.getKey('auth');
    if (p256dhKey === null || authKey === null) {
      setError(PUSH_ERROR_TEXT);
      setBusy(false);
      return;
    }

    const input: PushSubscriptionRequest = {
      endpoint: subscription.endpoint,
      p256dh: arrayBufferToBase64(p256dhKey),
      auth: arrayBufferToBase64(authKey),
    };

    try {
      await api.subscribePush(input);
      setStatus({ subscribed: true });
    } catch {
      setError(PUSH_ERROR_TEXT);
    } finally {
      setBusy(false);
    }
  }

  async function unsubscribe(): Promise<void> {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');

    let unsubscribedOnServer = false;
    try {
      await api.unsubscribePush();
      unsubscribedOnServer = true;
    } catch {
      setError(PUSH_UNSUBSCRIBE_ERROR_TEXT);
    }
    if (unsubscribedOnServer) {
      // Сервер уже отписал; подписку в браузере снимаем best-effort, чтобы
      // после перезагрузки PushManager не показывал её активной.
      try {
        if ('serviceWorker' in navigator) {
          const registration = await navigator.serviceWorker.ready;
          const subscription = await registration.pushManager.getSubscription();
          await subscription?.unsubscribe();
        }
      } catch {
        // Ошибка снятия подписки в браузере не отменяет серверную отписку.
      }
      setStatus({ subscribed: false });
    }
    setBusy(false);
  }

  async function sendTestPush(): Promise<void> {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result: PushTestResponse = await api.sendPushTestMessage();
      if (result.queued) {
        setNotice(PUSH_TEST_SENT_TEXT);
      } else {
        setError(PUSH_TEST_ERROR_TEXT);
      }
    } catch {
      setError(PUSH_TEST_ERROR_TEXT);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className={`${styles['profile-card']} ${styles['telegram-card']}`}
      aria-labelledby="browser-push-card-title"
      data-testid="browser-push-card"
    >
      <div className={styles['profile-intro']}>
        <div>
          <h2 id="browser-push-card-title">Браузерные пуши</h2>
          <p>Сообщения о событиях, которые вас касаются, прямо в браузере.</p>
        </div>
      </div>

      <div className={styles['telegram-body']}>
        {!loaded && (
          <p className={styles['view-note']} role="status" data-testid="browser-push-loading">
            Загружаем настройки пушей…
          </p>
        )}

        <details className={styles['push-help']} data-testid="browser-push-help">
          <summary className={styles['push-help-summary']} data-testid="browser-push-help-summary">
            {PUSH_HELP_SUMMARY}
          </summary>
          <div className={styles['push-help-body']}>
            <ol className={styles['telegram-steps']}>
              {PUSH_IPHONE_HELP_STEPS.map((step) => (
                <li key={step}>{step}</li>
              ))}
            </ol>
            <p className={styles['telegram-hint']}>{PUSH_OTHER_HELP_TEXT}</p>
          </div>
        </details>

        {loaded && (
          <>
            <p className={styles['telegram-status']} data-testid="browser-push-status">
              {subscribed ? 'Подписано' : 'Не подписано'}
            </p>

            {!supported && (
              <p
                className="alert alert--error"
                role="alert"
                data-testid="browser-push-not-supported"
              >
                {PUSH_NOT_SUPPORTED_TEXT}
              </p>
            )}

            {!subscribed && supported && !busy && (
              <div className={styles['telegram-actions']}>
                <button
                  className="btn btn--primary"
                  type="button"
                  data-testid="browser-push-subscribe-button"
                  onClick={() => void subscribe()}
                  disabled={busy || permission === 'denied'}
                >
                  {permission === 'denied'
                    ? 'Разрешение отозвано'
                    : permission === 'default'
                      ? 'Разрешить уведомления'
                      : 'Подписаться на пуши'}
                </button>
              </div>
            )}

            {subscribed && (
              <div className={styles['telegram-actions']}>
                <button
                  className="btn btn--ghost"
                  type="button"
                  data-testid="browser-push-unsubscribe-button"
                  onClick={() => void unsubscribe()}
                  disabled={busy}
                >
                  Отписаться
                </button>
                <button
                  className="btn btn--primary"
                  type="button"
                  data-testid="browser-push-test-button"
                  onClick={() => void sendTestPush()}
                  disabled={busy}
                >
                  Прислать тестовое уведомление
                </button>
              </div>
            )}

            {error && (
              <p className="alert alert--error" role="alert" data-testid="browser-push-error">
                {error}
              </p>
            )}
            {notice && (
              <p className="alert alert--ok" role="status" data-testid="browser-push-test-sent">
                {notice}
              </p>
            )}
          </>
        )}
      </div>
    </section>
  );
}

/**
 * Открытый ключ VAPID приходит в base64url, а `PushManager.subscribe`
 * хочет `Uint8Array`. Превращаем один в другой.
 */
function urlBase64ToUint8Array(base64String: string): Uint8Array {
  if (!base64String) return new Uint8Array(0);
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const rawData = window.atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; ++i) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}

/** ArrayBuffer → base64 (без padding), как ждёт сервер. */
function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  for (let i = 0; i < bytes.byteLength; ++i) {
    binary += String.fromCharCode(bytes[i]);
  }
  return window.btoa(binary).replace(/=/g, '').replace(/\+/g, '-').replace(/\//g, '_');
}
