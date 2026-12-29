import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { RequireAuth } from './RequireAuth';
import { SessionProvider } from './SessionProvider';
import { sectionForPath, sections } from './sectionPermissions';
import { Cabinet } from '../pages/Cabinet';
import { mockFetch } from '../test/mockFetch';

afterEach(() => vi.unstubAllGlobals());

function mockProfile(permissions: Record<string, boolean>) {
  const profile = {
    email: 'worker@example.com',
    full_name: 'Сотрудник',
    created_at: '2026-01-01T00:00:00Z',
    is_active: true,
    role: 'manager',
    permissions: {
      import_enabled: true,
      export_enabled: true,
      ...permissions,
    },
  };
  mockFetch((url) => {
    if (url.endsWith('/me')) return { status: 200, body: profile };
    if (url.endsWith('/trial'))
      return {
        status: 200,
        body: {
          locked: false,
          is_active: false,
          ends_at: null,
          days_left: 0,
          member_limit: null,
        },
      };
    if (url.endsWith('/tariffs/current'))
      return { status: 200, body: { current: null, is_paid: false, next: null } };
    if (url.endsWith('/solutions')) return { status: 200, body: { items: [] } };
    if (url.endsWith('/solutions/entitlements')) return { status: 200, body: [] };
    return { status: 404, body: { detail: 'Не найдено' } };
  });
}

it.each(sections)(
  'скрывает раздел $label и не монтирует его экран по прямой ссылке',
  async (section) => {
    const page = vi.fn(() => <p>Закрытые данные</p>);
    const isCrm = section.key === 'crm';
    mockProfile({
      ...(isCrm
        ? { crm_individual_enabled: false, crm_legal_entity_enabled: false }
        : { [section.key]: false }),
      // С закрытым Обзором `/cabinet` уводит в первый доступный раздел;
      // закрываем и цели перенаправления, чтобы проверить сам отказ.
      ...(section.key === 'overview_enabled'
        ? { dormitories_enabled: false, profile_enabled: false }
        : {}),
    });
    const Page = page;
    render(
      <MemoryRouter initialEntries={[section.path]}>
        <SessionProvider>
          <Routes>
            <Route
              path="/cabinet"
              element={
                <RequireAuth>
                  <Cabinet />
                </RequireAuth>
              }
            >
              <Route index element={isCrm ? <p>Обзор кабинета</p> : <Page />} />
              {isCrm && <Route path="crm" element={<Page />} />}
              <Route path="*" element={isCrm ? <p>Страница раздела</p> : <Page />} />
            </Route>
          </Routes>
        </SessionProvider>
      </MemoryRouter>,
    );
    if (isCrm) {
      expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
    } else {
      expect(await screen.findByRole('heading', { name: 'Раздел недоступен' })).toBeInTheDocument();
    }
    expect(screen.queryByRole('link', { name: section.label })).not.toBeInTheDocument();
    expect(page).not.toHaveBeenCalled();
  },
);

it('без обоих прав CRM прямой адрес уводит на доступный раздел и не монтирует экран CRM', async () => {
  const crmPage = vi.fn(() => <p>Закрытые данные CRM</p>);
  mockProfile({
    overview_enabled: true,
    crm_individual_enabled: false,
    crm_legal_entity_enabled: false,
  });
  const CrmPage = crmPage;
  render(
    <MemoryRouter initialEntries={['/cabinet/crm']}>
      <SessionProvider>
        <Routes>
          <Route
            path="/cabinet"
            element={
              <RequireAuth>
                <Cabinet />
              </RequireAuth>
            }
          >
            <Route index element={<p>Обзор кабинета</p>} />
            <Route path="crm" element={<CrmPage />} />
          </Route>
        </Routes>
      </SessionProvider>
    </MemoryRouter>,
  );
  expect(await screen.findByText('Обзор кабинета')).toBeInTheDocument();
  expect(screen.queryByTestId('workspace-nav-crm')).not.toBeInTheDocument();
  expect(crmPage).not.toHaveBeenCalled();
});

it('путь «Прав и доступов» не перехватывается разделом «Организация»', () => {
  expect(sectionForPath('/cabinet/organization/access-rights')).toBeUndefined();
  expect(sectionForPath('/cabinet/organization/access-rights/')).toBeUndefined();
  expect(sectionForPath('/cabinet/organization')).toMatchObject({ key: 'organization_enabled' });
});

it('прямая ссылка не-владельца на права доходит до страницы, а не до «Раздел недоступен»', async () => {
  const page = vi.fn(() => <p>Страница прав</p>);
  mockProfile({ overview_enabled: true, organization_enabled: false });
  const Page = page;
  render(
    <MemoryRouter initialEntries={['/cabinet/organization/access-rights']}>
      <SessionProvider>
        <Routes>
          <Route
            path="/cabinet"
            element={
              <RequireAuth>
                <Cabinet />
              </RequireAuth>
            }
          >
            <Route index element={<p>Обзор кабинета</p>} />
            <Route path="organization/access-rights" element={<Page />} />
          </Route>
        </Routes>
      </SessionProvider>
    </MemoryRouter>,
  );

  expect(await screen.findByText('Страница прав')).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Раздел недоступен' })).not.toBeInTheDocument();
  expect(page).toHaveBeenCalled();
});

it.each([
  ['только физлица', { crm_individual_enabled: true, crm_legal_entity_enabled: false }],
  ['только юрлица', { crm_individual_enabled: false, crm_legal_entity_enabled: true }],
  ['оба вида', { crm_individual_enabled: true, crm_legal_entity_enabled: true }],
])('с правом CRM (%s) пункт меню виден и экран монтируется', async (_label, rights) => {
  const crmPage = vi.fn(() => <p>Экран CRM</p>);
  mockProfile({ overview_enabled: true, ...rights });
  const CrmPage = crmPage;
  render(
    <MemoryRouter initialEntries={['/cabinet/crm']}>
      <SessionProvider>
        <Routes>
          <Route
            path="/cabinet"
            element={
              <RequireAuth>
                <Cabinet />
              </RequireAuth>
            }
          >
            <Route index element={<p>Обзор кабинета</p>} />
            <Route path="crm" element={<CrmPage />} />
          </Route>
        </Routes>
      </SessionProvider>
    </MemoryRouter>,
  );
  expect(await screen.findByText('Экран CRM')).toBeInTheDocument();
  expect(screen.getByTestId('workspace-nav-crm')).toBeInTheDocument();
  expect(crmPage).toHaveBeenCalled();
});
