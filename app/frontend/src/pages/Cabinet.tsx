import { useEffect, useRef, useState } from 'react';
import { Link, Navigate, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';

import { api, type PlatformAnnouncement as PlatformAnnouncementDTO } from '../api/client';
import { useSession } from '../auth/SessionProvider';
import { hasSectionAccess, sectionForPath, sections } from '../auth/sectionPermissions';
import { SubscriptionProvider } from '../auth/SubscriptionProvider';
import { TrialProvider, useTrial } from '../auth/TrialProvider';
import { subscribeToTrialExpired } from '../auth/trial';
import { PlatformAnnouncement } from '../components/PlatformAnnouncement';
import { TableHorizontalScrollbar } from '../components/TableHorizontalScrollbar';
import { NewYearSnow } from '../seasonal/NewYearSnow';
import { isSnowEnabled } from '../seasonal/snowConfig';
import { SidebarTariff } from '../workspace/SidebarTariff';
import { SolutionsProvider, useSolutions } from '../workspace/SolutionsProvider';
import { JOURNAL_CODE, PUSH_NOTIFICATIONS_CODE } from '../workspace/solutions';
import { userInitials } from '../workspace/userInitials';
import { WorkspaceIcon } from '../workspace/WorkspaceIcon';
import type { WorkspaceIconName } from '../workspace/WorkspaceIcon';
import styles from '../workspace/Workspace.module.css';

const sectionTitles: Record<string, string> = {
  '/cabinet': 'Обзор',
  '/cabinet/dormitories': 'Общежития',
  '/cabinet/shop': 'Магазин улучшений',
  '/cabinet/notifications': 'Push-уведомления',
  '/cabinet/documents': 'Документы',
  '/cabinet/organization': 'Организация',
  '/cabinet/organization/members': 'Сотрудники',
  '/cabinet/organization/access-rights': 'Права и доступы',
  '/cabinet/personnel': 'Персонал',
  '/cabinet/crm': 'CRM',
  '/cabinet/statistics': 'Статистика',
  '/cabinet/journal': 'Журнал',
  '/cabinet/profile': 'Личные данные',
};

/**
 * Разделы, закрытые после окончания пробного периода.
 *
 * Список ведётся явно, а не «всё, кроме перечисленного»: открытыми остаются
 * «Обзор», «Магазин улучшений», «Документы», «Организация» и «Личные данные»,
 * и новый рабочий раздел должен появиться здесь осознанно, а не закрыться
 * случайно.
 *
 * «Журнал» и «Push-уведомления» стоят здесь с #195: своего срока у решений больше нет,
 * право действует, пока действует тариф, поэтому без тарифа эти разделы не
 * работают — платные ручки отвечают `403`, и увести на обзор честнее, чем открыть
 * экран, который всё равно откажет. Открывает их оплата тарифа, а не покупка
 * решения: купленное право ждёт живого тарифа.
 */
const CLOSED_SECTIONS = [
  '/cabinet/dormitories',
  '/cabinet/personnel',
  '/cabinet/crm',
  '/cabinet/statistics',
  '/cabinet/organization/members',
  '/cabinet/journal',
  '/cabinet/notifications',
];

function isClosedSection(path: string): boolean {
  return CLOSED_SECTIONS.some((section) => path === section || path.startsWith(`${section}/`));
}

interface SolutionNavItem {
  /** Код решения из каталога: пункт виден при действующем праве на него. */
  code: string;
  to: string;
  testId: string;
  label: string;
  icon: WorkspaceIconName;
}

/**
 * Пункты меню платных решений: право на решение включает свой раздел кабинета.
 *
 * Порядок этих пунктов в боковом меню задаётся одним списком, а разворачивается
 * он сразу после «Магазина улучшений»: купленное решение обязано появляться
 * после магазина, а не в середине меню. Новое решение добавляется сюда строкой.
 */
const SOLUTION_NAV_ITEMS: readonly SolutionNavItem[] = [
  {
    code: PUSH_NOTIFICATIONS_CODE,
    to: '/cabinet/notifications',
    testId: 'workspace-nav-notifications',
    label: 'Push-уведомления',
    icon: 'bell',
  },
];

/**
 * Оболочка кабинета вместе с состоянием пробного периода, подпиской и правами
 * на решения.
 *
 * `SubscriptionProvider` стоит рядом с `TrialProvider` и оборачивает ту же
 * оболочку: срок тарифа нужен и ленте обзора, и предупреждению о скором конце,
 * и пределу мест на странице сотрудников, а читается он один раз на весь
 * кабинет. `SolutionsProvider` отвечает за права на платные решения.
 */
export function Cabinet(): JSX.Element {
  return (
    <TrialProvider>
      <SubscriptionProvider>
        <SolutionsProvider>
          <CabinetShell />
        </SolutionsProvider>
      </SubscriptionProvider>
    </TrialProvider>
  );
}

function CabinetShell(): JSX.Element {
  const { user, logout } = useSession();
  const presenceAccount = user?.is_active && user.role ? user.email : null;
  const canOpen = (key: Parameters<typeof hasSectionAccess>[1]): boolean =>
    hasSectionAccess(user?.permissions, key, user?.role);
  const { locked } = useTrial();
  const { ownedCodes } = useSolutions();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const trimmedPath = pathname.replace(/\/$/, '');
  const sectionPath = trimmedPath.split('/').slice(0, 3).join('/');
  // Сначала точный адрес, потом общий раздел: у «Сотрудников» свой заголовок,
  // хотя они и вложены в «Организацию».
  const sectionTitle = sectionTitles[trimmedPath] ?? sectionTitles[sectionPath] ?? 'Обзор';
  const [menuOpen, setMenuOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState('');
  const [announcements, setAnnouncements] = useState<PlatformAnnouncementDTO[]>([]);
  // Новогоднее оформление (#330) — декоративный слой кабинета. Атрибут на корне
  // включает снежные шапки в `snow.css`; при выключенном конфиге, вне сезона и
  // при `prefers-reduced-motion` его нет, и кабинет выглядит как обычно.
  const newYearSnow = isSnowEnabled(new Date());
  const sidebarRef = useRef<HTMLElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const mainRef = useRef<HTMLElement>(null);

  useEffect(() => {
    if (!presenceAccount || loggingOut) return;
    let lastSignal = -Infinity;
    let request: AbortController | undefined;

    function sendPresence(): void {
      const now = performance.now();
      if (document.visibilityState === 'hidden' || now - lastSignal < 30_000) return;
      lastSignal = now;
      request?.abort();
      request = new AbortController();
      void api.sendOrganizationPresence(request.signal).catch(() => undefined);
    }

    sendPresence();
    const timer = window.setInterval(sendPresence, 60_000);
    document.addEventListener('visibilitychange', sendPresence);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', sendPresence);
      request?.abort();
    };
  }, [loggingOut, presenceAccount]);

  useEffect(() => {
    const previousTitle = document.title;
    document.title = `${sectionTitle} — Домовой`;
    mainRef.current
      ?.querySelector<HTMLElement>('h1, [data-workspace-focus]')
      ?.focus({ preventScroll: true });
    return () => {
      document.title = previousTitle;
    };
  }, [sectionTitle, pathname]);

  useEffect(() => {
    if (!window.matchMedia) return;
    const desktop = window.matchMedia('(min-width: 761px)');
    const closeMenu = (): void => setMenuOpen(false);
    desktop.addEventListener('change', closeMenu);
    return () => desktop.removeEventListener('change', closeMenu);
  }, []);

  useEffect(
    // 403 «пробный период закончился» с рабочей ручки: раздел закрылся, пока
    // пользователь в нём находился. Уводим на обзор — там ссылка на тарифы.
    () =>
      subscribeToTrialExpired(() => {
        if (isClosedSection(trimmedPath)) navigate('/cabinet', { replace: true });
      }),
    [trimmedPath, navigate],
  );

  useEffect(() => {
    if (!menuOpen) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    sidebarRef.current?.querySelector<HTMLElement>('[aria-current="page"]')?.focus();

    function onKeyDown(event: KeyboardEvent): void {
      if (event.key === 'Escape') {
        setMenuOpen(false);
        toggleRef.current?.focus();
      }
      if (event.key !== 'Tab') return;
      const focusable = sidebarRef.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled])',
      );
      const first = focusable?.[0];
      const last = focusable?.[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }

    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [menuOpen]);

  useEffect(() => {
    // Объявления подгружаются при открытии кабинета и при возврате на вкладку
    // (visibilitychange). Ошибка фонового опроса не выводится — по макету #414
    // шума в кабинете не должно; прежние объявления остаются на экране.
    let request: AbortController | undefined;

    function loadAnnouncements(): void {
      if (document.visibilityState === 'hidden') return;
      request?.abort();
      request = new AbortController();
      const signal = request.signal;
      void api.getAnnouncements(signal).then(
        (items) => {
          if (!signal.aborted) setAnnouncements(items);
        },
        () => undefined,
      );
    }

    loadAnnouncements();
    document.addEventListener('visibilitychange', loadAnnouncements);
    return () => {
      document.removeEventListener('visibilitychange', loadAnnouncements);
      request?.abort();
    };
  }, []);

  function closeMenu(): void {
    setMenuOpen(false);
  }

  async function handleLogout(): Promise<void> {
    if (loggingOut) return;
    setLoggingOut(true);
    setLogoutError('');
    try {
      await logout();
      navigate('/login', { replace: true });
    } catch {
      setLogoutError('Не удалось выйти из аккаунта. Проверьте соединение и попробуйте ещё раз.');
      setLoggingOut(false);
      closeMenu();
    }
  }

  return (
    <div
      className={styles.shell}
      data-testid="cabinet-page"
      data-menu-open={String(menuOpen)}
      data-new-year={newYearSnow ? 'true' : undefined}
    >
      <NewYearSnow />
      <button
        className={styles['mobile-backdrop']}
        type="button"
        aria-label="Закрыть меню"
        tabIndex={-1}
        onClick={() => {
          closeMenu();
          toggleRef.current?.focus();
        }}
      />
      <aside
        className={styles.sidebar}
        id="workspace-sidebar"
        aria-label="Боковая панель"
        ref={sidebarRef}
      >
        <Link
          className={styles.brand}
          to="/"
          aria-label="Домовой — главная"
          data-testid="logo-link"
        >
          <svg className={styles['brand-mark']} viewBox="0 0 40 40" aria-hidden="true">
            <rect width="40" height="40" rx="12" fill="#DCEEE4" />
            <g
              fill="none"
              stroke="#27313D"
              strokeWidth="3"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M9 19 20 9l11 10M12.5 19v12h15V19M17 31v-6h6v6" />
            </g>
          </svg>
          <span className={styles['brand-name']}>Домовой</span>
        </Link>
        {/* Подписи «Учёт проживающих в общежитиях» здесь больше нет: место в
            панели отдано карточке тарифа (#124), а отступ между логотипом и
            заголовком меню держит сам заголовок — `margin-top` в `.nav-label`. */}
        <nav aria-label="Основные разделы">
          <p className={styles['nav-label']}>Рабочее пространство</p>
          <ul className={styles['nav-list']}>
            {canOpen('overview_enabled') && (
              <li>
                <NavLink
                  className={styles['nav-link']}
                  to="/cabinet"
                  end
                  onClick={closeMenu}
                  data-testid="workspace-nav-overview"
                >
                  <WorkspaceIcon name="overview" />
                  Обзор
                </NavLink>
              </li>
            )}
            {canOpen('dormitories_enabled') && (
              <li>
                <NavLink
                  className={styles['nav-link']}
                  to="/cabinet/dormitories"
                  aria-disabled={locked || undefined}
                  tabIndex={locked ? -1 : undefined}
                  onClick={(event) => {
                    if (locked) event.preventDefault();
                    closeMenu();
                  }}
                  data-testid="workspace-nav-dormitories"
                >
                  <WorkspaceIcon name="house" />
                  Общежития
                </NavLink>
              </li>
            )}
            {canOpen('documents_enabled') && (
              <li>
                {/* «Документы» не перечислены в `CLOSED_SECTIONS`: счета и акты
                  нужны именно на закрытом пробном периоде. */}
                <NavLink
                  className={styles['nav-link']}
                  to="/cabinet/documents"
                  onClick={closeMenu}
                  data-testid="workspace-nav-documents"
                >
                  <WorkspaceIcon name="document" />
                  Документы
                </NavLink>
              </li>
            )}
            {canOpen('personnel_enabled') && (
              <li>
                <NavLink
                  className={styles['nav-link']}
                  to="/cabinet/personnel"
                  aria-disabled={locked || undefined}
                  tabIndex={locked ? -1 : undefined}
                  onClick={(event) => {
                    if (locked) event.preventDefault();
                    closeMenu();
                  }}
                  data-testid="workspace-nav-personnel"
                >
                  <WorkspaceIcon name="people" />
                  Персонал
                </NavLink>
              </li>
            )}
            {canOpen('crm') && (
              <li>
                <NavLink
                  className={styles['nav-link']}
                  to="/cabinet/crm"
                  aria-disabled={locked || undefined}
                  tabIndex={locked ? -1 : undefined}
                  onClick={(event) => {
                    if (locked) event.preventDefault();
                    closeMenu();
                  }}
                  data-testid="workspace-nav-crm"
                >
                  <WorkspaceIcon name="profile" />
                  CRM
                </NavLink>
              </li>
            )}
            {canOpen('statistics_enabled') && (
              <li>
                <NavLink
                  className={styles['nav-link']}
                  to="/cabinet/statistics"
                  aria-disabled={locked || undefined}
                  tabIndex={locked ? -1 : undefined}
                  onClick={(event) => {
                    if (locked) event.preventDefault();
                    closeMenu();
                  }}
                  data-testid="workspace-nav-statistics"
                >
                  <WorkspaceIcon name="chart" />
                  Статистика
                </NavLink>
              </li>
            )}
            {/* «Журнал» — раздел уровня владельца и платное решение каталога (#95):
                пункт виден, только когда роль `owner` **и** у организации есть
                право на решение `journal`. Без права раздел не показывать нельзя
                «на всякий случай»: прямой заход по адресу объяснит состояние.
                Право с #195 работает по тарифу, поэтому раздел стоит и в
                `CLOSED_SECTIONS`: на закрытом кабинете каталог права не отдаёт, а
                прямой заход уводит на обзор, как у остальных рабочих разделов. */}
            {user?.role === 'owner' && ownedCodes.has(JOURNAL_CODE) && (
              <li>
                <NavLink
                  className={styles['nav-link']}
                  to="/cabinet/journal"
                  onClick={closeMenu}
                  data-testid="workspace-nav-journal"
                >
                  <WorkspaceIcon name="journal" />
                  Журнал
                </NavLink>
              </li>
            )}
            {canOpen('shop_enabled') && (
              <li>
                {/* «Магазин улучшений» открыт всегда: на закрытом кабинете он
                  показывает, что даёт тариф, и ведёт к его оплате — покупка самих
                  решений с #195 требует живого тарифа. Стоит после
                  «Статистики»: за ним идут разделы купленных решений. */}
                <NavLink
                  className={styles['nav-link']}
                  to="/cabinet/shop"
                  onClick={closeMenu}
                  data-testid="workspace-nav-shop"
                >
                  <WorkspaceIcon name="info" />
                  Магазин улучшений
                </NavLink>
              </li>
            )}
            {user?.role === 'owner' &&
              SOLUTION_NAV_ITEMS.filter((item) => ownedCodes.has(item.code)).map((item) => (
                <li key={item.code}>
                  {/* Раздел платной функции виден только при действующем праве
                    организации. Прямой заход по адресу без права показывает
                    состояние «решение не подключено». */}
                  <NavLink
                    className={styles['nav-link']}
                    to={item.to}
                    onClick={closeMenu}
                    data-testid={item.testId}
                  >
                    <WorkspaceIcon name={item.icon} />
                    {item.label}
                  </NavLink>
                </li>
              ))}
          </ul>
        </nav>
        <div className={styles['sidebar-bottom']}>
          {/* Карточка тарифа — первый блок нижней части панели: она отвечает на
              вопрос «до какого числа оплачено», и до неё же дотягивается взгляд
              после меню. Читает ту же подписку, что обзор, — запроса не добавляет. */}
          <SidebarTariff />
          <nav className={styles['account-nav']} aria-label="Учётная запись">
            {canOpen('organization_enabled') && (
              <NavLink
                className={styles['nav-link']}
                to="/cabinet/organization"
                end
                onClick={closeMenu}
                data-testid="workspace-nav-organization"
              >
                <WorkspaceIcon name="building" />
                Организация
              </NavLink>
            )}
            {canOpen('members_enabled') && (
              <NavLink
                className={styles['nav-link']}
                to="/cabinet/organization/members"
                aria-disabled={locked || undefined}
                tabIndex={locked ? -1 : undefined}
                onClick={(event) => {
                  if (locked) event.preventDefault();
                  closeMenu();
                }}
                data-testid="workspace-nav-members"
              >
                <WorkspaceIcon name="people" />
                Сотрудники
              </NavLink>
            )}
            {/* «Права и доступы» — только владелец, независимо от флагов и
                пробного периода: раздел принадлежит организации и остаётся
                открытым, пока владелец не сменит роль. */}
            {user?.role === 'owner' && (
              <NavLink
                className={styles['nav-link']}
                to="/cabinet/organization/access-rights"
                onClick={closeMenu}
                data-testid="workspace-nav-access-rights"
              >
                <WorkspaceIcon name="lock" />
                Права и доступы
              </NavLink>
            )}
            {canOpen('profile_enabled') && (
              <NavLink
                className={styles['nav-link']}
                to="/cabinet/profile"
                onClick={closeMenu}
                data-testid="workspace-nav-profile"
              >
                <WorkspaceIcon name="profile" />
                Личные данные
              </NavLink>
            )}
          </nav>
          <div className={styles.account}>
            <span className={styles['account-avatar']} aria-hidden="true">
              {userInitials(user?.full_name ?? '')}
            </span>
            <div className={styles['account-info']}>
              <p className={styles['account-name']} title={user?.full_name}>
                {user?.full_name}
              </p>
              <p className={styles['account-email']} title={user?.email}>
                {user?.email}
              </p>
            </div>
            <button
              className={styles.logout}
              type="button"
              data-testid="logout-button"
              onClick={() => void handleLogout()}
              disabled={loggingOut}
              title="Выйти"
              aria-label={loggingOut ? 'Выходим…' : 'Выйти'}
            >
              <WorkspaceIcon name="door" />
            </button>
          </div>
        </div>
      </aside>
      <div className={styles.workspace}>
        <header className={styles.topbar}>
          <button
            className={styles['menu-toggle']}
            ref={toggleRef}
            type="button"
            aria-label={menuOpen ? 'Закрыть меню' : 'Открыть меню'}
            aria-controls="workspace-sidebar"
            aria-expanded={menuOpen}
            data-testid="workspace-menu-toggle"
            onClick={() => setMenuOpen(!menuOpen)}
          >
            <WorkspaceIcon name="menu" />
          </button>
          <div className={styles.breadcrumbs}>
            <span>Рабочее пространство</span>
            <WorkspaceIcon name="chevron" />
            <strong>{sectionTitle}</strong>
          </div>
        </header>
        <main ref={mainRef}>
          <PlatformAnnouncement announcements={announcements} />
          {user?.is_active === false && (
            <p className={styles['activation-banner']} data-testid="activation-banner" role="alert">
              Кабинет не активирован: мы отправили письмо со ссылкой. Откройте её или{' '}
              <Link to="/activate">запросите письмо ещё раз</Link>.
            </p>
          )}
          {logoutError && (
            <p className={styles['logout-error']} role="alert">
              {logoutError}
            </p>
          )}
          {(() => {
            // Обзор — обычный раздел с флагом. Без него вход в `/cabinet` вёл бы
            // в «Раздел недоступен», поэтому уводим в первый доступный раздел.
            if (trimmedPath === '/cabinet' && !canOpen('overview_enabled')) {
              return (
                <Navigate
                  to={canOpen('dormitories_enabled') ? '/cabinet/dormitories' : '/cabinet/profile'}
                  replace
                />
              );
            }
            const section = sectionForPath(trimmedPath);
            if (section && !canOpen(section.key)) {
              if (section.key === 'crm') {
                const fallback =
                  sections.find((item) => canOpen(item.key))?.path ?? '/cabinet/profile';
                return <Navigate to={fallback} replace />;
              }
              return (
                <section role="alert">
                  <h1>Раздел недоступен</h1>
                  <p>Доступ к разделу «{section.label}» отключён для вашей должности.</p>
                </section>
              );
            }
            return locked && isClosedSection(trimmedPath) ? (
              <Navigate to="/cabinet" replace />
            ) : (
              <Outlet />
            );
          })()}
        </main>
        <TableHorizontalScrollbar scopeRef={mainRef} />
      </div>
    </div>
  );
}
