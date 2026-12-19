import { Link } from 'react-router-dom';

import { PushNotifications } from './PushNotifications';
import { BrowserPushNotifications } from './BrowserPushNotifications';
import { NotificationRules } from './NotificationRules';
import { useSession } from '../auth/SessionProvider';
import { useSolutions } from './SolutionsProvider';
import { PUSH_NOTIFICATIONS_CODE } from './solutions';
import styles from './Workspace.module.css';

/**
 * Раздел «Push-уведомления»: настройки уведомлений на отдельной странице.
 *
 * Раньше карточка жила на «Личных данных» и была доступна всегда. Теперь это
 * платная функция: без действующего права организации на решение
 * `push_notifications` страница показывает состояние «решение не
 * подключено» со ссылкой в магазин, а не настройки.
 *
 * Доступ только у владельца организации: остальные сотрудники не видят ни
 * пункта меню, ни самой страницы. Право спрашивается у провайдера
 * (`useSolutions`), а не запросом отсюда: каталог уже загружен оболочкой, и
 * второй запрос к тому же адресу только шумел бы. Пока состояние неизвестно,
 * показывается загрузка — сервер всё равно закроет ручки 403, и гадать «есть
 * право или нет» не нужно.
 */
export function Notifications(): JSX.Element {
  const { user } = useSession();
  const { status, ownedCodes } = useSolutions();
  const hasAccess = user?.role === 'owner' && ownedCodes.has(PUSH_NOTIFICATIONS_CODE);

  return (
    <section aria-labelledby="notifications-title" data-testid="notifications-page">
      <div className={styles['page-heading']}>
        <div>
          <p className={styles.eyebrow}>Рабочее пространство</p>
          <h1 id="notifications-title" tabIndex={-1}>
            Push-уведомления
          </h1>
          <p className={styles.subtitle}>Сообщения о событиях, которые вас касаются</p>
        </div>
      </div>

      {status === 'loading' && (
        <p className={styles['view-note']} role="status" data-testid="notifications-loading">
          Загружаем настройки…
        </p>
      )}

      {status !== 'loading' && hasAccess && (
        <>
          <PushNotifications />
          <BrowserPushNotifications />
          <NotificationRules />
        </>
      )}

      {status !== 'loading' && !hasAccess && (
        <div className={styles['empty-state']} data-testid="notifications-no-solution">
          <h2>Решение не подключено</h2>
          <p>Push-уведомления — отдельное решение: подключите его в магазине улучшений.</p>
          <Link className="btn btn--primary btn--sm" to="/cabinet/shop">
            В магазин улучшений
          </Link>
        </div>
      )}
    </section>
  );
}
