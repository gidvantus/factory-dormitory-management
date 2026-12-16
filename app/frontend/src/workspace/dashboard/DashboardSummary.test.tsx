import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import { DEFAULT_DASHBOARD_SUMMARY, DEFAULT_LAYOUT } from '../../api/dashboardBlocks';
import type { DashboardLayout, DashboardSummaryReportSource } from '../../api/dashboardBlocks';
import { DashboardSummary } from './DashboardSummary';
import type { DashboardData, DormitoryMetrics } from './data';

const dorm = (
  id: string,
  turnover: number | null,
  ready?: boolean,
  date = '2026-11-02',
): DormitoryMetrics => ({
  id,
  name: id,
  residents: 10,
  attendance: 8,
  turnover,
  vacancies: null,
  ...(ready === undefined
    ? {}
    : {
        report_readiness: {
          report_date: date,
          is_ready: ready,
          confirmed_by: null,
          confirmed_at: null,
        },
      }),
});
const DATA: DashboardData = {
  reportDate: '2026-11-02',
  snapshotDate: '2026-10-05',
  totals: { residents: 20, attendance: 0 },
  clients: [],
  dormitories: [dorm('one', 0, true), dorm('two', 0, false)],
  daily: [
    { date: '2026-10-01', residents: 20, attendance: 12, turnover: 0 },
    { date: '2026-10-02', residents: null, attendance: null, turnover: null },
    { date: '2026-10-03', residents: 22, attendance: 20, turnover: 1 },
    { date: '2026-10-05', residents: 20, attendance: 14, turnover: 0 },
    { date: '2026-10-06', residents: 100, attendance: 99, turnover: 99 },
  ],
};
const RANGE = { from: '2026-10-01', to: '2026-10-31' };
const TURNOVER_LAYOUT: DashboardLayout = {
  ...DEFAULT_LAYOUT,
  summary_settings: { ...DEFAULT_DASHBOARD_SUMMARY, movement: ['turnover', 'outflow'] },
};

afterEach(() => vi.restoreAllMocks());

describe('сводка «Пульт руководителя»', () => {
  it('показывает настоящий ноль и не выдаёт частичную текучку за итог', () => {
    render(
      <DashboardSummary
        data={{
          ...DATA,
          layout: TURNOVER_LAYOUT,
          dormitories: [dorm('one', 2), dorm('two', null)],
        }}
        range={RANGE}
        snapshot="2026-10-05"
        loading={false}
      />,
    );
    expect(screen.getByTestId('dashboard-total-attendance')).toHaveTextContent('0');
    expect(screen.getByTestId('dashboard-total-turnover')).toHaveTextContent('—');
    expect(screen.getByTestId('dashboard-reports-ready')).toHaveTextContent('—');
    expect(screen.getByText('Статус недоступен: 2')).toBeInTheDocument();
  });

  it('разрывает мини-график на null и пропущенном дне и исключает дни после среза', () => {
    render(
      <DashboardSummary
        data={{ ...DATA, layout: TURNOVER_LAYOUT }}
        range={RANGE}
        snapshot="2026-10-05"
        loading={false}
      />,
    );
    const chart = screen.getByTestId('summary-trend-attendance');
    expect(chart.querySelectorAll('path')).toHaveLength(3);
    expect(chart.querySelectorAll('circle')).toHaveLength(3);
    expect(chart).toHaveAccessibleName(expect.stringContaining('05.10: 14'));
    expect(chart).not.toHaveAccessibleName(expect.stringContaining('06.10'));
    expect(screen.getByTestId('dashboard-total-turnover')).toHaveTextContent('0');
  });

  it('считает сегодняшнюю готовность отдельно от среза и не считает старые статусы готовыми', () => {
    render(
      <DashboardSummary
        data={{
          ...DATA,
          dormitories: [dorm('one', 0, true), dorm('two', 0, true, '2026-11-01'), dorm('three', 0)],
        }}
        range={RANGE}
        snapshot="2026-10-05"
        loading={false}
      />,
    );
    expect(screen.getByTestId('dashboard-reports-ready')).toHaveTextContent('1');
    expect(screen.getByText('из 3 готовы')).toBeInTheDocument();
    expect(screen.getByText('02.11.2026')).toBeInTheDocument();
    expect(screen.getByText('Статус недоступен: 2')).toBeInTheDocument();
  });
});

describe('редактор верхней сводки', () => {
  beforeEach(() => {
    vi.spyOn(api, 'dashboardSummaryRows').mockResolvedValue([]);
  });

  it('показывает предпросмотр с данными обзора, отменяет черновик и сохраняет выбранный вид', async () => {
    const layout: DashboardLayout = {
      ...DEFAULT_LAYOUT,
      revision: 8,
      order: ['attendance', 'reports', 'residents', 'turnover'],
      hidden: ['turnover'],
      summary_settings: { ...DEFAULT_DASHBOARD_SUMMARY, title: 'Сводка отдела' },
    };
    const data: DashboardData = {
      ...DATA,
      layout,
      summaryMetrics: {
        residents: { value: 42, display_percent: false, daily: [] },
        staffing: {
          value: 0.94,
          display_percent: true,
          daily: [{ date: '2026-10-05', value: 0.94 }],
        },
      },
    };
    const save = vi.spyOn(api, 'saveDashboardLayout').mockImplementation(async (input) => ({
      ...layout,
      ...input,
      revision: 9,
    }));
    const onSaved = vi.fn();
    const user = userEvent.setup();
    render(
      <DashboardSummary
        data={data}
        range={RANGE}
        snapshot="2026-10-05"
        loading={false}
        onSaved={onSaved}
      />,
    );
    const summary = within(screen.getByRole('region', { name: 'Общие данные' }));
    expect(summary.getByRole('heading', { name: 'Сводка отдела' })).toBeVisible();
    expect(summary.getByTestId('dashboard-total-residents')).toHaveTextContent('42');

    await user.click(summary.getByRole('button', { name: 'Настроить сводку' }));
    fireEvent.change(screen.getByLabelText('Заголовок'), { target: { value: 'Срез по работе' } });
    await user.selectOptions(screen.getByLabelText('Главный показатель'), 'staffing');
    expect(summary.getByRole('heading', { name: 'Срез по работе' })).toBeVisible();
    expect(summary.getByText(/^94\s*%$/)).toBeVisible();

    await user.click(screen.getByRole('button', { name: 'Отмена' }));
    expect(summary.getByRole('heading', { name: 'Сводка отдела' })).toBeVisible();
    expect(summary.queryByText(/^94\s*%$/)).not.toBeInTheDocument();
    expect(save).not.toHaveBeenCalled();

    await user.click(summary.getByRole('button', { name: 'Настроить сводку' }));
    expect(screen.getByLabelText('Главный показатель')).toHaveValue('residents');
    await user.selectOptions(screen.getByLabelText('Главный показатель'), 'staffing');
    await user.click(screen.getByRole('checkbox', { name: 'Показывать мини-графики' }));
    await user.click(screen.getByRole('button', { name: 'Сохранить настройки' }));

    expect(save).toHaveBeenCalledOnce();
    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({
        revision: 8,
        order: layout.order,
        hidden: layout.hidden,
        summary_settings: { ...layout.summary_settings, primary: 'staffing', show_charts: false },
      }),
    );
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ revision: 9 }));
    expect(screen.queryByLabelText('Главный показатель')).not.toBeInTheDocument();
    expect(summary.getByText(/^94\s*%$/)).toBeVisible();
  });

  it('показывает общую строку двух общежитий и сохраняет оба источника', async () => {
    const report: DashboardSummaryReportSource = {
      kind: 'report',
      name: 'Заполняемость мест',
      sources: [
        { kind: 'report', dormitory_id: 1, row_id: 7 },
        { kind: 'report', dormitory_id: 2, row_id: 35 },
      ],
    };
    const reportKey = 'report:заполняемость мест';
    const snapshot = '2026-10-05';
    const vacancies: DashboardSummaryReportSource = {
      kind: 'report',
      name: 'Свободные места',
      sources: [{ kind: 'report', dormitory_id: 1, row_id: 8 }],
    };
    const vacanciesKey = 'report:свободные места';
    const layout: DashboardLayout = {
      ...DEFAULT_LAYOUT,
      revision: 6,
      summary_settings: { ...DEFAULT_DASHBOARD_SUMMARY, movement: [vacancies, 'outflow'] },
    };
    const data: DashboardData = {
      ...DATA,
      layout,
      summaryReportMetrics: { [vacanciesKey]: { value: 17, display_percent: false, daily: [] } },
    };
    const loadRows = vi.mocked(api.dashboardSummaryRows).mockResolvedValue([report, vacancies]);
    const preview = vi.spyOn(api, 'previewDashboardSummary').mockResolvedValue({
      [reportKey]: {
        value: 0.94,
        display_percent: true,
        daily: [{ date: snapshot, value: 0.94 }],
      },
    });
    const save = vi.spyOn(api, 'saveDashboardLayout').mockImplementation(async (input) => ({
      ...layout,
      ...input,
      revision: 7,
    }));
    const user = userEvent.setup();
    render(<DashboardSummary data={data} range={RANGE} snapshot={snapshot} loading={false} />);

    const summary = within(screen.getByRole('region', { name: 'Общие данные' }));
    expect(summary.getByTestId(`dashboard-total-${vacanciesKey}`)).toHaveTextContent(/^17$/);
    expect(loadRows).not.toHaveBeenCalled();
    await user.click(summary.getByRole('button', { name: 'Настроить сводку' }));
    const primary = screen.getByLabelText('Главный показатель');
    const reportGroup = await within(primary).findByRole('group', { name: 'Общий отчёт' });
    const option = within(reportGroup).getByRole('option', { name: report.name });
    expect(within(primary).getAllByRole('option', { name: report.name })).toHaveLength(1);
    expect(loadRows).toHaveBeenCalledOnce();
    expect(preview).not.toHaveBeenCalled();

    await user.selectOptions(primary, option);
    expect(await summary.findByText(/^94\s*%$/)).toBeVisible();
    expect(preview).toHaveBeenCalledWith([report], RANGE.from, RANGE.to, expect.any(AbortSignal));

    await user.selectOptions(screen.getByLabelText('Показатель рядом с текучкой'), reportKey);
    await waitFor(() => expect(summary.getAllByText(/^94\s*%$/)).toHaveLength(2));
    await user.click(screen.getByRole('button', { name: 'Сохранить настройки' }));
    expect(save).toHaveBeenCalledOnce();
    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({
        revision: 6,
        summary_settings: expect.objectContaining({ primary: report, chart: report }),
      }),
    );
    expect(preview).toHaveBeenCalledOnce();
  });

  it('сохраняет черновик при конфликте и запрашивает подтверждение для обновлённой сводки', async () => {
    const savedLayout = { ...DEFAULT_LAYOUT, revision: 8 };
    const updatedLayout = {
      ...savedLayout,
      revision: 9,
      hidden: ['reports'],
      summary_settings: { ...DEFAULT_DASHBOARD_SUMMARY, title: 'Сводка руководителя' },
    };
    const save = vi
      .spyOn(api, 'saveDashboardLayout')
      .mockRejectedValueOnce(new ApiError(409, 'Настройки уже изменились'))
      .mockImplementationOnce(async (input) => ({ ...updatedLayout, ...input, revision: 10 }));
    const onRefresh = vi.fn();
    const summary = (layout: DashboardLayout) => (
      <DashboardSummary
        data={{ ...DATA, layout }}
        range={RANGE}
        snapshot="2026-10-05"
        loading={false}
        onRefresh={onRefresh}
      />
    );
    const user = userEvent.setup();
    const { rerender } = render(summary(savedLayout));

    await user.click(screen.getByRole('button', { name: 'Настроить сводку' }));
    fireEvent.change(screen.getByLabelText('Заголовок'), { target: { value: 'Сводка отдела' } });
    await user.click(screen.getByRole('button', { name: 'Сохранить настройки' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Настройки уже изменились');
    expect(onRefresh).toHaveBeenCalledOnce();

    rerender(summary(updatedLayout));
    expect(screen.getByLabelText('Заголовок')).toHaveValue('Сводка отдела');
    await user.click(screen.getByRole('button', { name: 'Сохранить настройки' }));
    expect(save).toHaveBeenCalledOnce();
    expect(screen.getByRole('alert')).toHaveTextContent('нажмите «Сохранить настройки» ещё раз');

    await user.click(screen.getByRole('button', { name: 'Сохранить настройки' }));
    expect(save).toHaveBeenLastCalledWith(
      expect.objectContaining({
        revision: 9,
        hidden: ['reports'],
        summary_settings: expect.objectContaining({ title: 'Сводка отдела' }),
      }),
    );
  });
});
