import { afterEach, describe, expect, it } from 'vitest';

import { api } from './client';
import { mockFetch } from '../test/mockFetch';

const fetchMock = mockFetch(() => ({ status: 200, body: {} }));

afterEach(() => {
  fetchMock.mockClear();
});

interface Sent {
  url: string;
  method: string;
  body: string | undefined;
}

function last(): Sent {
  const [input, init] = fetchMock.mock.calls.at(-1)!;
  return {
    url: String(input),
    method: init?.method ?? 'GET',
    body: init?.body === undefined ? undefined : String(init.body),
  };
}

async function expectCall(run: () => Promise<unknown>, url: string, method = 'GET'): Promise<Sent> {
  fetchMock.mockClear();
  await run();
  const sent = last();
  if (url) expect(sent.url).toBe(url);
  expect(sent.method).toBe(method);
  return sent;
}

describe('client: чтение справочников и настроек', () => {
  it('строит пути без тела для GET-ручек', async () => {
    await expectCall(() => api.dormitoryLookup(), '/api/dormitories/lookup');
    await expectCall(() => api.solutionEntitlements(), '/api/solutions/entitlements');
    await expectCall(() => api.reportReadiness('7'), '/api/dormitories/7/report-readiness');
    await expectCall(() => api.dashboardSources(), '/api/dashboard/sources');
    await expectCall(() => api.customTabTemplates(), '/api/custom-tab-templates');
    await expectCall(() => api.tabCatalog(), '/api/dormitory-tab-catalog');
    await expectCall(
      () => api.tableColumns('7', 'residents'),
      '/api/dormitories/7/tables/residents/columns',
    );
    await expectCall(() => api.cellFillSources('7'), '/api/dormitories/7/cell-fill/sources');
    await expectCall(() => api.notificationRules(5), '/api/dormitories/5/telegram-rules');
    await expectCall(
      () => api.notificationRuleCatalog(5),
      '/api/dormitories/5/telegram-rules/catalog',
    );
    await expectCall(() => api.reportHostels('7'), '/api/dormitories/7/hostels/sources');
    await expectCall(() => api.customTabs('7'), '/api/dormitories/7/tabs');
    await expectCall(() => api.dormitory('7'), '/api/dormitories/7');
    await expectCall(
      () => api.hostelSettings('7', '2026-11-01'),
      '/api/dormitories/7/hostels/settings?month=2026-11-01',
    );
  });

  it('собирает диапазон и страницу в строке запроса', async () => {
    const report = await expectCall(
      () => api.report('7', '2026-11-01', '2026-11-30'),
      '', // путь проверяем ниже: порядок параметров не контракт
    );
    expect(report.url).toContain('/api/dormitories/7/report?');
    expect(report.url).toContain('from=2026-11-01');
    expect(report.url).toContain('to=2026-11-30');

    const residents = await expectCall(() => api.residents('7', '2026-11'), '');
    expect(residents.url).toContain('/api/dormitories/7/residents?');
    expect(residents.url).toContain('month=2026-11-01');

    const inflow = await expectCall(
      () =>
        api.inflow('7', '2026-11-01', '2026-11-02', {
          page: 2,
          search: 'Иван',
          sort: { column: 'name', direction: 'ascending' },
        }),
      '',
    );
    expect(inflow.url).toContain('/api/dormitories/7/inflow?');
    expect(inflow.url).toContain('page=2');
    expect(inflow.url).toContain('q=' + encodeURIComponent('Иван'));
    expect(inflow.url).toContain('sort_column=name');
    expect(inflow.url).toContain('direction=ascending');

    const outflow = await expectCall(
      () => api.outflow('7', '2026-11-01', '2026-11-02', undefined, { page: 1, search: '' }),
      '',
    );
    expect(outflow.url).toContain('/api/dormitories/7/outflow?');

    const payments = await expectCall(
      () => api.payments('7', 'advance', '2026-11-01', '2026-11-02'),
      '',
    );
    expect(payments.url).toContain('/api/dormitories/7/payments/advance?');

    const places = await expectCall(() => api.hostelPlaces('7', '2026-11-01', '2026-11-02'), '');
    expect(places.url).toContain('/api/dormitories/7/hostels?');

    const history = await expectCall(
      () =>
        api.dormitoryHistory('7', 4, '2026-11-01', '2026-11-30', undefined, 'c1', {
          page: 3,
          search: '',
        }),
      '',
    );
    expect(history.url).toContain('/api/dormitories/7/tabs/4/history?');
    expect(history.url).toContain('page=3');
  });

  it('передаёт общежитие в срезе дашборда и параметры журнала', async () => {
    const dashboard = await expectCall(() => api.dashboard('a', 'b', undefined, '9'), '');
    expect(dashboard.url).toContain('/api/dashboard?');
    expect(dashboard.url).toContain('dormitory_id=9');

    const breakdown = await expectCall(
      () => api.dashboardBreakdown('residents', 'a', 'b', 'sum'),
      '',
    );
    expect(breakdown.url).toContain('/api/dashboard/breakdowns/residents?');
    expect(breakdown.url).toContain('aggregate=sum');

    const journal = await expectCall(
      () => api.journal({ kind: 'security', limit: 10, date_from: '2026-11-01' }),
      '',
    );
    expect(journal.url).toContain('/api/journal?');
    expect(journal.url).toContain('kind=security');
    expect(journal.url).toContain('limit=10');
  });

  it('читает кабинет и организацию', async () => {
    await expectCall(() => api.me(), '/api/me');
    await expectCall(() => api.trial(), '/api/trial');
    await expectCall(() => api.organization(), '/api/organization');
    await expectCall(() => api.members(), '/api/organization/members');
    await expectCall(() => api.dormitories(), '/api/dormitories');
    await expectCall(() => api.tariffs(), '/api/tariffs');
    await expectCall(() => api.currentTariff(), '/api/tariffs/current');
    await expectCall(() => api.extraSeats(), '/api/tariffs/extra-seats');
    await expectCall(() => api.telegramStatus(), '/api/telegram/status');
    await expectCall(() => api.documents(), '/api/documents');
    await expectCall(() => api.invoices(), '/api/billing/invoices');
    await expectCall(() => api.solutions(), '/api/solutions');
    await expectCall(() => api.reportTemplates(), '/api/report-templates');
  });
});

describe('client: записи и строки таблиц', () => {
  it('создаёт и удаляет строки с правильным методом', async () => {
    await expectCall(() => api.createResident('7'), '/api/dormitories/7/residents', 'POST');
    await expectCall(() => api.createInflowRow('7'), '/api/dormitories/7/inflow', 'POST');
    await expectCall(() => api.createOutflowRow('7'), '/api/dormitories/7/outflow', 'POST');
    await expectCall(
      () => api.createPaymentRow('7', 'advance'),
      '/api/dormitories/7/payments/advance',
      'POST',
    );
    await expectCall(
      () => api.createArchiveRow('7'),
      '/api/dormitories/7/tables/archive/rows',
      'POST',
    );
    await expectCall(() => api.deleteResident('7', 3), '/api/dormitories/7/residents/3', 'DELETE');
    await expectCall(
      () => api.deleteCustomTabRow('7', 4, 9),
      '/api/dormitories/7/tabs/4/rows/9',
      'DELETE',
    );
    await expectCall(
      () => api.deleteArchiveRow('7', 9),
      '/api/dormitories/7/tables/archive/rows/9',
      'DELETE',
    );
    await expectCall(
      () => api.deleteNotificationRule(5, 2),
      '/api/dormitories/5/telegram-rules/2',
      'DELETE',
    );
    await expectCall(
      () => api.deleteColumn('7', 'residents', 3),
      '/api/dormitories/7/tables/residents/columns/3',
      'DELETE',
    );
    await expectCall(
      () => api.restoreColumn('7', 'residents', 3),
      '/api/dormitories/7/tables/residents/columns/3/restore',
      'POST',
    );
  });

  it('сохраняет ячейку и день пользовательской вкладки', async () => {
    const cell = await expectCall(
      () => api.saveCustomCell('7', 'custom_1', 2, 3, 'значение'),
      '/api/dormitories/7/tables/custom_1/rows/2/cells/3',
      'PUT',
    );
    expect(JSON.parse(cell.body!)).toEqual({ value: 'значение' });

    const day = await expectCall(
      () => api.saveCustomDay('7', 4, 9, '2026-11-02', '8'),
      '/api/dormitories/7/tabs/4/rows/9/days/2026-11-02',
      'PUT',
    );
    expect(JSON.parse(day.body!)).toEqual({ value: '8' });
  });

  it('выбирает запись и читает связанные значения', async () => {
    const select = await expectCall(
      () => api.selectCellRecord('7', 'custom_1', 2, 3, 'r1'),
      '/api/dormitories/7/cell-fill/custom_1/rows/2/selection/3',
      'PUT',
    );
    expect(JSON.parse(select.body!)).toEqual({ record_id: 'r1' });

    const values = await expectCall(
      () => api.cellFillValues('7', 'custom_1', undefined, '1,2'),
      '',
    );
    expect(values.url).toContain('/api/dormitories/7/cell-fill/custom_1/values?');
    expect(values.url).toContain('row_ids=1%2C2');

    const records = await expectCall(() => api.cellFillRecords('7', 'residents', '10', 'Иван'), '');
    expect(records.url).toContain('/api/dormitories/7/cell-fill/records?');
    expect(records.url).toContain('search=' + encodeURIComponent('Иван'));
  });

  it('меняет стандартный раздел и активность вкладки', async () => {
    const hide = await expectCall(
      () => api.changeStandardSection('7', 'places', 'hidden'),
      '/api/dormitories/7/sections/places',
      'PATCH',
    );
    expect(JSON.parse(hide.body!)).toEqual({ status: 'hidden' });

    const remove = await expectCall(
      () => api.changeStandardSection('7', 'places', 'deleted'),
      '/api/dormitories/7/sections/places',
      'DELETE',
    );
    expect(remove.body).toBeUndefined();

    const active = await expectCall(
      () => api.setCustomTabActive('7', 4, false),
      '/api/dormitories/7/tabs/4',
      'PATCH',
    );
    expect(JSON.parse(active.body!)).toEqual({ is_active: false });
  });

  it('собирает тело новой вкладки из необязательных частей', async () => {
    const created = await expectCall(
      () =>
        api.createCustomTab(
          '7',
          'Архив',
          null,
          ['Одна'],
          4,
          'places',
          { table_format: 'list', period_mode: 'none' } as never,
          'archive',
        ),
      '/api/dormitories/7/tabs',
      'POST',
    );
    expect(JSON.parse(created.body!)).toMatchObject({
      name: 'Архив',
      subtabs: ['Одна'],
      parent_id: 4,
      parent_section: 'places',
      kind: 'archive',
      options: { table_format: 'list', period_mode: 'none' },
    });

    const plain = await expectCall(
      () => api.createCustomTab('7', 'Новая', 3),
      '/api/dormitories/7/tabs',
      'POST',
    );
    expect(JSON.parse(plain.body!)).toEqual({ name: 'Новая', source_tab_id: 3 });
  });
});

describe('client: платежи, переводы и отток', () => {
  it('передаёт предпросмотр оплаты и столбцы перевода', async () => {
    const payment = await expectCall(
      () => api.registerResidentPayment('7', 2, 'advance', false, true),
      '/api/dormitories/7/residents/2/payments/advance',
      'POST',
    );
    expect(JSON.parse(payment.body!)).toEqual({ check_columns: false, preview_only: true });

    const transfer = await expectCall(
      () =>
        api.saveTransferColumns(
          '7',
          { source: 'residents', target: 'inflow', targetDormitoryId: 9 },
          { 1: 2 },
        ),
      '',
      'PUT',
    );
    expect(transfer.url).toContain('/api/dormitories/7/settings/transfer-columns?');
    expect(transfer.url).toContain('target_dormitory_id=9');
    expect(JSON.parse(transfer.body!)).toEqual({ mappings: { 1: 2 } });

    const choices = await expectCall(
      () => api.transferColumns('7', { source: 'residents', target: 'outflow' }),
      '',
    );
    expect(choices.url).toBe(
      '/api/dormitories/7/settings/transfer-columns?source=residents&target=outflow',
    );
  });

  it('отменяет заселение и выселение по токену', async () => {
    const cancel = await expectCall(
      () => api.cancelInflowSettlement('7', 3, 'token'),
      '/api/dormitories/7/inflow/3/settlement/cancel',
      'POST',
    );
    expect(JSON.parse(cancel.body!)).toEqual({ preview_token: 'token' });

    const evict = await expectCall(
      () => api.evictOutflowEmployee('7', 3, { reason: 'no_show' } as never),
      '',
      'POST',
    );
    expect(evict.url).toContain('/api/dormitories/7/outflow/3/evict');
  });

  it('сохраняет раскладку дашборда и масштаб таблицы', async () => {
    const layout = await expectCall(
      () => api.saveDashboardLayout({ revision: 2, order: ['a'], hidden: [] }),
      '/api/dashboard/layout',
      'PUT',
    );
    expect(JSON.parse(layout.body!)).toEqual({ revision: 2, order: ['a'], hidden: [] });

    const zoom = await expectCall(() => api.saveTableZoom('7', 1.25), '/api/7/zoom', 'PUT');
    expect(JSON.parse(zoom.body!)).toEqual({ percent: 1.25 });
  });

  it('читает счёт, шаблон хостела и масштаб', async () => {
    await expectCall(() => api.invoice(5), '/api/billing/invoices/5');
    await expectCall(() => api.hostelTemplate('7', 3), '/api/dormitories/7/hostels/templates/3');
    await expectCall(
      () => api.tableZoom('people', new AbortController().signal),
      '/api/people/zoom',
    );
  });

  it('удаляет хостел и двигает строку отчёта', async () => {
    const removed = await expectCall(() => api.removeHostel('7', 9, '2026-11-01'), '', 'DELETE');
    expect(removed.url).toBe('/api/dormitories/7/hostels/9?month=2026-11-01');

    const moved = await expectCall(
      () => api.moveReportRow('7', 2, 'up'),
      '/api/dormitories/7/report/rows/2/move',
      'PATCH',
    );
    expect(JSON.parse(moved.body!)).toEqual({ direction: 'up' });
  });

  it('сохраняет одну и несколько ячеек отчёта', async () => {
    const one = await expectCall(
      () => api.saveReportCell('7', 2, '2026-11-02', '8'),
      '/api/dormitories/7/report/rows/2/cells/2026-11-02',
      'PUT',
    );
    expect(JSON.parse(one.body!)).toEqual({ value: '8' });

    const many = await expectCall(
      () =>
        api.saveReportCells('7', [
          { row_id: 2, report_date: '2026-11-02', value: '8' },
          { row_id: 3, report_date: '2026-11-02', value: '9' },
        ]),
      '/api/dormitories/7/report/cells',
      'PUT',
    );
    expect(JSON.parse(many.body!)).toEqual({
      cells: [
        { row_id: 2, report_date: '2026-11-02', value: '8' },
        { row_id: 3, report_date: '2026-11-02', value: '9' },
      ],
    });
  });
});
