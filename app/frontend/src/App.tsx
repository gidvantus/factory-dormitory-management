import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';

import { MetrikaGate } from './analytics/MetrikaGate';
import { RequireAuth } from './auth/RequireAuth';
import { CookieConsent } from './components/CookieConsent';
import { RouteSeo } from './seo/RouteSeo';
import { Activate } from './pages/Activate';
import { Cabinet } from './pages/Cabinet';
import { Document } from './pages/Document';
import { ForgotPassword } from './pages/ForgotPassword';
import { Impersonate } from './pages/Impersonate';
import { Landing } from './pages/Landing';
import { NotFound } from './pages/NotFound';
import { Pricing } from './pages/Pricing';
import { AccessRights } from './workspace/AccessRights';
import { Dormitories } from './workspace/Dormitories';
import { DormitoryDetails } from './workspace/dormitories/DormitoryDetails';
import { Documents } from './workspace/Documents';
import { Journal } from './workspace/Journal';
import { Members } from './workspace/Members';
import { Notifications } from './workspace/Notifications';
import { Organization } from './workspace/Organization';
import { PersonalData } from './workspace/PersonalData';
import { Shop } from './workspace/Shop';
import { WorkspaceOverview } from './workspace/WorkspaceOverview';
import { DormitoryDesignPreview } from './pages/DormitoryDesignPreview';

const StatisticsDesignPreview = lazy(() =>
  import('./pages/StatisticsDesignPreview').then((module) => ({
    default: module.StatisticsDesignPreview,
  })),
);
const PricingDesignPreview = lazy(() =>
  import('./pages/PricingDesignPreview').then((module) => ({
    default: module.PricingDesignPreview,
  })),
);
const PricingCalculatorPreview = lazy(() =>
  import('./pages/pricing-calculator-preview/PricingCalculatorPreview').then((module) => ({
    default: module.PricingCalculatorPreview,
  })),
);
const DashboardTariffDesignPreview = lazy(() =>
  import('./pages/DashboardTariffDesignPreview').then((module) => ({
    default: module.DashboardTariffDesignPreview,
  })),
);
const OverviewDesignPreview = lazy(() =>
  import('./pages/overview-preview/OverviewDesignPreview').then((module) => ({
    default: module.OverviewDesignPreview,
  })),
);
const InvitationPreview = lazy(() =>
  import('./pages/invitation-preview/InvitationPreview').then((module) => ({
    default: module.InvitationPreview,
  })),
);
const NotificationBuilderPreview = lazy(() =>
  import('./pages/notification-builder-preview/NotificationBuilderPreview').then((module) => ({
    default: module.NotificationBuilderPreview,
  })),
);
const SidebarTariffDesignPreview = lazy(() =>
  import('./pages/SidebarTariffDesignPreview').then((module) => ({
    default: module.SidebarTariffDesignPreview,
  })),
);
const ShopDesignPreview = lazy(() =>
  import('./pages/ShopDesignPreview').then((module) => ({
    default: module.ShopDesignPreview,
  })),
);
const PersonnelWorkspaceDesignPreview = lazy(() =>
  import('./pages/personnel-workspace-preview/PersonnelWorkspaceDesignPreview').then((module) => ({
    default: module.PersonnelWorkspaceDesignPreview,
  })),
);
const PersonnelTabsDesignPreview = lazy(() =>
  import('./pages/personnel-tabs-preview/PersonnelTabsDesignPreview').then((module) => ({
    default: module.PersonnelTabsDesignPreview,
  })),
);
const PersonnelTabBuilder = lazy(() =>
  import('./pages/personnel-tab-builder/PersonnelProjectPreview').then((module) => ({
    default: module.PersonnelProjectPreview,
  })),
);
const ArrivalSettingsPreview = lazy(() =>
  import('./pages/arrival-settings-preview/ArrivalSettingsPreview').then((module) => ({
    default: module.ArrivalSettingsPreview,
  })),
);
const ArrivalWorkflowPreview = lazy(() =>
  import('./pages/arrival-workflow-preview/ArrivalWorkflowPreview').then((module) => ({
    default: module.ArrivalWorkflowPreview,
  })),
);
const ConstructorLab = lazy(() =>
  import('./pages/constructor-lab/ConstructorLab').then((module) => ({
    default: module.ConstructorLab,
  })),
);
const CellFillPreview = lazy(() =>
  import('./pages/cell-fill-preview/CellFillPreview').then((module) => ({
    default: module.CellFillPreview,
  })),
);
const HostelBuilderPreview = lazy(
  () => import('./pages/hostel-builder-preview/HostelBuilderPreview'),
);
const ConstructorProjectPreview = lazy(() =>
  import('./pages/constructor-sandbox/ConstructorSandbox').then((module) => ({
    default: module.ConstructorSandbox,
  })),
);
const ConstructorWindows = lazy(() =>
  import('./pages/constructor-windows/ConstructorWindows').then((module) => ({
    default: module.ConstructorWindows,
  })),
);
const Statistics = lazy(() =>
  import('./workspace/Statistics').then((module) => ({ default: module.Statistics })),
);
const Crm = lazy(() => import('./crm/Crm').then((module) => ({ default: module.Crm })));
const PersonnelDesignPreview = lazy(() =>
  import('./pages/personnel-preview/PersonnelDesignPreview').then((module) => ({
    default: module.PersonnelDesignPreview,
  })),
);
const Personnel = lazy(() =>
  import('./workspace/personnel/PersonnelWithBuilder').then((module) => ({
    default: module.PersonnelWithBuilder,
  })),
);

/**
 * Главная — лендинг; вход и регистрация открываются на ней же модальным окном,
 * но остаются отдельными адресами `/login` и `/register`, чтобы на них можно
 * было сослаться и обновить страницу. Экран активации стоит вне `RequireAuth`:
 * неактивный пользователь обязан до него дойти. Запрос восстановления пароля —
 * тоже отдельный адрес `/forgot-password`: на него ссылаются из формы входа и
 * из письма, и он доступен без сессии, как и `/activate`. Страница тарифов
 * `/pricing` тоже вне `RequireAuth`: прайс публичный, и отдельного раздела
 * «Тарифы» в кабинете больше нет — старые кабинетные адреса
 * (`/cabinet/tariffs`, `/cabinet/tariffs/catalog`) редиректят сюда же, поэтому
 * редиректы стоят рядом с `/pricing`, а не внутри дерева `/cabinet`: по старой
 * закладке анонимный посетитель обязан попасть на прайс, а не на экран входа.
 * Публичные документы `/documents/:code` — там же, вне `RequireAuth`: на них
 * ведут ссылки из подвала, и открывать их обязан анонимный посетитель.
 * Плашка согласия на cookie смонтирована рядом с маршрутами, а не внутри них:
 * так она видна и на публичных экранах, и во всём кабинете, и при этом не
 * перемонтируется при переходах — согласие не сбрасывается навигацией.
 */
export function App(): JSX.Element {
  return (
    <>
      <CookieConsent />
      {/* Гейт Метрики стоит рядом с плашкой и по той же причине: согласие живёт
          вне маршрутов, поэтому счётчик не перезапускается при переходах в кабинете. */}
      <MetrikaGate />
      {/* Title/description/canonical/robots по адресу: SPA меняет их без
          перезагрузки, серверные значения описывают только первую загрузку. */}
      <RouteSeo />
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route
          path="/preview/notification-builder"
          element={
            <Suspense fallback={<p role="status">Загрузка конструктора уведомлений…</p>}>
              <NotificationBuilderPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/invitations"
          element={
            <Suspense fallback={<p role="status">Загрузка вариантов приглашения…</p>}>
              <InvitationPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/cell-fill"
          element={
            <Suspense fallback={<p role="status">Загрузка настроек заполнения…</p>}>
              <CellFillPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/hostel-builder"
          element={
            <Suspense fallback={<p role="status">Загрузка конструктора хостелов…</p>}>
              <HostelBuilderPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/personnel-tab-builder"
          element={
            <Suspense fallback={<p role="status">Загрузка конструктора подвкладок…</p>}>
              <PersonnelTabBuilder />
            </Suspense>
          }
        />
        <Route
          path="/preview/overview"
          element={
            <Suspense fallback={<p role="status">Загрузка вариантов обзора…</p>}>
              <OverviewDesignPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/constructors-organized/*"
          element={
            <Suspense fallback={<p role="status">Загрузка конструкторов…</p>}>
              <ConstructorWindows organizationDemo />
            </Suspense>
          }
        />
        <Route
          path="/preview/constructors-windows-live/*"
          element={
            <Suspense fallback={<p role="status">Загрузка тестового кабинета…</p>}>
              <ConstructorWindows liveResult />
            </Suspense>
          }
        />
        <Route
          path="/preview/constructors-windows/*"
          element={
            <Suspense fallback={<p role="status">Загрузка тестового кабинета…</p>}>
              <ConstructorWindows />
            </Suspense>
          }
        />
        <Route
          path="/preview/constructors-project/*"
          element={
            <Suspense fallback={<p role="status">Загрузка тестового кабинета…</p>}>
              <ConstructorProjectPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/constructors"
          element={
            <Suspense fallback={<p role="status">Загрузка вариантов конструкторов…</p>}>
              <ConstructorLab />
            </Suspense>
          }
        />
        <Route
          path="/preview/pricing-calculator"
          element={
            <Suspense fallback={<p role="status">Загрузка калькулятора стоимости…</p>}>
              <PricingCalculatorPreview />
            </Suspense>
          }
        />
        <Route path="/preview/dormitory-settings" element={<DormitoryDesignPreview />} />
        <Route
          path="/preview/arrival-workflow"
          element={
            <Suspense fallback={<p role="status">Загрузка макета заселения…</p>}>
              <ArrivalWorkflowPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/arrival-settings"
          element={
            <Suspense fallback={<p role="status">Загрузка макета плана заездов…</p>}>
              <ArrivalSettingsPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/personnel-tabs"
          element={
            <Suspense fallback={<p role="status">Загрузка вариантов персонала…</p>}>
              <PersonnelTabsDesignPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/personnel-workspace"
          element={
            <Suspense fallback={<p role="status">Загрузка вариантов рабочей поверхности…</p>}>
              <PersonnelWorkspaceDesignPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/shop"
          element={
            <Suspense fallback={<p role="status">Загрузка вариантов магазина…</p>}>
              <ShopDesignPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/overview-tariff"
          element={
            <Suspense fallback={<p role="status">Загрузка вариантов блока тарифа…</p>}>
              <DashboardTariffDesignPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/sidebar-tariff"
          element={
            <Suspense fallback={<p role="status">Загрузка макета панели…</p>}>
              <SidebarTariffDesignPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/pricing"
          element={
            <Suspense fallback={<p role="status">Загрузка вариантов тарифов…</p>}>
              <PricingDesignPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/personnel"
          element={
            <Suspense fallback={<p role="status">Загрузка макета…</p>}>
              <PersonnelDesignPreview />
            </Suspense>
          }
        />
        <Route
          path="/preview/statistics"
          element={
            <Suspense fallback={<p role="status">Загрузка макета…</p>}>
              <StatisticsDesignPreview />
            </Suspense>
          }
        />
        <Route path="/login" element={<Landing />} />
        <Route path="/register" element={<Landing />} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/pricing" element={<Pricing />} />
        {/* Старые кабинетные адреса прайса: раздела «Тарифы» больше нет, но закладки
            не должны давать 404 или экран входа — редирект ведёт на публичный прайс. */}
        <Route path="/cabinet/tariffs" element={<Navigate to="/pricing" replace />} />
        <Route path="/cabinet/tariffs/catalog" element={<Navigate to="/pricing" replace />} />
        <Route path="/documents/:code" element={<Document />} />
        <Route path="/activate" element={<Activate />} />
        <Route path="/activate/:token" element={<Activate />} />
        {/* Ссылка входа под пользователем (`/su/:token`) — тоже вне `RequireAuth`:
            сессию ставит сама страница, а до её ответа посетитель анонимен. */}
        <Route path="/su/:token" element={<Impersonate />} />
        <Route
          path="/cabinet"
          element={
            <RequireAuth>
              <Cabinet />
            </RequireAuth>
          }
        >
          <Route index element={<WorkspaceOverview />} />
          <Route path="dormitories" element={<Dormitories />} />
          <Route path="dormitories/:dormitoryId/*" element={<DormitoryDetails />} />
          <Route path="organization" element={<Organization />} />
          <Route path="organization/members" element={<Members />} />
          <Route path="organization/access-rights" element={<AccessRights />} />
          {/* «Магазин улучшений» работает и на закрытом пробном периоде: решение
              покупают именно тогда, когда кабинет закрыт. */}
          <Route path="shop" element={<Shop />} />
          {/* «Уведомления» — платная функция: без права организации страница
              сама показывает состояние «решение не подключено». */}
          <Route path="notifications" element={<Notifications />} />
          {/* Раздел «Документы» работает и на закрытом пробном периоде: счёт
              выставляется именно тогда, когда кабинет закрыт. */}
          <Route path="documents" element={<Documents />} />
          <Route
            path="personnel"
            element={
              <Suspense fallback={<p role="status">Загружаем персонал…</p>}>
                <Personnel />
              </Suspense>
            }
          />
          <Route
            path="crm"
            element={
              <Suspense fallback={<p role="status">Загружаем карточки…</p>}>
                <Crm />
              </Suspense>
            }
          />
          {/* Вкладка «Интеграция» внутри CRM: статический маршрут стоит раньше
              `crm/:cardId`, чтобы не открывать drawer карточки с id «integrations». */}
          <Route
            path="crm/integrations"
            element={
              <Suspense fallback={<p role="status">Загружаем карточки…</p>}>
                <Crm />
              </Suspense>
            }
          />
          <Route
            path="crm/settings"
            element={
              <Suspense fallback={<p role="status">Загружаем карточки…</p>}>
                <Crm />
              </Suspense>
            }
          />
          <Route
            path="crm/:cardId"
            element={
              <Suspense fallback={<p role="status">Загружаем карточки…</p>}>
                <Crm />
              </Suspense>
            }
          />
          <Route
            path="statistics"
            element={
              <Suspense fallback={<p>Загрузка статистики…</p>}>
                <Statistics />
              </Suspense>
            }
          />
          <Route
            path="statistics/:reportId"
            element={
              <Suspense fallback={<p>Загрузка отчёта…</p>}>
                <Statistics />
              </Suspense>
            }
          />
          {/* «Журнал действий» — раздел владельца организации. Права проверяет
              сервер (403 остальным ролям), экран показывает это состояние сам. */}
          <Route path="journal" element={<Journal />} />
          <Route path="profile" element={<PersonalData />} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Routes>
    </>
  );
}
