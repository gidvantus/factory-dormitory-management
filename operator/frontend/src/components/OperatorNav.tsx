import { Link, useLocation } from 'react-router-dom';

/**
 * Навигация кабинета: организации, счета, тарифы, решения, пользователи,
 * права доступа и реквизиты поставщика.
 *
 * Активный раздел помечен `aria-current="page"` и подчёркиванием на линии шапки:
 * цвет в метке не участвует, а скринридер читает «текущая страница». Раздел
 * «Организации» — корень кабинета (`/`), его карточки (`/organizations/:id`) тоже
 * относятся к нему, поэтому активность считается по префиксу пути, а не
 * сравнением с `/`. У счетов, тарифов, решений и реквизитов своих карточек нет:
 * экран — единственное место действий, но префикс считается так же, как у
 * остальных разделов. Порядок вкладок — порядок макета постановки
 * (`mockups/178/`, `mockups/188/`): тарифы стоят между счетами и пользователями,
 * «Решения» — сразу после «Тарифов», «Реквизиты» — последние, после
 * «Пользователей» (`Контракт половин` #179, #188).
 */
export function OperatorNav(): JSX.Element {
  const { pathname } = useLocation();
  const onUsers = pathname === '/users' || pathname.startsWith('/users/');
  const onAnnouncements = pathname === '/announcements' || pathname.startsWith('/announcements/');
  const onTariffs = pathname === '/tariffs' || pathname.startsWith('/tariffs/');
  const onSolutions = pathname === '/solutions' || pathname.startsWith('/solutions/');
  const onInvoices = pathname === '/invoices' || pathname.startsWith('/invoices/');
  const onJournal = pathname === '/journal' || pathname.startsWith('/journal/');
  const onCompany = pathname === '/company' || pathname.startsWith('/company/');
  const onAccessRights = pathname === '/access-rights' || pathname.startsWith('/access-rights/');
  const onDuplicates =
    pathname === '/personnel-duplicates' || pathname.startsWith('/personnel-duplicates/');
  const onOrganizations = pathname === '/' || pathname.startsWith('/organizations/');

  return (
    <nav className="nav" aria-label="Разделы кабинета">
      <Link
        className="nav__link"
        to="/"
        aria-current={onOrganizations ? 'page' : undefined}
        data-testid="operator-nav-organizations"
      >
        Организации
      </Link>
      <Link
        className="nav__link"
        to="/invoices"
        aria-current={onInvoices ? 'page' : undefined}
        data-testid="operator-nav-invoices"
      >
        Счета
      </Link>
      <Link
        className="nav__link"
        to="/tariffs"
        aria-current={onTariffs ? 'page' : undefined}
        data-testid="operator-nav-tariffs"
      >
        Тарифы
      </Link>
      <Link
        className="nav__link"
        to="/solutions"
        aria-current={onSolutions ? 'page' : undefined}
        data-testid="operator-nav-solutions"
      >
        Решения
      </Link>
      <Link
        className="nav__link"
        to="/users"
        aria-current={onUsers ? 'page' : undefined}
        data-testid="operator-nav-users"
      >
        Пользователи
      </Link>
      <Link
        className="nav__link"
        to="/announcements"
        aria-current={onAnnouncements ? 'page' : undefined}
        data-testid="operator-nav-announcements"
      >
        Объявления
      </Link>
      <Link
        className="nav__link"
        to="/access-rights"
        aria-current={onAccessRights ? 'page' : undefined}
        data-testid="operator-nav-access-rights"
      >
        Права доступа
      </Link>
      <Link
        className="nav__link"
        to="/journal"
        aria-current={onJournal ? 'page' : undefined}
        data-testid="operator-nav-journal"
      >
        Журнал
      </Link>
      <Link
        className="nav__link"
        to="/company"
        aria-current={onCompany ? 'page' : undefined}
        data-testid="operator-nav-company"
      >
        Реквизиты
      </Link>
      <Link
        className="nav__link"
        to="/personnel-duplicates"
        aria-current={onDuplicates ? 'page' : undefined}
        data-testid="operator-nav-personnel-duplicates"
      >
        Дубли персонала
      </Link>
    </nav>
  );
}
