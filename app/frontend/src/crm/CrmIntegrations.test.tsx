import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockFetch as mockApi } from '../test/mockFetch';
import { Crm } from './Crm';
import { CrmIntegrations } from './CrmIntegrations';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function LocationProbe(): JSX.Element {
  const location = useLocation();
  return <span data-testid="location">{location.pathname}</span>;
}

const CONNECTOR = {
  id: 14,
  name: 'ООО «СеверСтрой»',
  client_id: '7f3a9d8b00000091',
  fetch_limit: 100,
  is_active: true,
  last_sync_at: '2026-12-30T07:18:00Z',
  last_error: null,
  created_at: '2026-12-29T10:00:00Z',
  updated_at: '2026-12-30T07:18:00Z',
};

const OFFLINE = {
  ...CONNECTOR,
  id: 15,
  name: 'ИП Орлова',
  client_id: '91b2aaaaaaa0c',
  fetch_limit: 40,
  is_active: false,
  last_sync_at: null,
  last_error: 'Avito временно ограничил запросы, попробуйте позже',
};

describe('Экран интеграций CRM', () => {
  it('показывает загрузку, затем список без секрета и с полями строки', async () => {
    const fetchMock = mockApi((url) => {
      if (url.endsWith('/api/crm/connectors')) return { status: 200, body: [CONNECTOR, OFFLINE] };
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('crm-integrations-status')).toHaveTextContent(
      'Загружаем интеграции…',
    );
    const list = await screen.findByTestId('crm-integrations-list');
    expect(within(list).getByTestId('connector-row-14')).toHaveTextContent('ООО «СеверСтрой»');
    expect(within(list).getByTestId('connector-row-14')).toHaveTextContent('7f3a9d8b00000091');
    expect(within(list).getByTestId('connector-row-14')).toHaveTextContent(
      'Откликов за запуск: 100',
    );
    expect(within(list).getByTestId('connector-status-14')).toHaveTextContent('Активен');
    expect(within(list).getByTestId('connector-status-15')).toHaveTextContent('Отключён');
    expect(within(list).getByTestId('connector-last-sync-15')).toHaveTextContent(
      'Ещё не запускалась',
    );
    expect(within(list).getByTestId('connector-last-error-15')).toHaveTextContent(
      'Avito временно ограничил запросы, попробуйте позже',
    );
    expect(within(list).queryByTestId('connector-last-error-14')).toBeNull();
    expect(screen.queryByText(/client_secret/i)).toBeNull();
    expect(fetchMock).toHaveBeenCalled();
  });

  it('пустой список предлагает добавить первую интеграцию', async () => {
    const fetchMock = mockApi((url, init) => {
      if (url.endsWith('/api/crm/connectors') && !init?.method)
        return {
          status: 200,
          body:
            fetchMock.mock.calls.filter(
              (call) => String(call[0]).endsWith('/api/crm/connectors') && !call[1]?.method,
            ).length > 1
              ? [{ ...CONNECTOR, id: 21, name: 'Новая компания' }]
              : [],
        };
      if (url.endsWith('/api/crm/connectors') && init?.method === 'POST') {
        return { status: 201, body: { ...CONNECTOR, id: 21, name: 'Новая компания' } };
      }
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    const empty = await screen.findByTestId('crm-integrations-empty');
    expect(empty).toHaveTextContent('Интеграций пока нет');
    await userEvent.click(screen.getByTestId('crm-integrations-add-empty'));
    expect(screen.getByTestId('connector-form')).toBeInTheDocument();
    await userEvent.type(screen.getByTestId('connector-name'), 'Новая компания');
    await userEvent.type(screen.getByTestId('connector-client-id'), 'new-client');
    await userEvent.type(screen.getByTestId('connector-client-secret'), 'new-secret');
    await userEvent.click(screen.getByTestId('connector-save'));
    await waitFor(() => expect(screen.queryByTestId('connector-form')).not.toBeInTheDocument());
    const postCall = fetchMock.mock.calls.find(
      (call) => String(call[0]).endsWith('/api/crm/connectors') && call[1]?.method === 'POST',
    );
    expect(postCall).toBeDefined();
    expect(JSON.parse(String(postCall?.[1]?.body))).toMatchObject({
      name: 'Новая компания',
      client_id: 'new-client',
      client_secret: 'new-secret',
      fetch_limit: 100,
      is_active: true,
    });
    expect(await screen.findByTestId('connector-row-21')).toBeInTheDocument();
  });

  it('форма показывает ошибки валидации и 409 сервера дословно', async () => {
    mockApi((url, init) => {
      if (url.endsWith('/api/crm/connectors') && !init?.method) return { status: 200, body: [] };
      if (url.endsWith('/api/crm/connectors') && init?.method === 'POST') {
        return { status: 409, body: { detail: 'Коннектор с таким Client ID уже добавлен' } };
      }
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId('crm-integrations-empty');
    await userEvent.click(screen.getByTestId('crm-integrations-add-empty'));
    await userEvent.click(screen.getByTestId('connector-save'));
    expect(screen.getByTestId('connector-form-error')).toHaveTextContent(
      'Укажите название компании',
    );
    await userEvent.type(screen.getByTestId('connector-name'), 'Компания');
    await userEvent.type(screen.getByTestId('connector-client-id'), 'dup');
    await userEvent.type(screen.getByTestId('connector-client-secret'), 'secret');
    const limit = screen.getByTestId('connector-fetch-limit');
    await userEvent.clear(limit);
    await userEvent.type(limit, '501');
    await userEvent.click(screen.getByTestId('connector-save'));
    expect(screen.getByTestId('connector-form-error')).toHaveTextContent(
      'Количество откликов за один запуск — от 1 до 500',
    );
    await userEvent.clear(limit);
    await userEvent.type(limit, '50');
    await userEvent.click(screen.getByTestId('connector-save'));
    await waitFor(() =>
      expect(screen.getByTestId('connector-form-error')).toHaveTextContent(
        'Коннектор с таким Client ID уже добавлен',
      ),
    );
    expect(screen.getByTestId('connector-form')).toBeInTheDocument();
  });

  it('правка не показывает сохранённый секрет и не отправляет пустой секрет', async () => {
    const fetchMock = mockApi((url, init) => {
      if (url.endsWith('/api/crm/connectors') && !init?.method)
        return { status: 200, body: [CONNECTOR] };
      if (url.endsWith('/api/crm/connectors/14') && init?.method === 'PATCH')
        return { status: 200, body: { ...CONNECTOR, name: 'ООО «Новое»' } };
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId('connector-row-14');
    await userEvent.click(screen.getByTestId('connector-edit-14'));
    const secret = screen.getByTestId('connector-client-secret');
    expect(secret).toHaveAttribute('type', 'password');
    expect(secret).toHaveValue('');
    expect(screen.getByText('Оставьте пустым, чтобы не менять')).toBeInTheDocument();
    const name = screen.getByTestId('connector-name');
    await userEvent.clear(name);
    await userEvent.type(name, 'ООО «Новое»');
    await userEvent.click(screen.getByTestId('connector-save'));
    await waitFor(() => expect(screen.queryByTestId('connector-form')).not.toBeInTheDocument());
    const patch = fetchMock.mock.calls.find(
      (call) => String(call[0]).endsWith('/api/crm/connectors/14') && call[1]?.method === 'PATCH',
    );
    const body = JSON.parse(String(patch?.[1]?.body));
    expect(body).toMatchObject({ name: 'ООО «Новое»', fetch_limit: 100, is_active: true });
    expect('client_secret' in body).toBe(false);
  });

  it('ошибка перезагрузки списка после сохранения видна, список остаётся', async () => {
    let listCalls = 0;
    mockApi((url, init) => {
      if (url.endsWith('/api/crm/connectors') && !init?.method) {
        listCalls += 1;
        if (listCalls === 2) return { status: 500, body: {} };
        return { status: 200, body: [CONNECTOR] };
      }
      if (url.endsWith('/api/crm/connectors/14') && init?.method === 'PATCH')
        return { status: 200, body: { ...CONNECTOR, name: 'ООО «Новое»' } };
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId('connector-row-14');
    await userEvent.click(screen.getByTestId('connector-edit-14'));
    await userEvent.click(screen.getByTestId('connector-save'));
    await waitFor(() => expect(screen.queryByTestId('connector-form')).not.toBeInTheDocument());
    expect(await screen.findByTestId('crm-integrations-error')).toBeInTheDocument();
    expect(screen.getByTestId('crm-integrations-retry')).toBeInTheDocument();
    expect(screen.getByTestId('connector-row-14')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('crm-integrations-retry'));
    await waitFor(() =>
      expect(screen.queryByTestId('crm-integrations-error')).not.toBeInTheDocument(),
    );
    expect(listCalls).toBe(3);
  });

  it('«Проверить» блокирует кнопку и показывает detail дословно', async () => {
    let resolveTest: ((value: Response) => void) | undefined;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/crm/connectors') && !init?.method) {
        return new Response(JSON.stringify([CONNECTOR]), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.endsWith('/api/crm/connectors/14/test')) {
        return new Promise<Response>((resolve) => {
          resolveTest = resolve;
        });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId('connector-row-14');
    const button = screen.getByTestId('connector-test-14');
    await userEvent.click(button);
    expect(button).toBeDisabled();
    resolveTest?.(
      new Response(
        JSON.stringify({
          ok: true,
          imported: 1,
          card_id: 5,
          detail: 'Отклик сохранён в CRM',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    await waitFor(() => expect(button).toBeEnabled());
    expect(screen.getByTestId('connector-test-result-14')).toHaveTextContent(
      'Отклик сохранён в CRM',
    );
  });

  it('ошибка проверки показывает текст отказа Avito', async () => {
    mockApi((url, init) => {
      if (url.endsWith('/api/crm/connectors') && !init?.method)
        return { status: 200, body: [CONNECTOR] };
      if (url.endsWith('/api/crm/connectors/14/test')) {
        return { status: 422, body: { detail: 'Avito отклонил Client ID или Client Secret' } };
      }
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId('connector-row-14');
    await userEvent.click(screen.getByTestId('connector-test-14'));
    await waitFor(() =>
      expect(screen.getByTestId('connector-test-result-14')).toHaveTextContent(
        'Avito отклонил Client ID или Client Secret',
      ),
    );
  });

  it('«Синхронизировать» показывает сообщение и перечитывает список', async () => {
    let listCalls = 0;
    const fetchMock = mockApi((url, init) => {
      if (url.endsWith('/api/crm/connectors') && !init?.method) {
        listCalls += 1;
        return {
          status: 200,
          body: [
            listCalls > 1 ? { ...CONNECTOR, last_sync_at: '2026-12-30T09:00:00Z' } : CONNECTOR,
          ],
        };
      }
      if (url.endsWith('/api/crm/connectors/14/sync') && init?.method === 'POST')
        return { status: 202, body: { queued: true } };
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId('connector-row-14');
    await userEvent.click(screen.getByTestId('connector-sync-14'));
    expect(await screen.findByText('Синхронизация запущена')).toBeInTheDocument();
    await waitFor(() => expect(listCalls).toBe(2));
    expect(
      fetchMock.mock.calls.some(
        (call) =>
          String(call[0]).endsWith('/api/crm/connectors/14/sync') && call[1]?.method === 'POST',
      ),
    ).toBe(true);
  });

  it('«Синхронизировать» опрашивает список до изменения last_sync_at', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
    try {
      let queued = false;
      let afterQueue = 0;
      let listCalls = 0;
      mockApi((url, init) => {
        if (url.endsWith('/api/crm/connectors') && !init?.method) {
          listCalls += 1;
          if (queued) afterQueue += 1;
          return {
            status: 200,
            body: [
              queued && afterQueue > 1
                ? { ...CONNECTOR, last_sync_at: '2026-12-30T09:00:00Z' }
                : { ...CONNECTOR, last_sync_at: null },
            ],
          };
        }
        if (url.endsWith('/api/crm/connectors/14/sync') && init?.method === 'POST') {
          queued = true;
          return { status: 202, body: { queued: true } };
        }
        return { status: 200, body: {} };
      });
      const user = userEvent.setup();
      render(
        <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
          <Routes>
            <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
          </Routes>
        </MemoryRouter>,
      );
      await screen.findByTestId('connector-row-14');
      expect(screen.getByTestId('connector-last-sync-14')).toHaveTextContent('Ещё не запускалась');
      await user.click(screen.getByTestId('connector-sync-14'));
      expect(await screen.findByText('Синхронизация запущена')).toBeInTheDocument();
      await waitFor(() => expect(listCalls).toBe(2));
      expect(screen.getByTestId('connector-last-sync-14')).toHaveTextContent('Ещё не запускалась');
      await act(async () => {
        vi.advanceTimersByTime(2_000);
      });
      await waitFor(() => expect(listCalls).toBe(3));
      expect(screen.getByTestId('connector-last-sync-14')).not.toHaveTextContent(
        'Ещё не запускалась',
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('опрос после синхронизации останавливается при размонтировании', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
    try {
      let listCalls = 0;
      mockApi((url, init) => {
        if (url.endsWith('/api/crm/connectors') && !init?.method) {
          listCalls += 1;
          return { status: 200, body: [{ ...CONNECTOR, last_sync_at: null }] };
        }
        if (url.endsWith('/api/crm/connectors/14/sync') && init?.method === 'POST')
          return { status: 202, body: { queued: true } };
        return { status: 200, body: {} };
      });
      const user = userEvent.setup();
      const view = render(
        <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
          <Routes>
            <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
          </Routes>
        </MemoryRouter>,
      );
      await screen.findByTestId('connector-row-14');
      await user.click(screen.getByTestId('connector-sync-14'));
      await waitFor(() => expect(listCalls).toBe(2));
      view.unmount();
      await act(async () => {
        vi.advanceTimersByTime(10_000);
      });
      expect(listCalls).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('удаление спрашивает подтверждение и отменяется', async () => {
    const fetchMock = mockApi((url, init) => {
      if (url.endsWith('/api/crm/connectors') && !init?.method)
        return { status: 200, body: [CONNECTOR] };
      if (url.endsWith('/api/crm/connectors/14') && init?.method === 'DELETE')
        return { status: 204 };
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId('connector-row-14');
    await userEvent.click(screen.getByTestId('connector-delete-14'));
    expect(screen.getByTestId('connector-delete-confirm')).toBeInTheDocument();
    expect(screen.getByTestId('connector-delete-cancel')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('connector-delete-cancel'));
    expect(screen.queryByTestId('connector-delete-confirm')).toBeNull();
    await userEvent.click(screen.getByTestId('connector-delete-14'));
    await userEvent.click(screen.getByTestId('connector-delete-confirm'));
    await waitFor(() =>
      expect(screen.queryByTestId('connector-delete-confirm')).not.toBeInTheDocument(),
    );
    expect(
      fetchMock.mock.calls.some(
        (call) =>
          String(call[0]).endsWith('/api/crm/connectors/14') && call[1]?.method === 'DELETE',
      ),
    ).toBe(true);
  });

  it('403 показывает текст сервера без списка и формы', async () => {
    mockApi((url) => {
      if (url.endsWith('/api/crm/connectors')) {
        return {
          status: 403,
          body: { detail: 'Настраивать интеграции могут только владелец и администратор' },
        };
      }
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    const forbidden = await screen.findByTestId('crm-integrations-forbidden');
    expect(forbidden).toHaveTextContent(
      'Настраивать интеграции могут только владелец и администратор',
    );
    expect(screen.queryByTestId('crm-integrations-list')).toBeNull();
    expect(screen.queryByTestId('crm-integrations-add')).toBeNull();
    expect(screen.queryByTestId('connector-form')).toBeNull();
  });

  it('ошибка загрузки показывает «Повторить» и перечитывает список', async () => {
    let attempt = 0;
    mockApi((url) => {
      if (url.endsWith('/api/crm/connectors')) {
        attempt += 1;
        return attempt === 1 ? { status: 500, body: {} } : { status: 200, body: [CONNECTOR] };
      }
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm/integrations']}>
        <Routes>
          <Route path="/cabinet/crm/integrations" element={<CrmIntegrations />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByTestId('crm-integrations-error')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('crm-integrations-retry'));
    expect(await screen.findByTestId('connector-row-14')).toBeInTheDocument();
  });
});

describe('Вход в интеграции из CRM', () => {
  it('кнопки «Интеграции» в шапке нет, вкладка ведёт на /cabinet/crm/integrations', async () => {
    mockApi((url) => {
      if (url.endsWith('/api/crm/settings'))
        return { status: 200, body: { revision: 1, author: 'А', fields: [], tile_field_ids: [] } };
      if (url.endsWith('/api/crm/statuses')) return { status: 200, body: [] };
      if (url.endsWith('/api/crm/connectors')) return { status: 200, body: [CONNECTOR] };
      if (url.endsWith('/api/crm/cards')) return { status: 200, body: [] };
      return { status: 200, body: {} };
    });
    render(
      <MemoryRouter initialEntries={['/cabinet/crm']}>
        <LocationProbe />
        <Routes>
          <Route path="/cabinet/crm" element={<Crm />} />
          <Route path="/cabinet/crm/integrations" element={<Crm />} />
          <Route path="/cabinet/crm/:cardId" element={<Crm />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId('crm-empty');
    expect(screen.queryByTestId('crm-integrations-open')).toBeNull();
    await userEvent.click(screen.getByRole('link', { name: 'Интеграция' }));
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/cabinet/crm/integrations'),
    );
    expect(await screen.findByTestId('crm-integrations-page')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-card-drawer')).toBeNull();
    expect(screen.getByRole('link', { name: 'Интеграция' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });
});
