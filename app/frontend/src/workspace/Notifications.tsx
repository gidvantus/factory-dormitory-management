import { Link } from 'react-router-dom';

import { PushEventSettings } from './PushEventSettings';
import { useSession } from '../auth/SessionProvider';
import { useSolutions } from './SolutionsProvider';
import { PUSH_NOTIFICATIONS_CODE } from './solutions';
import styles from './Workspace.module.css';

/**
 * Раздел «Push-уведомления»: настройка событий сотрудников владельцем.
 *
 * Доступ только у владельца организации с действующим правом на решение
 * `push_notifications`: без права страница показывает состояние «решение не
 * подключено» со ссылкой в магазин, а не настройки. Право спрашивается у
 * провайдера (`useSolutions`), а не запросом отсюда: каталог уже загружен
 * оболочкой, и второй запрос к тому же адресу только шумел бы. Пока состояние
 * неизвестно, показывается загрузка — сервер всё равно закроет ручки 403, и
 * гадать «есть право или нет» не нужно.
 *
 * Карточка подписки браузера сотрудника живёт в «Личных данных»
 * (`PersonalData`), а не на этой странице.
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
          <p className={styles.subtitle}>Какие события и в какое время получает каждый сотрудник</p>
        </div>
      </div>

      {status === 'loading' && (
        <p className={styles['view-note']} role="status" data-testid="notifications-loading">
          Загружаем настройки…
        </p>
      )}

      {status !== 'loading' && hasAccess && <PushEventSettings />}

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
