import { Navigate, Route, Routes } from 'react-router-dom';

import { RequireOperator } from './auth/RequireOperator';
import { AccessRights } from './pages/AccessRights';
import { CompanyDetails } from './pages/CompanyDetails';
import { Invoices } from './pages/Invoices';
import { Journal } from './pages/Journal';
import { Login } from './pages/Login';
import { OrganizationCard } from './pages/OrganizationCard';
import { Organizations } from './pages/Organizations';
import { PersonnelDuplicates } from './pages/PersonnelDuplicates';
import { Solutions } from './pages/Solutions';
import { Tariffs } from './pages/Tariffs';
import { Announcements } from './pages/Announcements';
import { UserCard } from './pages/UserCard';
import { Users } from './pages/Users';

/**
 * Маршруты кабинета оператора.
 *
 * `/login` — форма входа без проверки сессии; `/` — список организаций под
 * `RequireOperator` (аноним уезжает на `/login`); `/organizations/:id` —
 * карточка организации; `/invoices` — реестр счетов всех организаций;
 * `/tariffs` — прайс платформы с правкой и снятием с продажи; `/solutions` —
 * каталог решений магазина улучшений с правкой и порядком витрины; `/company` —
 * реквизиты поставщика и строка про НДС; `/users` — список учётных записей
 * платформы; `/users/:id` — карточка пользователя; `/personnel-duplicates` —
 * дубли карточек персонала с объединением. Всё остальное редиректит
 * на `/`, чтобы старый адрес не давал 404.
 */
export function App(): JSX.Element {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        path="/"
        element={
          <RequireOperator>
            <Organizations />
          </RequireOperator>
        }
      />
      <Route
        path="/organizations/:id"
        element={
          <RequireOperator>
            <OrganizationCard />
          </RequireOperator>
        }
      />
      <Route
        path="/invoices"
        element={
          <RequireOperator>
            <Invoices />
          </RequireOperator>
        }
      />
      <Route
        path="/tariffs"
        element={
          <RequireOperator>
            <Tariffs />
          </RequireOperator>
        }
      />
      <Route
        path="/solutions"
        element={
          <RequireOperator>
            <Solutions />
          </RequireOperator>
        }
      />
      <Route
        path="/journal"
        element={
          <RequireOperator>
            <Journal />
          </RequireOperator>
        }
      />
      <Route
        path="/company"
        element={
          <RequireOperator>
            <CompanyDetails />
          </RequireOperator>
        }
      />
      <Route
        path="/access-rights"
        element={
          <RequireOperator>
            <AccessRights />
          </RequireOperator>
        }
      />
      <Route
        path="/users"
        element={
          <RequireOperator>
            <Users />
          </RequireOperator>
        }
      />
      <Route
        path="/users/:id"
        element={
          <RequireOperator>
            <UserCard />
          </RequireOperator>
        }
      />
      <Route
        path="/announcements"
        element={
          <RequireOperator>
            <Announcements />
          </RequireOperator>
        }
      />
      <Route
        path="/personnel-duplicates"
        element={
          <RequireOperator>
            <PersonnelDuplicates />
          </RequireOperator>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
