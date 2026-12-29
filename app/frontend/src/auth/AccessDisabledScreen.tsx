import { useState } from 'react';

import { useSession } from './SessionProvider';

/**
 * Экран закрытого доступа: сотрудник деактивирован владельцем или
 * администратором организации. Кабинет и его запросы здесь не монтируются.
 */
export function AccessDisabledScreen(): JSX.Element {
  const { logout } = useSession();
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState('');

  async function handleLogout(): Promise<void> {
    if (loggingOut) return;
    setLoggingOut(true);
    setLogoutError('');
    try {
      await logout();
    } catch {
      setLogoutError('Не удалось выйти из аккаунта. Попробуйте ещё раз.');
      setLoggingOut(false);
    }
  }

  return (
    <div className="activate">
      <div className="activate__card">
        <section className="activate__panel" data-testid="access-disabled">
          <h1 className="activate__title" tabIndex={-1}>
            Доступ отключён
          </h1>
          <p className="form__lead">
            Администратор организации отключил ваш доступ к кабинету. Обратитесь к владельцу или
            администратору организации.
          </p>
          {logoutError ? (
            <p className="alert alert--error" role="alert">
              {logoutError}
            </p>
          ) : null}
          <button
            className="btn btn--primary btn--block"
            type="button"
            data-testid="access-disabled-logout"
            disabled={loggingOut}
            aria-busy={loggingOut}
            onClick={() => void handleLogout()}
          >
            Выйти
          </button>
        </section>
      </div>
    </div>
  );
}
