import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '../../api/client';
import type { Dormitory, DormitorySettings, Resident, SettingsInput } from '../../api/client';
import { defaultTabChoices, mockTableFetch as mockFetch } from '../../test/tableColumns';
import { renderApp } from '../../test/renderApp';
import { currentMonth, todayDate } from '../dashboard/dates';

const DORMITORY: Dormitory = {
  id: 7,
  name: 'Северное',
  client_name: 'Стройкомплект',
  is_archived: false,
  created_at: '2026-10-04T10:00:00Z',
};
const USER = {
  email: 'worker@example.com',
  full_name: 'Иван Иванов',
  created_at: '2026-01-01T00:00:00Z',
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function mockList(items: Dormitory[] = []): void {
  mockFetch((url) => {
    if (url.endsWith('/api/me')) return { status: 200, body: USER };
    if (url.endsWith('/api/dormitories')) return { status: 200, body: items };
    if (url.endsWith('/api/report-templates')) return { status: 200, body: [] };
    if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
    if (url.includes('/api/dormitories/7/hostels?')) return { status: 200, body: { months: [] } };
    if (url.includes('/api/dormitories/7/report?'))
      return {
        status: 200,
        body: { from_date: currentMonth().from, to_date: currentMonth().to, rows: [] },
      };
    return { status: 404, body: { detail: 'Общежитие не найдено' } };
  });
}

async function openDialog(): Promise<ReturnType<typeof userEvent.setup>> {
  const user = userEvent.setup();
  const button = await screen.findByTestId('create-dormitory-button');
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  return user;
}

async function fillDialog(user: ReturnType<typeof userEvent.setup>): Promise<void> {
  await user.type(screen.getByLabelText('Название общежития'), DORMITORY.name);
  await user.type(screen.getByLabelText('Название клиента'), DORMITORY.client_name);
}

describe('общежития', () => {
  it('показывает поимённый состав за прошлый день через обычный фильтр', async () => {
    const past = '2026-01-11';
    const requests: URL[] = [];
    mockFetch((url) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
      const request = new URL(url, 'http://localhost');
      if (request.pathname === '/api/dormitories/7/residents/history') {
        requests.push(request);
        return {
          status: 200,
          body: {
            since: '2026-01-10',
            availability: 'available',
            rows: [{ id: 8, full_name: 'Петров Пётр', personnel_number: '0138', hostel_name: 'А' }],
            total: 1,
            page: 1,
          },
        };
      }
      if (request.pathname === '/api/dormitories/7/residents') {
        requests.push(request);
        return { status: 200, body: { residents: [], hostels: [] } };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/residents');
    await screen.findByRole('button', { name: '+ Добавить строку' });
    async function applyDay(day: string): Promise<void> {
      fireEvent.change(screen.getByTestId('dormitory-period-from'), { target: { value: day } });
      fireEvent.change(screen.getByTestId('dormitory-period-to'), { target: { value: day } });
      await user.click(screen.getByRole('button', { name: 'Применить' }));
    }

    await applyDay(past);
    expect(await screen.findByRole('table', { name: 'Проживающие на дату' })).toHaveTextContent(
      'Петров Пётр',
    );
    expect(screen.getByText('1 чел. · Только просмотр')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '+ Добавить строку' })).not.toBeInTheDocument();
    expect(requests.at(-1)?.searchParams.get('day')).toBe(past);
    expect(requests.at(-1)?.searchParams.get('page')).toBe('1');

    await applyDay(todayDate());
    expect(await screen.findByRole('button', { name: '+ Добавить строку' })).toBeInTheDocument();
    await waitFor(() => expect(requests.at(-1)?.pathname).toBe('/api/dormitories/7/residents'));
    expect(requests.at(-1)?.searchParams.has('from')).toBe(false);
  });

  it('выключает и возвращает добавление строк только в выбранной вкладке', async () => {
    const snapshot: DormitorySettings = {
      revision: 'a'.repeat(64),
      sections: [
        {
          key: 'residents',
          name: 'Проживающие',
          parent_key: null,
          status: 'active',
          has_data: false,
          delete_block_reason: null,
        },
      ],
      tabs: [],
      tables: {},
      rules: [],
    };
    mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/7')) {
        return { status: 200, body: { ...DORMITORY, standard_add_row: snapshot.standard_add_row } };
      }
      if (url.endsWith('/7/settings')) {
        if (init?.method === 'PUT') {
          const input = JSON.parse(String(init.body)) as SettingsInput;
          expect(input.standard_add_row).toEqual({
            residents: !(snapshot.standard_add_row?.residents ?? true),
          });
          snapshot.standard_add_row = input.standard_add_row;
        }
        return { status: 200, body: snapshot };
      }
      if (url.includes('/7/residents?'))
        return { status: 200, body: { residents: [], hostels: [] } };
      if (url.includes('/7/inflow?')) return { status: 200, body: { rows: [], total: 0, page: 1 } };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/residents');

    async function toggleAddRow(enabled: boolean): Promise<void> {
      await user.click(screen.getByRole('button', { name: 'Настроить' }));
      const settings = within(screen.getByRole('dialog', { name: 'Настройки общежития' }));
      const checkbox = await settings.findByRole('checkbox', { name: 'Добавить строку' });
      expect(checkbox).toHaveProperty('checked', enabled);
      await user.click(checkbox);
      await user.click(settings.getByRole('button', { name: 'Сохранить изменения' }));
      await settings.findByText('Изменения сохранены');
      await user.click(settings.getByRole('button', { name: 'Закрыть' }));
    }

    const addRow = { name: '+ Добавить строку' };
    expect(await screen.findByRole('button', addRow)).toBeInTheDocument();
    await toggleAddRow(true);
    expect(screen.queryByRole('button', addRow)).not.toBeInTheDocument();
    await user.click(screen.getByTestId('dormitory-tab-movement'));
    expect(await screen.findByRole('button', addRow)).toBeInTheDocument();
    await user.click(screen.getByTestId('dormitory-tab-residents'));
    expect(screen.queryByRole('button', addRow)).not.toBeInTheDocument();
    await toggleAddRow(false);
    expect(await screen.findByRole('button', addRow)).toBeInTheDocument();
  });

  it('включает очистку уже созданного списка проживающих отдельно от других вкладок', async () => {
    const snapshot: DormitorySettings = {
      revision: 'a'.repeat(64),
      sections: [
        {
          key: 'residents',
          name: 'Проживающие',
          parent_key: null,
          status: 'active',
          has_data: true,
          delete_block_reason: 'Есть записи',
        },
      ],
      tabs: [],
      tables: {},
      rules: [],
    };
    const resident: Resident = {
      id: 3,
      full_name: 'Иванов Иван',
      gender: null,
      personnel_number: null,
      hostel_id: null,
      hostel_name: null,
      shift_start: null,
      shift_end: null,
      shift_count: null,
      phone: null,
      medical_book: null,
      notes: null,
    };
    let residents = [resident];
    const fetchMock = mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
      if (url.endsWith('/7/settings')) {
        if (init?.method === 'PUT') {
          const input = JSON.parse(String(init.body)) as SettingsInput;
          expect(input.standard_clear_list).toEqual({ residents: true });
          return {
            status: 200,
            body: { ...snapshot, standard_clear_list: input.standard_clear_list },
          };
        }
        return { status: 200, body: snapshot };
      }
      if (url.includes('/7/residents?')) return { status: 200, body: { residents, hostels: [] } };
      if (url.includes('/7/inflow?')) return { status: 200, body: { rows: [], total: 0, page: 1 } };
      if (url.endsWith('/7/sections/residents/clear') && init?.method === 'POST') {
        residents = [];
        return { status: 204 };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/residents');
    await screen.findByTestId('resident-3');
    expect(screen.queryByRole('button', { name: 'Очистить список' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Настроить' }));
    const settings = screen.getByRole('dialog', { name: 'Настройки общежития' });
    await user.click(await within(settings).findByRole('checkbox', { name: 'Очистить список' }));
    await user.click(within(settings).getByRole('button', { name: 'Сохранить изменения' }));
    await within(settings).findByText('Изменения сохранены');
    await user.click(within(settings).getByRole('button', { name: 'Закрыть' }));
    const clear = screen.getByRole('button', { name: 'Очистить список' });
    await user.click(clear);
    const confirmation = screen.getByRole('dialog', { name: 'Очистить список «Проживающие»?' });
    await user.click(within(confirmation).getByRole('button', { name: 'Отмена' }));
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/residents/clear'))).toBe(
      false,
    );
    await user.click(clear);
    await user.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Удалить строки' }),
    );
    await screen.findByText(/Здесь пока нет проживающих/);
    await user.click(screen.getByTestId('dormitory-tab-movement'));
    await screen.findByRole('heading', { name: 'Приток' });
    expect(screen.queryByRole('button', { name: 'Очистить список' })).not.toBeInTheDocument();
  });

  it('создаёт карточку с клиентом перед названием, открывает разделы общежития и возвращает в список', async () => {
    let items: Dormitory[] = [];
    const fetchMock = mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories') && init?.method === 'POST') {
        expect(JSON.parse(String(init.body))).toEqual({
          name: DORMITORY.name,
          client_name: DORMITORY.client_name,
          tabs: defaultTabChoices,
        });
        items = [DORMITORY];
        return { status: 201, body: DORMITORY };
      }
      if (url.endsWith('/api/dormitories')) return { status: 200, body: items };
      if (url.endsWith('/api/report-templates')) return { status: 200, body: [] };
      if (url.includes('/api/dormitories/7/report?'))
        return {
          status: 200,
          body: { from_date: currentMonth().from, to_date: currentMonth().to, rows: [] },
        };
      return { status: 200, body: DORMITORY };
    });
    renderApp('/cabinet/dormitories');
    const user = await openDialog();
    expect(screen.getByLabelText('Название общежития')).toHaveFocus();
    await fillDialog(user);
    await user.click(screen.getByTestId('create-dormitory-submit'));
    const card = await screen.findByTestId('dormitory-card-7');
    expect(within(card).getByRole('link').textContent).toBe(
      `${DORMITORY.client_name}${DORMITORY.name}`,
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(document.body.style.overflow).not.toBe('hidden');
    await user.click(within(card).getByRole('link'));
    const details = await screen.findByTestId('dormitory-details-page');
    await waitFor(() => expect(within(details).queryByRole('status')).not.toBeInTheDocument());
    expect(within(details).getByText('Клиент: Стройкомплект')).toBeInTheDocument();
    expect(
      within(details).getByRole('heading', { name: 'Общежитие «Северное»' }),
    ).toBeInTheDocument();
    expect(
      within(details).getByRole('navigation', { name: 'Разделы общежития' }),
    ).toBeInTheDocument();
    expect(within(details).getByTestId('dormitory-tab-report')).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByTestId('workspace-nav-dormitories')).toHaveAttribute('aria-current', 'page');
    await user.click(screen.getByTestId('dormitory-back'));
    expect(await screen.findByTestId('dormitory-card-7')).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1);
  });

  it('проверяет обязательные поля до отправки и закрывается по Escape с возвратом фокуса', async () => {
    mockList();
    const create = vi.spyOn(api, 'createDormitory');
    renderApp('/cabinet/dormitories');
    const user = await openDialog();
    await user.click(screen.getByTestId('create-dormitory-submit'));
    expect(screen.getAllByRole('alert')).toHaveLength(2);
    expect(screen.getByLabelText('Название общежития')).toHaveFocus();
    expect(create).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText('Название общежития'), 'Несохранённое');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await user.keyboard('{Escape}');
    expect(screen.getByLabelText('Название общежития')).toHaveValue('Несохранённое');
    confirm.mockReturnValue(true);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByTestId('create-dormitory-button')).toHaveFocus();
    expect(document.body.style.overflow).not.toBe('hidden');
    await user.click(screen.getByTestId('create-dormitory-button'));
    expect(screen.getByLabelText('Название общежития')).toHaveValue('');
  });

  it('не теряет введённые данные при ошибке и позволяет повторить сохранение', async () => {
    mockList();
    const create = vi
      .spyOn(api, 'createDormitory')
      .mockRejectedValueOnce(new Error('Offline'))
      .mockResolvedValueOnce(DORMITORY);
    renderApp('/cabinet/dormitories');
    const user = await openDialog();
    await fillDialog(user);
    await user.click(screen.getByTestId('create-dormitory-submit'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось создать общежитие');
    expect(screen.getByLabelText('Название общежития')).toHaveValue(DORMITORY.name);
    expect(screen.getByLabelText('Название клиента')).toHaveValue(DORMITORY.client_name);
    await user.click(screen.getByTestId('create-dormitory-submit'));
    expect(await screen.findByTestId('dormitory-card-7')).toBeInTheDocument();
    expect(create).toHaveBeenCalledTimes(2);
  });

  it('блокирует повторную отправку и закрытие, пока сохраняется общежитие', async () => {
    mockList();
    let resolve!: (value: Dormitory) => void;
    const create = vi.spyOn(api, 'createDormitory').mockImplementation(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    renderApp('/cabinet/dormitories');
    const user = await openDialog();
    await fillDialog(user);
    const form = screen.getByTestId('create-dormitory-submit').closest('form')!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(create).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('create-dormitory-submit')).toBeDisabled();
    expect(screen.getByTestId('create-dormitory-modal-close')).toBeDisabled();
    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    resolve(DORMITORY);
    expect(await screen.findByTestId('dormitory-card-7')).toBeInTheDocument();
  });

  it('восстанавливает сохранённые карточки при открытии списка и даёт повторить загрузку', async () => {
    mockList();
    vi.spyOn(api, 'dormitories')
      .mockRejectedValueOnce(new Error('Offline'))
      .mockResolvedValueOnce([DORMITORY]);
    renderApp('/cabinet/dormitories');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Не удалось загрузить список');
    // Кнопка внутри блока ошибки: в панели кабинета с #124 есть своя «Повторить»
    // для карточки тарифа, и поиск по всей странице нашёл бы обе.
    fireEvent.click(within(alert).getByRole('button', { name: 'Повторить' }));
    expect(await screen.findByTestId('dormitory-card-7')).toBeInTheDocument();
  });

  it('открывает общежитие по прямой ссылке', async () => {
    mockList([DORMITORY]);
    renderApp('/cabinet/dormitories/7');
    const details = await screen.findByTestId('dormitory-details-page');
    await waitFor(() => expect(within(details).queryByRole('status')).not.toBeInTheDocument());
    expect(within(details).getByTestId('dormitory-tab-report')).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(details).getByRole('heading', { name: 'Общий отчёт' })).toBeInTheDocument();
  });

  it('сохраняет шаблон, выбирает его для нового общежития и удаляет из списка', async () => {
    const newDormitory: Dormitory = { ...DORMITORY, id: 8, name: 'Восточное' };
    let templates: Array<{ id: number; name: string; row_count: number; created_at: string }> = [];
    let dormitories = [DORMITORY];
    const fetchMock = mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/report-templates') && init?.method === 'POST') {
        expect(JSON.parse(String(init.body))).toEqual({ name: 'Стандарт', dormitory_id: 7 });
        templates = [{ id: 4, name: 'Стандарт', row_count: 1, created_at: '2026-10-05T10:00:00Z' }];
        return { status: 201, body: templates[0] };
      }
      if (url.endsWith('/api/report-templates/4') && init?.method === 'DELETE') {
        templates = [];
        return { status: 204 };
      }
      if (url.endsWith('/api/report-templates')) return { status: 200, body: templates };
      if (url.endsWith('/api/dormitories') && init?.method === 'POST') {
        expect(JSON.parse(String(init.body))).toEqual({
          name: 'Восточное',
          client_name: 'Стройкомплект',
          template_id: 4,
          tabs: defaultTabChoices,
        });
        dormitories = [newDormitory, DORMITORY];
        return { status: 201, body: newDormitory };
      }
      if (url.endsWith('/api/dormitories')) return { status: 200, body: dormitories };
      if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
      if (url.includes('/api/dormitories/7/report?'))
        return {
          status: 200,
          body: {
            from_date: currentMonth().from,
            to_date: currentMonth().to,
            rows: [
              {
                id: 1,
                name: 'Проживающие',
                position: 1,
                formula: null,
                values: { [currentMonth().from]: '17' },
                errors: {},
              },
            ],
          },
        };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/report');
    await user.click(await screen.findByTestId('report-save-template'));
    await user.type(screen.getByTestId('report-template-name'), 'Стандарт');
    await user.click(screen.getByRole('button', { name: 'Сохранить шаблон' }));
    expect(await screen.findByText(/Шаблон «Стандарт» сохранён/)).toBeInTheDocument();
    await user.click(screen.getByTestId('dormitory-back'));
    expect(
      await screen.findByRole('button', { name: 'Удалить шаблон Стандарт' }),
    ).toBeInTheDocument();
    await openDialog();
    await user.type(screen.getByLabelText('Название общежития'), 'Восточное');
    await user.type(screen.getByLabelText('Название клиента'), 'Стройкомплект');
    await waitFor(() => expect(screen.getByTestId('dormitory-template')).toBeEnabled());
    await user.selectOptions(screen.getByTestId('dormitory-template'), '4');
    await user.click(screen.getByTestId('create-dormitory-submit'));
    expect(await screen.findByTestId('dormitory-card-8')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Удалить шаблон Стандарт' }));
    await user.click(screen.getByRole('button', { name: 'Подтвердить удаление шаблона Стандарт' }));
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: 'Удалить шаблон Стандарт' }),
      ).not.toBeInTheDocument(),
    );
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url).endsWith('/api/report-templates/4') && init?.method === 'DELETE',
      ),
    ).toBe(true);
  });

  it('открывает шаблон для просмотра строк и формул без изменения или удаления', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories')) return { status: 200, body: [] };
      if (url.endsWith('/api/report-templates'))
        return {
          status: 200,
          body: [{ id: 4, name: 'Стандарт', row_count: 2, created_at: '2026-10-05T10:00:00Z' }],
        };
      if (url.endsWith('/api/report-templates/4') && !init?.method)
        return {
          status: 200,
          body: {
            id: 4,
            name: 'Стандарт',
            row_count: 2,
            created_at: '2026-10-05T10:00:00Z',
            rows: [
              { name: 'Выход', position: 1, formula: null },
              { name: 'Выход Итого', position: 2, formula: '=[Выход]' },
            ],
          },
        };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories');
    await user.click(await screen.findByRole('button', { name: 'Посмотреть шаблон Стандарт' }));
    const dialog = await screen.findByRole('dialog', { name: 'Шаблон «Стандарт»' });
    expect(await within(dialog).findByText('Выход Итого')).toBeInTheDocument();
    expect(within(dialog).getByText('=[Выход]')).toBeInTheDocument();
    expect(within(dialog).getByText('Вручную')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Закрыть' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url).endsWith('/api/report-templates/4') && init?.method === 'DELETE',
      ),
    ).toBe(false);
  });

  it('без права структуры отчёта прячет добавление строки, но оставляет ячейки', async () => {
    const day = currentMonth().from;
    const row = {
      id: 1,
      name: 'Своя строка',
      position: 1,
      formula: null,
      values: {},
      errors: {},
    };
    mockFetch((url) => {
      if (url.endsWith('/api/me'))
        return {
          status: 200,
          body: {
            ...USER,
            permissions: {
              import_enabled: true,
              export_enabled: false,
              report_structure_enabled: false,
            },
          },
        };
      if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
      if (url.includes('/api/dormitories/7/report?'))
        return {
          status: 200,
          body: {
            from_date: currentMonth().from,
            to_date: currentMonth().to,
            rows: [row],
            outline: [row],
          },
        };
      return { status: 404, body: {} };
    });
    renderApp('/cabinet/dormitories/7/report');
    expect(await screen.findByText('Своя строка')).toBeInTheDocument();
    expect(screen.queryByTestId('report-add-row')).not.toBeInTheDocument();
    expect(screen.getByTestId(`report-cell-1-${day}`)).toBeEnabled();
  });

  it('создаёт строку отчёта и автоматически сохраняет ячейку за выбранную дату', async () => {
    const day = currentMonth().from;
    let rows: Array<{
      id: number;
      name: string;
      position: number;
      formula: string | null;
      values: Record<string, string>;
      errors: Record<string, string>;
    }> = [];
    const fetchMock = mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
      if (url.includes('/api/dormitories/7/report?'))
        return {
          status: 200,
          body: { from_date: currentMonth().from, to_date: currentMonth().to, rows },
        };
      if (url.endsWith('/api/dormitories/7/report/rows') && init?.method === 'POST') {
        const data = JSON.parse(String(init.body)) as { name: string; formula: string | null };
        rows = [
          { id: 1, name: data.name, position: 1, formula: data.formula, values: {}, errors: {} },
        ];
        return { status: 201, body: rows[0] };
      }
      if (url.endsWith(`/api/dormitories/7/report/rows/1/cells/${day}`) && init?.method === 'PUT') {
        const data = JSON.parse(String(init.body)) as { value: string };
        rows = [{ ...rows[0], values: { [day]: data.value } }];
        return { status: 204 };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/report');
    await screen.findByText('Пока нет строк отчёта');
    await user.click(screen.getByTestId('report-add-row'));
    await user.type(screen.getByTestId('report-row-name'), 'Проживающие');
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));
    const cell = await screen.findByTestId(`report-cell-1-${day}`);
    await user.type(cell, '17');
    fireEvent.blur(cell);
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) =>
            String(url).endsWith(`/report/rows/1/cells/${day}`) && init?.method === 'PUT',
        ),
      ).toBe(true),
    );
    await waitFor(() => expect(cell).toHaveValue('17'));
    expect(rows[0].values[day]).toBe('17');
    expect(screen.queryByTitle('Сохранено')).not.toBeInTheDocument();
  });

  it('сохраняет вставленный диапазон одним запросом и пропускает формульные строки', async () => {
    const { from, to } = currentMonth();
    const second = `${from.slice(0, 7)}-02`;
    const changes = [
      { row_id: 1, report_date: from, value: '10' },
      { row_id: 1, report_date: second, value: '1234,5' },
      { row_id: 3, report_date: from, value: '30' },
      { row_id: 3, report_date: second, value: '' },
    ];
    let rows = [
      { id: 1, name: 'Выход', position: 1, formula: null, values: {}, errors: {} },
      { id: 2, name: 'Удвоено', position: 2, formula: '=[Выход]*2', values: {}, errors: {} },
      { id: 3, name: 'Отток', position: 3, formula: null, values: { [second]: '7' }, errors: {} },
    ];
    const save = vi.fn();
    mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
      if (url.includes('/api/dormitories/7/report?'))
        return { status: 200, body: { from_date: from, to_date: to, rows } };
      if (url.endsWith('/api/dormitories/7/report/cells') && init?.method === 'PUT') {
        save(JSON.parse(String(init.body)));
        rows = [
          { ...rows[0], values: { [from]: '10', [second]: '1234,5' } },
          { ...rows[1], values: { [from]: '20', [second]: '2469' } },
          { ...rows[2], values: { [from]: '30' } },
        ];
        return { status: 204 };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/report');
    await user.click(await screen.findByTestId(`report-cell-1-${from}`));
    await user.paste('10\t1\u00a0234,5\r\n99\t99\r\n30\t\r\n');
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledWith({ cells: changes });
    await waitFor(() => expect(screen.getByTestId(`report-cell-3-${second}`)).toHaveValue(''));
    expect(screen.getByTestId(`report-cell-3-${from}`)).toHaveValue('30');
    const decimal = screen.getByTestId(`report-cell-1-${second}`);
    expect(decimal).toHaveValue('1235');
    await user.click(decimal);
    expect(decimal).toHaveValue('1234,5');
    expect(screen.getByText('Вставлено ячеек: 4. Пропущено: 2.')).toBeInTheDocument();
  });

  it('меняет порядок строк отчёта', async () => {
    let rows = [
      { id: 1, name: 'Первая', position: 1, formula: null, values: {}, errors: {} },
      { id: 2, name: 'Вторая', position: 2, formula: null, values: {}, errors: {} },
    ];
    const fetchMock = mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
      if (url.includes('/api/dormitories/7/report?'))
        return {
          status: 200,
          body: { from_date: currentMonth().from, to_date: currentMonth().to, rows },
        };
      if (url.endsWith('/api/dormitories/7/report/rows/2/move') && init?.method === 'PATCH') {
        expect(JSON.parse(String(init.body))).toEqual({ direction: 'up' });
        rows = [rows[1], rows[0]];
        return { status: 200, body: rows[0] };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/report');
    await screen.findByRole('button', { name: 'Переместить строку Вторая вверх' });
    await user.click(screen.getByRole('button', { name: 'Переместить строку Вторая вверх' }));
    await waitFor(() =>
      expect(screen.getAllByRole('rowheader').map((header) => header.textContent)).toEqual([
        'Вторая↑↓',
        'Первая↑↓',
      ]),
    );
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) => String(url).endsWith('/rows/2/move') && init?.method === 'PATCH',
      ),
    ).toBe(true);
  });

  it('переименовывает основную строку и показывает привязку к её блоку', async () => {
    let formula = '=0';
    let name = 'Выход Итого';
    const fetchMock = mockFetch((url, init) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories/7')) return { status: 200, body: DORMITORY };
      if (url.includes('/api/dormitories/7/report?'))
        return {
          status: 200,
          body: {
            from_date: currentMonth().from,
            to_date: currentMonth().to,
            rows: [
              {
                id: 1,
                name,
                metric_key: 'attendance',
                metric_block_name: 'Смены',
                position: 1,
                formula,
                values: { [currentMonth().from]: '0' },
                errors: {},
              },
            ],
          },
        };
      if (url.endsWith('/api/dormitories/7/report/rows/1') && init?.method === 'PATCH') {
        const data = JSON.parse(String(init.body)) as { name: string; formula: string };
        expect(data).toEqual({ name: 'Выход на смену', formula: '=2' });
        name = data.name;
        formula = data.formula;
        return {
          status: 200,
          body: { id: 1, name: data.name, position: 1, formula, values: {}, errors: {} },
        };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/report');
    await user.click(await screen.findByTestId('report-edit-row-1'));
    expect(screen.getByText(/определяет значения блока «Смены»/)).toBeInTheDocument();
    expect(screen.getByTestId('report-row-name')).toBeEnabled();
    expect(screen.getByRole('radio', { name: 'Вручную по дням' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Удалить строку' })).not.toBeInTheDocument();
    await user.clear(screen.getByTestId('report-row-name'));
    await user.type(screen.getByTestId('report-row-name'), 'Выход на смену');
    await user.clear(screen.getByTestId('report-row-formula'));
    await user.type(screen.getByTestId('report-row-formula'), '=2');
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) => String(url).endsWith('/report/rows/1') && init?.method === 'PATCH',
        ),
      ).toBe(true),
    );
    expect(
      await screen.findByRole('button', { name: 'Настроить строку Выход на смену' }),
    ).toHaveTextContent('ƒ·');
  });

  it('переключает основные и вложенные разделы по прямым ссылкам без повторной загрузки общежития', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.endsWith('/api/me')) return { status: 200, body: USER };
      if (url.endsWith('/api/dormitories/7'))
        return {
          status: 200,
          body: {
            ...DORMITORY,
            period_filters: {
              residents: {
                source: 'column',
                column_id: 42,
                column_name: 'Начало вахты',
                include_undated: false,
              },
            },
          },
        };
      if (url.includes('/api/dormitories/7/payments/')) return { status: 200, body: [] };
      if (url.includes('/api/dormitories/7/residents?'))
        return { status: 200, body: { residents: [], hostels: [] } };
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7/movement/outflow');
    const details = await screen.findByTestId('dormitory-details-page');
    expect(await within(details).findByRole('heading', { name: 'Отток' })).toBeInTheDocument();
    expect(within(details).getByTestId('dormitory-tab-movement')).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(details).getByTestId('dormitory-subtab-outflow')).toHaveAttribute(
      'aria-current',
      'page',
    );
    await user.click(within(details).getByTestId('dormitory-tab-payments'));
    expect(within(details).getByRole('heading', { name: 'На аванс' })).toBeInTheDocument();
    expect(
      within(details).queryByRole('form', { name: 'Период общежития' }),
    ).not.toBeInTheDocument();
    await user.click(within(details).getByTestId('dormitory-subtab-settlement'));
    expect(within(details).getByRole('form', { name: 'Период общежития' })).toBeInTheDocument();
    fireEvent.change(within(details).getByTestId('dormitory-period-from'), {
      target: { value: '2026-09-01' },
    });
    fireEvent.change(within(details).getByTestId('dormitory-period-to'), {
      target: { value: '2026-09-30' },
    });
    await user.click(within(details).getByRole('button', { name: 'Применить' }));
    expect(within(details).getByRole('heading', { name: 'На расчёт' })).toBeInTheDocument();
    expect(within(details).getByRole('form', { name: 'Период общежития' })).toBeInTheDocument();
    expect(within(details).getByTestId('dormitory-period-from')).toHaveValue('2026-09-01');
    expect(within(details).getByTestId('dormitory-period-to')).toHaveValue('2026-09-30');
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) =>
          url.includes('/payments/settlement?from=2026-09-01&to=2026-09-30'),
        ),
      ).toBe(true),
    );
    await user.click(within(details).getByTestId('dormitory-tab-payments'));
    expect(within(details).getByRole('heading', { name: 'На аванс' })).toBeInTheDocument();
    expect(
      within(details).queryByRole('form', { name: 'Период общежития' }),
    ).not.toBeInTheDocument();
    await user.click(within(details).getByTestId('dormitory-subtab-advance'));
    expect(
      within(details).queryByRole('form', { name: 'Период общежития' }),
    ).not.toBeInTheDocument();
    await user.click(within(details).getByTestId('dormitory-tab-archive'));
    expect(within(details).getByRole('heading', { name: 'Архив' })).toBeInTheDocument();
    expect(within(details).getByTestId('dormitory-period-from')).toHaveValue('2026-09-01');
    expect(within(details).getByTestId('dormitory-period-to')).toHaveValue('2026-09-30');
    expect(
      within(details).queryByRole('navigation', { name: 'Разделы: Выплаты' }),
    ).not.toBeInTheDocument();
    await user.click(within(details).getByTestId('dormitory-tab-residents'));
    expect(within(details).getByText('Период по полю «Начало вахты»')).toBeInTheDocument();
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url]) =>
            url.includes('/residents?month=') && url.includes('from=2026-09-01&to=2026-09-30'),
        ),
      ).toBe(true),
    );
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/api/dormitories/7'))).toHaveLength(
      1,
    );
  });

  it('показывает текущий месяц по умолчанию и сохраняет выбранный период при смене вкладки', async () => {
    mockList([DORMITORY]);
    const user = userEvent.setup();
    renderApp('/cabinet/dormitories/7');
    const details = await screen.findByTestId('dormitory-details-page');
    await within(details).findByRole('heading', { name: 'Общежитие «Северное»' });
    const from = within(details).getByTestId('dormitory-period-from');
    const to = within(details).getByTestId('dormitory-period-to');
    expect(from).toHaveValue(currentMonth().from);
    expect(to).toHaveValue(currentMonth().to);

    fireEvent.change(from, { target: { value: '2026-09-20' } });
    fireEvent.change(to, { target: { value: '2026-09-10' } });
    await user.click(within(details).getByRole('button', { name: 'Применить' }));
    expect(within(details).getByRole('alert')).toHaveTextContent('Дата «От» должна быть не позже');

    fireEvent.change(to, { target: { value: '2026-09-30' } });
    await user.click(within(details).getByRole('button', { name: 'Применить' }));
    expect(within(details).queryByRole('alert')).not.toBeInTheDocument();
    expect(within(details).getByTestId('dormitory-period-applied')).toHaveTextContent(
      '20.09.2026 — 30.09.2026',
    );
    await user.click(within(details).getByTestId('dormitory-tab-places'));
    expect(
      within(details).queryByRole('form', { name: 'Период общежития' }),
    ).not.toBeInTheDocument();
    expect(within(details).getByLabelText('Месяц и год')).toHaveValue(
      currentMonth().from.slice(0, 7),
    );
    fireEvent.change(within(details).getByLabelText('Месяц и год'), {
      target: { value: '2025-02' },
    });
    expect(within(details).getByLabelText('Месяц и год')).toHaveValue('2025-02');
    await user.click(within(details).getByTestId('dormitory-tab-report'));
    expect(within(details).getByTestId('dormitory-period-applied')).toHaveTextContent(
      '20.09.2026 — 30.09.2026',
    );
    await user.click(within(details).getByRole('button', { name: 'Текущий месяц' }));
    expect(within(details).getByTestId('dormitory-period-from')).toHaveValue(currentMonth().from);
    expect(within(details).getByTestId('dormitory-period-to')).toHaveValue(currentMonth().to);
  });

  it('показывает отсутствие общежития и оставляет рабочую кнопку назад', async () => {
    mockList();
    renderApp('/cabinet/dormitories/999');
    expect(await screen.findByTestId('dormitory-missing')).toHaveTextContent(
      'Общежитие не найдено',
    );
    expect(screen.getByTestId('dormitory-back')).toHaveAttribute('href', '/cabinet/dormitories');
    // Чужое общежитие приходит тем же 404, что и несуществующее: ни заголовка, ни вкладок,
    // ни раздела на странице нет, поэтому по интерфейсу чужое не отличить от отсутствующего.
    expect(screen.queryByTestId('dormitory-details-heading')).not.toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Разделы общежития' })).not.toBeInTheDocument();
  });

  it('показывает «Общежитие не найдено» и по прямой ссылке на раздел чужого общежития', async () => {
    mockList([DORMITORY]);
    renderApp('/cabinet/dormitories/999/residents');
    expect(await screen.findByTestId('dormitory-missing')).toHaveTextContent(
      'Общежитие не найдено',
    );
    expect(screen.queryByTestId('dormitory-tab-report')).not.toBeInTheDocument();
    expect(screen.getByTestId('dormitory-back')).toHaveAttribute('href', '/cabinet/dormitories');
  });
});
