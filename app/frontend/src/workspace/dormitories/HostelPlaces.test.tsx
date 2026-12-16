import { useState } from 'react';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockFetch } from '../../test/mockFetch';
import { renderWithExchangePermissions as render } from '../../test/renderWithExchangePermissions';
import { HostelPlaces } from './HostelPlaces';

afterEach(() => vi.unstubAllGlobals());

describe('Размещение персонала', () => {
  it('показывает свободные места только для чтения и обновляет расчёт после изменения исходной ячейки', async () => {
    let saves = 0;
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/api/dormitories/7/hostels?') && !init?.method) {
        const snapshots = [
          { paid: 10, free: 4.25, total: 9.25 },
          { paid: 12, free: 6, total: 11 },
          { paid: undefined, free: -6, total: -1 },
        ];
        const current = snapshots[saves];
        return {
          status: 200,
          body: {
            months: [
              {
                month: '2025-10-01',
                days: ['2025-10-01'],
                hostels: [
                  {
                    id: 9,
                    name: 'Хостел',
                    values: {
                      residents_m: { '2025-10-01': 6 },
                      residents_f: { '2025-10-01': 3 },
                      paid_m: current.paid === undefined ? {} : { '2025-10-01': current.paid },
                      paid_f: { '2025-10-01': 8 },
                      free_m: { '2025-10-01': current.free },
                      free_f: { '2025-10-01': 5 },
                      free_total: { '2025-10-01': current.total },
                    },
                  },
                ],
              },
            ],
          },
        };
      }
      if (url.endsWith('/hostels/9/cells/2025-10-01/paid_m') && init?.method === 'PUT') {
        expect(JSON.parse(String(init.body))).toEqual({ value: saves === 0 ? 12 : null });
        saves += 1;
        return { status: 204 };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    render(<HostelPlaces dormitoryId="7" month="2025-10" onMonthChange={vi.fn()} />);
    const hostel = await screen.findByTestId('hostel-9-2025-10-01');
    const men = within(hostel).getByRole('row', { name: /Свободных мест М/ });
    const women = within(hostel).getByRole('row', { name: /Свободных мест Ж/ });
    const total = within(hostel).getAllByRole('row', { name: /Итого М\+Ж/ })[1];
    expect(within(men).queryByRole('textbox')).not.toBeInTheDocument();
    expect(within(women).queryByRole('textbox')).not.toBeInTheDocument();
    expect(within(men).getByRole('status')).toHaveTextContent('4');
    expect(within(men).getByRole('status').closest('td')).toHaveAttribute(
      'data-sort-value',
      '4.25',
    );
    expect(within(women).getByRole('status')).toHaveTextContent('5');
    expect(within(total).getByRole('status')).toHaveTextContent('9');
    expect(within(men).getByRole('status')).toHaveAttribute(
      'title',
      'Оплачено мест М − Проживает М',
    );

    const paid = within(hostel).getByRole('textbox', {
      name: 'Хостел, Оплачено мест М, 01.10.2025',
    });
    await user.clear(paid);
    await user.type(paid, '12');
    await user.tab();
    await waitFor(() => expect(within(men).getByRole('status')).toHaveTextContent('6'));
    expect(within(total).getByRole('status')).toHaveTextContent('11');
    expect(within(women).getByRole('status')).toHaveTextContent('5');

    await user.clear(paid);
    await user.tab();
    await waitFor(() => expect(within(men).getByRole('status')).toHaveTextContent('-6'));
    expect(within(total).getByRole('status')).toHaveTextContent('-1');
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PUT')).toHaveLength(2);
  });

  it('показывает весь месяц, включая високосный февраль и переход на новый год', async () => {
    const fetchMock = mockFetch((url) => {
      const query = new URL(url, 'http://localhost').searchParams;
      const from = query.get('from')!;
      const to = query.get('to')!;
      const days: string[] = [];
      for (
        let day = from;
        day <= to;
        day = new Date(Date.parse(`${day}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10)
      ) {
        days.push(day);
      }
      return {
        status: 200,
        body: { months: [{ month: from, days, hostels: [{ id: 1, name: 'Хостел', values: {} }] }] },
      };
    });
    function Example(): JSX.Element {
      const [month, setMonth] = useState('2025-12');
      return <HostelPlaces dormitoryId="7" month={month} onMonthChange={setMonth} />;
    }
    const user = userEvent.setup();
    render(<Example />);
    await screen.findByTestId('hostel-1-2025-12-01');
    expect(
      within(screen.getByTestId('hostel-1-2025-12-01')).getAllByRole('columnheader'),
    ).toHaveLength(32);
    await user.click(screen.getByRole('button', { name: 'Следующий месяц' }));
    await screen.findByTestId('hostel-1-2026-01-01');
    expect(screen.getByLabelText('Месяц и год')).toHaveValue('2026-01');
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('from=2026-01-01&to=2026-01-31')),
    ).toBe(true);
    fireEvent.change(screen.getByLabelText('Месяц и год'), { target: { value: '2024-02' } });
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes('from=2024-02-01&to=2024-02-29')),
      ).toBe(true),
    );
    await screen.findByTestId('hostel-1-2024-02-01');
    expect(
      within(screen.getByTestId('hostel-1-2024-02-01')).getAllByRole('columnheader'),
    ).toHaveLength(30);
  });

  it('открывает импорт из строки хостела и не держит шаблон в шапке месяца', async () => {
    mockFetch((url) => {
      const query = new URL(url, 'http://localhost').searchParams;
      const from = query.get('from')!;
      const to = query.get('to')!;
      const days: string[] = [];
      for (
        let day = from;
        day <= to;
        day = new Date(Date.parse(`${day}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10)
      ) {
        days.push(day);
      }
      return {
        status: 200,
        body: { months: [{ month: from, days, hostels: [{ id: 1, name: 'Хостел', values: {} }] }] },
      };
    });
    const user = userEvent.setup();
    function Example(): JSX.Element {
      const [month, setMonth] = useState('2025-10');
      return <HostelPlaces dormitoryId="7" month={month} onMonthChange={setMonth} />;
    }
    render(<Example />);
    const hostel = await screen.findByTestId('hostel-1-2025-10-01');

    // Шаблон больше не скачивается с шапки месяца: единственная дверь к импорту —
    // кнопка в строке хостела, рядом с «Убрать».
    expect(screen.queryByTestId('places-template-download')).not.toBeInTheDocument();
    const heading = within(hostel).getByRole('heading', {
      level: 4,
      name: 'Хостел',
    }).parentElement!;
    const actions = within(heading).getAllByRole('button');
    expect(actions.map((button) => button.textContent)).toEqual(['Импорт из Excel', 'Убрать']);

    await user.click(screen.getByTestId('places-import-open-1'));
    const dialog = await screen.findByTestId('places-import-modal');
    expect(within(dialog).getByTestId('places-import-download-template')).toHaveAttribute(
      'href',
      '/api/dormitories/7/hostels/import/template?month=2025-10-01',
    );

    await user.click(within(dialog).getByTestId('places-import-modal-close'));
    await waitFor(() =>
      expect(screen.queryByTestId('places-import-modal')).not.toBeInTheDocument(),
    );

    await user.click(screen.getByRole('button', { name: 'Следующий месяц' }));
    await screen.findByTestId('hostel-1-2025-11-01');
    await user.click(screen.getByTestId('places-import-open-1'));
    const november = await screen.findByTestId('places-import-modal');
    expect(within(november).getByTestId('places-import-download-template')).toHaveAttribute(
      'href',
      '/api/dormitories/7/hostels/import/template?month=2025-11-01',
    );
  });

  it('добавляет хостел с отдельно выбранного месяца и сохраняет открытый период', async () => {
    const create = vi.fn();
    mockFetch((url, init) => {
      if (url.endsWith('/api/dormitories/7/hostels') && init?.method === 'POST') {
        create(JSON.parse(String(init.body)));
        return { status: 201, body: { id: 9, name: 'Квартира' } };
      }
      if (url.includes('/api/dormitories/7/hostels?') && !init?.method) {
        return {
          status: 200,
          body: { months: [{ month: '2025-10-01', days: ['2025-10-01'], hostels: [] }] },
        };
      }
      return { status: 404 };
    });
    const onMonthChange = vi.fn();
    const user = userEvent.setup();
    render(<HostelPlaces dormitoryId="7" month="2025-10" onMonthChange={onMonthChange} />);

    const add = screen.getByRole('button', { name: '+ Добавить хостел' });
    await waitFor(() => expect(add).toBeEnabled());
    await user.click(add);
    const dialog = within(screen.getByRole('dialog', { name: 'Добавить хостел' }));
    const startMonth = dialog.getByLabelText('Месяц и год начала');
    expect(startMonth).toHaveValue('2025-10');
    await user.type(dialog.getByLabelText('Название хостела'), 'Квартира');
    fireEvent.change(startMonth, { target: { value: '2026-02' } });
    await user.click(dialog.getByRole('button', { name: 'Добавить хостел' }));

    expect(await screen.findByText('Хостел добавлен с 01.02.2026.')).toBeInTheDocument();
    expect(create).toHaveBeenCalledExactlyOnceWith({ name: 'Квартира', month: '2026-02-01' });
    expect(screen.getByLabelText('Месяц и год')).toHaveValue('2025-10');
    expect(onMonthChange).not.toHaveBeenCalled();
  });

  it('добавляет хостел, сохраняет дневную ячейку и убирает его с выбранного месяца', async () => {
    let exists = false;
    let value: number | null = null;
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/api/dormitories/7/hostels?') && !init?.method) {
        const query = new URL(url, 'http://localhost').searchParams;
        const from = query.get('from')!;
        const to = query.get('to')!;
        const days: string[] = [];
        for (
          let day = from;
          day <= to;
          day = new Date(Date.parse(`${day}T00:00:00Z`) + 86_400_000).toISOString().slice(0, 10)
        ) {
          days.push(day);
        }
        return {
          status: 200,
          body: {
            months: [
              {
                month: from,
                days,
                hostels: exists
                  ? [
                      {
                        id: 9,
                        name: 'Хостел 1',
                        values:
                          value === null || from !== '2025-10-01'
                            ? {}
                            : {
                                residents_m: { '2025-10-01': value },
                                residents_total: { '2025-10-01': value },
                              },
                      },
                    ]
                  : [],
              },
            ],
          },
        };
      }
      if (url.endsWith('/api/dormitories/7/hostels') && init?.method === 'POST') {
        expect(JSON.parse(String(init.body))).toEqual({ name: 'Хостел 1', month: '2025-10-01' });
        exists = true;
        return { status: 201, body: { id: 9, name: 'Хостел 1' } };
      }
      if (
        url.endsWith('/api/dormitories/7/hostels/9/cells/2025-10-01/residents_m') &&
        init?.method === 'PUT'
      ) {
        expect(JSON.parse(String(init.body))).toEqual({ value: 4 });
        value = 4;
        return { status: 204 };
      }
      if (
        url.includes('/api/dormitories/7/hostels/9?month=2025-10-01') &&
        init?.method === 'DELETE'
      ) {
        exists = false;
        return { status: 204 };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    function Example(): JSX.Element {
      const [month, setMonth] = useState('2025-10');
      return <HostelPlaces dormitoryId="7" month={month} onMonthChange={setMonth} />;
    }
    render(<Example />);
    expect(fetchMock.mock.calls[0][0]).toContain('from=2025-10-01&to=2025-10-31');
    await user.click(await screen.findByRole('button', { name: '+ Добавить хостел' }));
    const dialog = screen.getByRole('dialog', { name: 'Добавить хостел' });
    await user.type(within(dialog).getByLabelText('Название хостела'), 'Хостел 1');
    await user.click(within(dialog).getByRole('button', { name: 'Добавить хостел' }));
    const hostel = await screen.findByTestId('hostel-9-2025-10-01');
    expect(within(hostel).getAllByRole('columnheader')).toHaveLength(32);
    await user.click(screen.getByRole('button', { name: 'Следующий месяц' }));
    await waitFor(() => expect(screen.getByLabelText('Месяц и год')).toHaveValue('2025-11'));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes('from=2025-11-01&to=2025-11-30')),
      ).toBe(true),
    );
    await user.click(screen.getByRole('button', { name: 'Предыдущий месяц' }));
    await waitFor(() => expect(screen.getByTestId('hostel-9-2025-10-01')).toBeInTheDocument());
    const input = within(screen.getByTestId('hostel-9-2025-10-01')).getByRole('textbox', {
      name: 'Хостел 1, Проживает М, 01.10.2025',
    });
    await user.type(input, '4');
    await user.tab();
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) =>
            String(url).endsWith('/cells/2025-10-01/residents_m') && init?.method === 'PUT',
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(
        within(screen.getByTestId('hostel-9-2025-10-01')).getAllByRole('row', {
          name: /Итого М\+Ж/,
        })[0],
      ).toHaveTextContent('4'),
    );
    await user.click(
      within(screen.getByTestId('hostel-9-2025-10-01')).getByRole('button', {
        name: /Убрать хостел Хостел 1/,
      }),
    );
    await user.click(
      within(screen.getByRole('dialog', { name: 'Убрать «Хостел 1»' })).getByRole('button', {
        name: 'Убрать хостел',
      }),
    );
    await waitFor(() =>
      expect(screen.queryByTestId('hostel-9-2025-10-01')).not.toBeInTheDocument(),
    );
  });
});
