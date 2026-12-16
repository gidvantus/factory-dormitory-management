import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { ExchangePermissionsContext } from '../../auth/exchangePermissions';
import { mockFetch } from '../../test/mockFetch';
import { renderWithExchangePermissions as render } from '../../test/renderWithExchangePermissions';
import { TableExchange } from './TableExchange';

afterEach(() => {
  sessionStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const props = {
  dormitoryId: '7',
  tableKey: 'custom_9',
  name: 'Отпуск',
  options: {},
  readOnly: false,
  beforeAction: async () => {},
  onImported: () => {},
};

it.each([
  [false, false],
  [true, false],
  [false, true],
  [true, true],
])(
  'импорт скрыт, экспорт виден по правам: импорт %s, экспорт %s',
  (importEnabled, exportEnabled) => {
    render(<TableExchange {...props} />, {
      import_enabled: importEnabled,
      export_enabled: exportEnabled,
    });
    expect(screen.queryByRole('button', { name: 'Импорт из Excel' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Скачать шаблон' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Экспорт в Excel' }) !== null).toBe(exportEnabled);
  },
);

it('экспорт не зависит от флагов импорта', () => {
  render(<TableExchange {...props} />, { import_enabled: true, export_enabled: false });
  expect(screen.queryByRole('button', { name: 'Импорт из Excel' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Экспорт в Excel' })).not.toBeInTheDocument();
});

it('скачивает экспорт с периодом и зовёт beforeAction', async () => {
  const before = vi.fn().mockResolvedValue(undefined);
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  vi.stubGlobal(
    'URL',
    Object.assign(URL, {
      createObjectURL: vi.fn().mockReturnValue('blob:export'),
      revokeObjectURL: vi.fn(),
    }),
  );
  const fetch = mockFetch(() => ({ status: 200, body: 'xlsx' }));
  render(
    <TableExchange
      {...props}
      beforeAction={before}
      range={{ from: '2026-11-01', to: '2026-11-30' }}
    />,
  );
  await userEvent.setup().click(screen.getByRole('button', { name: 'Экспорт в Excel' }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  expect(before).toHaveBeenCalledOnce();
  expect(fetch.mock.calls[0][0]).toBe(
    '/api/dormitories/7/data-transfer/custom_9/export?from=2026-11-01&to=2026-11-30',
  );
});

it('скачивает экспорт в истории', async () => {
  vi.stubGlobal(
    'URL',
    Object.assign(URL, {
      createObjectURL: vi.fn().mockReturnValue('blob:export'),
      revokeObjectURL: vi.fn(),
    }),
  );
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  const fetch = mockFetch(() => ({ status: 200, body: 'xlsx' }));
  render(<TableExchange {...props} history />);
  await userEvent.setup().click(screen.getByRole('button', { name: 'Экспорт в Excel' }));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  expect(fetch.mock.calls[0][0]).toBe('/api/dormitories/7/data-transfer/custom_9/export');
});

it('экспорт остаётся в режиме чтения и в истории', () => {
  const view = render(<TableExchange {...props} readOnly />);
  expect(screen.getByRole('button', { name: 'Экспорт в Excel' })).toBeInTheDocument();
  view.rerender(
    <ExchangePermissionsContext.Provider value={{ import_enabled: true, export_enabled: true }}>
      <TableExchange {...props} history />
    </ExchangePermissionsContext.Provider>,
  );
  expect(screen.getByRole('button', { name: 'Экспорт в Excel' })).toBeInTheDocument();
});

it('показывает ошибку экспорта', async () => {
  vi.stubGlobal(
    'URL',
    Object.assign(URL, {
      createObjectURL: vi.fn().mockReturnValue('blob:export'),
      revokeObjectURL: vi.fn(),
    }),
  );
  mockFetch(() => ({ status: 500, body: { detail: 'Сервер недоступен' } }));
  render(<TableExchange {...props} />);
  await userEvent.setup().click(screen.getByRole('button', { name: 'Экспорт в Excel' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Сервер недоступен');
});
