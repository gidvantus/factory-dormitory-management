import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { WidgetConfig, WidgetResult } from '../../api/dashboardBlocks';
import { DEFAULT_LAYOUT } from '../../api/dashboardBlocks';
import { dateNumber, todayDate } from './dates';
import { SummaryReport } from './SummaryReport';
import { WidgetDialog } from './WidgetDialog';

afterEach(() => vi.restoreAllMocks());
const config: WidgetConfig = {
  name: 'Сводный',
  display: 'summary',
  source_kind: 'report',
  period: 'range',
  operation: 'sum',
  grouping: 'dormitory',
  sources: [],
  all_dormitories: true,
  excluded_dormitory_ids: [],
  summary: {
    view: 'daily',
    label: 'client',
    dormitory_ids: [],
    metrics: [{ name: 'Выход', aggregate: 'sum', sources: [] }],
  },
};
function result(days: number): WidgetResult {
  const dates = Array.from({ length: days }, (_, index) =>
    new Date(Date.UTC(2026, 9, index + 1)).toISOString().slice(0, 10),
  );
  return {
    id: 1,
    value: null,
    items: [],
    errors: [],
    summary: {
      dates,
      rows: [
        {
          dormitory_id: 1,
          label: 'Клиент (Северное)',
          metric: 'Выход',
          aggregate: 'sum',
          value: null,
          daily: dates.map((date) => ({ date, value: null })),
        },
      ],
    },
  };
}
it('показывает все дни в календарной таблице и выделяет выходные в столбцах', () => {
  const { rerender } = render(<SummaryReport config={config} result={result(31)} />);
  const region = screen.getByRole('region');
  expect(region).toHaveAttribute('tabindex', '0');
  expect(region.querySelectorAll('time')).toHaveLength(31);
  for (const [date, weekend] of [
    ['2026-10-02', false],
    ['2026-10-03', true],
    ['2026-10-04', true],
  ] as const) {
    const header = region.querySelector(`time[datetime="${date}"]`)?.closest('th');
    const cell = within(region).getByTitle(`${date.slice(8)}.10: —`);
    expect(header?.hasAttribute('data-weekend')).toBe(weekend);
    expect(cell.hasAttribute('data-weekend')).toBe(weekend);
  }
  rerender(<SummaryReport config={config} result={result(32)} />);
  expect(region.querySelectorAll('time')).toHaveLength(32);
  expect(region.querySelector('time[datetime="2026-11-01"]')).toBeInTheDocument();
});
it('восстанавливает ширину по дате и отдельно для каждого сводного блока', async () => {
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(96);
  const fetchWidths = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
    const url = new URL(String(input), 'http://localhost');
    const table = url.searchParams.get('table_key');
    return Response.json({
      widths:
        table === 'dashboard/summary/17/daily'
          ? { label: 168, metric: 180, '2026-10-02': 124 }
          : {},
    });
  });
  const { rerender } = render(<SummaryReport config={config} result={result(2)} widgetId={17} />);
  const table = screen.getByRole('table');
  const columns = () => [...table.querySelectorAll('colgroup > col')];
  await waitFor(() => expect(columns()[2]).toHaveStyle({ width: '124px' }));
  expect(columns()[0]).toHaveStyle({ width: '168px' });
  expect(table).toHaveAttribute('data-manual-widths', 'true');

  const updated = result(3);
  const daily = updated.summary!;
  daily.rows.push({ ...daily.rows[0], metric: 'Проживает' });
  rerender(<SummaryReport config={config} result={updated} widgetId={17} />);
  expect(table.querySelectorAll('colgroup')).toHaveLength(1);
  expect(columns()[0]).toHaveStyle({ width: '168px' });
  expect(columns()[1]).toHaveStyle({ width: '180px' });
  expect(columns()[3]).toHaveStyle({ width: '124px' });
  expect(columns()[2]).not.toHaveStyle({ width: '124px' });
  rerender(<SummaryReport config={config} result={updated} widgetId={18} />);
  await waitFor(() =>
    expect(fetchWidths).toHaveBeenCalledWith(
      expect.stringContaining('table_key=dashboard%2Fsummary%2F18%2Fdaily'),
      expect.anything(),
    ),
  );
  expect(table).not.toHaveAttribute('data-manual-widths', 'true');
});
it('показывает целые числа и проценты в днях и итогах', () => {
  const data = result(2);
  const row = data.summary!.rows[0];
  row.display_percent = true;
  row.value = 1.0235;
  row.daily[0].value = 0;
  row.daily[1].value = 1.0235;
  data.summary!.rows.push({
    ...row,
    metric: 'Численность',
    value: 1234.5,
    display_percent: false,
    daily: [{ ...row.daily[0], value: 1234.5 }, row.daily[1]],
  });
  const { rerender } = render(<SummaryReport config={config} result={data} />);
  const summary = screen.getByTestId('summary-report');
  expect(within(summary).getAllByText('102 %')).toHaveLength(2);
  expect(within(summary).getByText('0 %')).toBeInTheDocument();
  expect(within(summary).getByText('1235')).toBeInTheDocument();
  expect(within(summary).getByText('1 235')).toBeInTheDocument();
  expect(within(summary).getByTitle(/^02\.10: 102\s%$/)).toBeInTheDocument();
  expect(within(summary).getByTitle(/^Сумма за период: 1\s235$/)).toBeInTheDocument();
  rerender(
    <SummaryReport
      config={{ ...config, summary: { ...config.summary!, view: 'totals' } }}
      result={data}
    />,
  );
  expect(within(summary).getAllByText('102 %')).toHaveLength(1);
  expect(row.value).toBe(1.0235);
  expect(row.daily[1].value).toBe(1.0235);
});
it('показывает клиента одной ячейкой и названия выбранных строк во втором столбце', () => {
  const data = result(31);
  const row = data.summary!.rows[0];
  data.summary!.rows.push({ ...row, metric: 'Проживает', row_name: 'Живут сегодня' });
  const colored: WidgetConfig = {
    ...config,
    summary: {
      ...config.summary!,
      metrics: [
        ...config.summary!.metrics,
        { name: 'Проживает', aggregate: 'sum', sources: [], color: 'mint' },
      ],
    },
  };
  const { rerender } = render(<SummaryReport config={colored} result={data} />);
  const table = within(screen.getByRole('table'));
  const rows = table.getAllByRole('row');
  expect(within(rows[1]).getByText(row.label).closest('th')).toHaveAttribute('rowspan', '2');
  expect(within(rows[1]).getByRole('rowheader', { name: 'Выход' })).toBeInTheDocument();
  expect(within(rows[2]).getByRole('rowheader', { name: 'Живут сегодня' })).toBeInTheDocument();
  expect(table.getAllByText(row.label)).toHaveLength(1);
  expect(rows[1]).not.toHaveAttribute('data-table-color');
  expect(rows[2]).toHaveAttribute('data-table-color', 'mint');
  expect(rows[2]).toHaveStyle('--summary-row-fill: var(--table-fill-mint)');
  rerender(<SummaryReport config={config} result={data} />);
  expect(rows[2]).not.toHaveAttribute('data-table-color');
});
it('показывает короткое название укомплектованности и хранит исходную подпись', () => {
  const data = result(1);
  const row = data.summary!.rows[0];
  data.summary!.rows.push({
    ...row,
    metric: '% Укомплектованности',
    value: 1.05,
    display_percent: true,
    daily: [{ ...row.daily[0], value: 1.05 }],
  });
  render(<SummaryReport config={config} result={data} />);

  const metric = screen.getByRole('rowheader', { name: 'Укомплектованность' });
  expect(within(metric).getByTitle('% Укомплектованности')).toBeInTheDocument();
  expect(within(metric.closest('tr')!).getAllByText('105 %')).toHaveLength(2);
});
it('показывает общую сводку по дням над отдельными общежитиями', async () => {
  const data = result(4);
  const daily = data.summary!;
  daily.totals = [
    {
      metric: 'Выход',
      aggregate: 'sum',
      value: 30,
      display_percent: false,
      daily: daily.dates.map((date, index) => ({ date, value: [11, 0, 19, 0][index] })),
      percent_dates: [],
    },
    {
      metric: '% Укомплектованности',
      aggregate: 'last',
      value: 12,
      display_percent: false,
      daily: daily.dates.map((date, index) => ({ date, value: [0.85, null, 0.9, 12][index] })),
      percent_dates: daily.dates.slice(0, 3),
    },
  ];
  const row = daily.rows[0];
  row.value = 10;
  daily.rows.push(
    { ...row, dormitory_id: 2, label: 'Южное', value: 20 },
    {
      ...row,
      dormitory_id: 2,
      label: 'Южное',
      metric: '% Укомплектованности',
      aggregate: 'average',
      value: 1.05,
      display_percent: true,
      daily: row.daily.map((cell) => ({ ...cell, value: 1.05 })),
    },
  );
  render(
    <SummaryReport
      config={{ ...config, summary: { ...config.summary!, view: 'expandable' } }}
      result={data}
    />,
  );
  const overview = screen.getByRole('region', { name: 'Общая сводка' });
  expect(within(overview).getByText('2 общежития')).toBeInTheDocument();
  const overviewTable = within(overview).getByRole('table');
  expect(overviewTable.querySelectorAll('time')).toHaveLength(4);
  expect(overviewTable.querySelector('time[datetime="2026-10-03"]')?.closest('th')).toHaveAttribute(
    'data-weekend',
    'true',
  );
  const attendance = within(overviewTable).getByRole('rowheader', { name: 'Выход' }).closest('tr')!;
  expect(within(attendance).getByText('11')).toBeInTheDocument();
  expect(within(attendance).getAllByText('0')).toHaveLength(2);
  expect(within(attendance).getByText('30')).toBeInTheDocument();
  const coverage = within(overviewTable)
    .getByRole('rowheader', { name: 'Укомплектованность' })
    .closest('tr')!;
  expect(within(coverage).getByTitle('% Укомплектованности')).toBeInTheDocument();
  expect(within(coverage).getByText('85 %')).toBeInTheDocument();
  expect(within(coverage).getByText('90 %')).toBeInTheDocument();
  expect(within(coverage).getByText('—')).toBeInTheDocument();
  expect(within(coverage).getAllByText('12')).toHaveLength(2);
  expect(screen.queryByRole('region', { name: 'Отчёт по дням, Южное' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByText('Южное'));
  const detail = await screen.findByRole('region', { name: 'Отчёт по дням, Южное' });
  expect(within(detail).getByRole('rowheader', { name: 'Укомплектованность' })).toBeInTheDocument();
  expect(within(detail).getAllByText('105 %')).toHaveLength(4);
  expect(detail.querySelector('time[datetime="2026-10-03"]')?.closest('th')).toHaveAttribute(
    'data-weekend',
    'true',
  );
  await userEvent.click(screen.getByText('Южное'));
  await waitFor(() => expect(detail).not.toBeInTheDocument());
});
it('показывает в строке общежития значение на дату среза', () => {
  const today = todayDate();
  const day = (offset: number) =>
    new Date(dateNumber(today) + offset * 86_400_000).toISOString().slice(0, 10);
  const expandedConfig = {
    ...config,
    summary: { ...config.summary!, view: 'expandable' as const },
  };
  const viewData = (offsets: number[], values: (number | null)[]) => {
    const data = result(offsets.length);
    const summary = data.summary!;
    summary.dates = offsets.map(day);
    summary.rows[0] = {
      ...summary.rows[0],
      aggregate: 'average',
      value: 99,
      percent_dates: [today],
      daily: summary.dates.map((date, index) => ({ date, value: values[index] })),
    };
    return data;
  };
  const { rerender } = render(
    <SummaryReport config={expandedConfig} result={viewData([-1, 0, 1], [6, 0, 8])} />,
  );
  const reading = () => within(screen.getByText('Клиент (Северное)').closest('summary')!);
  expect(reading().getByText('0 %')).toBeInTheDocument();
  expect(reading().queryByText('99')).not.toBeInTheDocument();

  rerender(<SummaryReport config={expandedConfig} result={viewData([-2, -1], [5, 6])} />);
  expect(reading().getByText('6')).toBeInTheDocument();

  rerender(<SummaryReport config={expandedConfig} result={viewData([-1, 0, 1], [6, null, 8])} />);
  expect(reading().getByText('—')).toBeInTheDocument();

  rerender(<SummaryReport config={expandedConfig} result={viewData([1, 2], [8, 9])} />);
  expect(reading().getByText('—')).toBeInTheDocument();
});
it('конструктор сохраняет порядок, цвет и способ расчёта выбранных показателей', async () => {
  vi.spyOn(api, 'dashboardSources').mockResolvedValue(
    [1, 2].map((id) => ({
      id,
      name: `Общежитие ${id}`,
      is_archived: false,
      sources: [
        {
          key: 'report',
          name: 'Отчёт',
          kind: 'report',
          columns: [],
          hostels: [],
          rows: [
            { id: id * 10, name: id === 1 ? 'Выход' : '  ВЫХОД  ' },
            { id: id * 10 + 1, name: 'Итого Проживает' },
          ],
        },
      ],
    })),
  );
  const save = vi.spyOn(api, 'saveDashboardBlock').mockResolvedValue(DEFAULT_LAYOUT);
  const user = userEvent.setup();
  render(
    <WidgetDialog
      initial={null}
      revision={0}
      range={{ from: '2026-10-01', to: '2026-10-31' }}
      onClose={vi.fn()}
      onSaved={vi.fn()}
    />,
  );
  await user.type(screen.getByLabelText('Название блока'), 'Большой сводный');
  await user.selectOptions(screen.getByLabelText('Отображение'), 'summary');
  expect(await screen.findAllByRole('checkbox', { name: 'Выход' })).toHaveLength(1);
  await user.click(screen.getByRole('checkbox', { name: 'Выход' }));
  await user.selectOptions(screen.getByLabelText('Расчёт — Выход'), 'average');
  await user.click(screen.getByRole('checkbox', { name: 'Итого Проживает' }));
  await user.selectOptions(screen.getByLabelText('Цвет строки — Итого Проживает'), 'mint');
  await user.selectOptions(screen.getByLabelText('Цвет строки — Выход'), 'rose');
  await user.selectOptions(screen.getByLabelText('Цвет строки — Выход'), '');
  await user.click(screen.getByRole('button', { name: 'Поднять «Итого Проживает»' }));
  expect(screen.getByRole('button', { name: 'Поднять «Итого Проживает»' })).toBeDisabled();
  expect(screen.getByLabelText('Цвет строки — Итого Проживает')).toHaveValue('mint');
  expect(screen.getAllByRole('checkbox', { name: /^(Выход|Итого Проживает)$/ })).toEqual([
    screen.getByRole('checkbox', { name: 'Итого Проживает' }),
    screen.getByRole('checkbox', { name: 'Выход' }),
  ]);
  await user.selectOptions(screen.getByLabelText('Подписи общежитий'), 'client');
  await user.click(screen.getByRole('button', { name: 'Добавить блок' }));
  expect(save).toHaveBeenCalledWith(
    0,
    expect.objectContaining({
      display: 'summary',
      sources: [],
      summary: expect.objectContaining({
        label: 'client',
        metrics: [
          {
            name: 'Итого Проживает',
            aggregate: 'sum',
            color: 'mint',
            sources: [
              { kind: 'report', dormitory_id: 1, row_id: 11 },
              { kind: 'report', dormitory_id: 2, row_id: 21 },
            ],
          },
          {
            name: 'Выход',
            aggregate: 'average',
            color: null,
            sources: [
              { kind: 'report', dormitory_id: 1, row_id: 10 },
              { kind: 'report', dormitory_id: 2, row_id: 20 },
            ],
          },
        ],
      }),
    }),
    undefined,
  );
});
