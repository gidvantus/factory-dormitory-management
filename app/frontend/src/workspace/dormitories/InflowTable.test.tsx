import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { InflowRow } from '../../api/client';
import { mockTableFetch as mockFetch, simpleRowDeletion } from '../../test/tableColumns';
import { InflowTable } from './InflowTable';
import { SettingsContext } from './settingsContext';

afterEach(() => vi.unstubAllGlobals());

const blank: InflowRow = {
  id: 5,
  settlement_date: null,
  personnel_number: null,
  full_name: null,
  citizenship: null,
  notes: null,
  shift_count: null,
};

describe('Приток', () => {
  it('показывает отмену заселения и последующее удаление в обычном меню действий', async () => {
    let row: InflowRow | null = {
      ...blank,
      full_name: 'Иванов Иван',
      processed_as: 'residents',
      processed_row_id: 15,
    };
    const cancellation = vi.fn();
    const token = 'a'.repeat(64);
    mockFetch((url, init) => {
      if (url.includes('/api/dormitories/7/inflow?') && !init?.method)
        return { status: 200, body: { rows: row ? [row] : [], total: row ? 1 : 0, page: 1 } };
      if (url.endsWith('/inflow/5/settlement/cancel/preview'))
        return {
          status: 200,
          body: {
            preview_token: token,
            deletes: [
              { dormitory_name: 'Северное', table: 'residents', count: 1 },
              { dormitory_name: 'Северное', table: 'advance', count: 1 },
            ],
          },
        };
      if (url.endsWith('/inflow/5/settlement/cancel')) {
        cancellation(JSON.parse(String(init?.body)));
        row = { ...blank, full_name: 'Иванов Иван', processed_as: null };
        return { status: 200, body: row };
      }
      if (url.endsWith('/tables/inflow/rows/5/deletion/preview'))
        return { status: 200, body: simpleRowDeletion('inflow') };
      if (url.endsWith('/tables/inflow/rows/5/deletion') && init?.method === 'POST') {
        row = null;
        return { status: 204 };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    render(
      <SettingsContext.Provider value={{ open: vi.fn(), revision: 0, readOnly: false }}>
        <InflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />
      </SettingsContext.Provider>,
    );
    const settled = await screen.findByTestId('inflow-row-5');
    const actions = within(settled).getByRole('button', { name: 'Действия, строка 5' });
    const statusHeader = screen.getByRole<HTMLTableCellElement>('columnheader', { name: 'Статус' });
    const actionHeader = screen.getByRole<HTMLTableCellElement>('columnheader', {
      name: 'Действия',
    });
    const status = within(settled).getByRole<HTMLTableCellElement>('cell', { name: 'Заселён' });
    expect(status.cellIndex).toBe(statusHeader.cellIndex);
    expect(actions.closest('td')?.cellIndex).toBe(actionHeader.cellIndex);
    expect(actionHeader.cellIndex).not.toBe(statusHeader.cellIndex);
    expect(statusHeader).not.toHaveAttribute('data-table-sortable');
    expect(screen.queryByRole('button', { name: 'Отменить заселение' })).not.toBeInTheDocument();
    await user.click(actions);
    const menu = await screen.findByRole('group', { name: 'Действия, строка 5' });
    await user.click(within(menu).getByRole('button', { name: 'Отменить заселение' }));
    const dialog = await screen.findByRole('dialog', { name: 'Отменить заселение?' });
    expect(await within(dialog).findByText('На аванс (Северное) — 1')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Отменить заселение' }));
    await waitFor(() => expect(cancellation).toHaveBeenCalledWith({ preview_token: token }));
    const pending = await screen.findByTestId('inflow-row-5');
    const pendingActions = within(pending).getByRole('button', { name: 'Действия, строка 5' });
    expect(within(pending).getByRole('cell', { name: 'Ожидает' })).toBeInTheDocument();
    await user.click(pendingActions);
    const pendingMenu = await screen.findByRole('group', { name: 'Действия, строка 5' });
    await user.click(within(pendingMenu).getByRole('button', { name: 'Удалить строку' }));
    const remove = await screen.findByRole('dialog', { name: 'Удалить строку притока?' });
    await user.click(await within(remove).findByRole('button', { name: 'Удалить строку' }));
    await waitFor(() => expect(screen.queryByTestId('inflow-row-5')).not.toBeInTheDocument());
  });

  it('предлагает удалить только строку притока, если связанное проживание проверить нельзя', async () => {
    let row: InflowRow | null = {
      ...blank,
      full_name: 'Иванов Иван',
      processed_as: 'residents',
      processed_row_id: 15,
    };
    const token = 'b'.repeat(64);
    const blockedReason = 'Не удалось однозначно определить связанное проживание.';
    const warning = 'Остальные записи сохранятся. Показатели по Притоку пересчитаются.';
    const deletion = vi.fn();
    mockFetch((url, init) => {
      if (url.includes('/api/dormitories/7/inflow?') && !init?.method)
        return { status: 200, body: { rows: row ? [row] : [], total: row ? 1 : 0, page: 1 } };
      if (url.endsWith('/tables/inflow/rows/5/deletion/preview'))
        return {
          status: 200,
          body: {
            row_label: row?.full_name,
            options: [
              { mode: 'delete', preview_token: null, blocked_reason: blockedReason, effects: [] },
              {
                ...simpleRowDeletion('inflow').options[0],
                mode: 'delete_inflow_only',
                preview_token: token,
                warnings: [warning],
              },
            ],
          },
        };
      if (url.endsWith('/tables/inflow/rows/5/deletion') && init?.method === 'POST') {
        deletion(JSON.parse(String(init.body)));
        row = null;
        return { status: 204 };
      }
      return { status: 404 };
    });

    render(
      <SettingsContext.Provider value={{ open: vi.fn(), revision: 0, readOnly: false }}>
        <InflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />
      </SettingsContext.Provider>,
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Действия, строка 5' }));
    const menu = await screen.findByRole('group', { name: 'Действия, строка 5' });
    await user.click(within(menu).getByRole('button', { name: 'Удалить строку' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Удалить строку притока?' }));
    const inflowOnly = await dialog.findByRole('radio', { name: 'Удалить только строку притока' });
    expect(
      dialog.getByRole('radio', { name: /Удалить строку и связанное проживание/ }),
    ).toBeDisabled();
    expect(dialog.getByText(blockedReason)).toBeVisible();
    expect(inflowOnly).not.toBeChecked();
    expect(dialog.getByRole('button', { name: 'Подтвердить' })).toBeDisabled();

    await user.click(inflowOnly);
    expect(dialog.getByText(warning)).toBeVisible();
    expect(dialog.getByText('Удаление · Приток (Северное) · 1')).toBeVisible();
    expect(deletion).not.toHaveBeenCalled();

    await user.click(dialog.getByRole('button', { name: 'Удалить только строку притока' }));
    await waitFor(() => expect(screen.queryByTestId('inflow-row-5')).not.toBeInTheDocument());
    expect(deletion).toHaveBeenCalledExactlyOnceWith({
      mode: 'delete_inflow_only',
      preview_token: token,
    });
  });

  it('создаёт строку по полям проживающих, сохраняет поля и использует верхний период', async () => {
    let row: InflowRow | null = null;
    const created: { employee_id: string; values: Record<string, unknown> }[] = [];
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/api/dormitories/7/inflow?') && !init?.method) {
        return { status: 200, body: { rows: row ? [row] : [], total: row ? 1 : 0, page: 1 } };
      }
      if (url.includes('/api/personnel/lookup'))
        return {
          status: 200,
          body: {
            items: [
              {
                id: '00000000-0000-4000-8000-000000000001',
                full_name: 'Иванов Иван',
                personnel_number: null,
                phone: '+7 (900) 123-45-67',
              },
            ],
          },
        };
      if (url.includes('/inflow/entry-form?'))
        return {
          status: 200,
          body: {
            schema_token: 'b'.repeat(64),
            month: '2026-10-01',
            hostels: [],
            columns: [
              { id: 1, builtin_key: 'full_name', name: 'ФИО', kind: 'text' },
              { id: 2, builtin_key: 'phone', name: 'Номер телефона', kind: 'text' },
              { id: 3, builtin_key: 'personnel_number', name: 'Т/н', kind: 'text' },
            ].map((column, position) => ({
              ...column,
              table_key: 'residents',
              position,
              archived: false,
              options: [],
            })),
          },
        };
      if (url.endsWith('/inflow/entries') && init?.method === 'POST') {
        const { employee_id, values } = JSON.parse(String(init.body)) as {
          employee_id: string;
          values: Record<string, unknown>;
        };
        created.push({ employee_id, values });
        row = {
          ...blank,
          employee_id,
          full_name: String(values['1'] ?? ''),
          personnel_number: values['3'] ? String(values['3']) : null,
        };
        return {
          status: 201,
          body: row,
        };
      }
      if (url.endsWith('/api/dormitories/7/inflow/5') && init?.method === 'PATCH') {
        row = { ...row!, ...(JSON.parse(String(init.body)) as Partial<InflowRow>) };
        return { status: 200, body: row };
      }
      if (url.endsWith('/tables/inflow/rows/5/deletion/preview'))
        return { status: 200, body: simpleRowDeletion('inflow') };
      if (url.endsWith('/tables/inflow/rows/5/deletion') && init?.method === 'POST') {
        row = null;
        return { status: 204, body: undefined };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    render(<InflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />);
    await user.click(await screen.findByRole('button', { name: /Добавить строку/ }));
    const picker = await screen.findByTestId('employee-picker');
    await user.type(within(picker).getByTestId('employee-picker-search'), 'Иванов');
    await waitFor(() => expect(within(picker).getByTestId('employee-picker-submit')).toBeEnabled());
    await user.click(within(picker).getByTestId('employee-picker-submit'));
    const tableRow = await screen.findByTestId('inflow-row-5');
    expect(created).toEqual([
      {
        employee_id: '00000000-0000-4000-8000-000000000001',
        values: { '1': 'Иванов Иван', '2': '+7 (900) 123-45-67', '3': null },
      },
    ]);
    expect(within(screen.getByRole('table')).getAllByRole('columnheader')).toHaveLength(11);
    expect(
      within(tableRow).queryByRole('button', { name: 'Редактировать ФИО, строка 5' }),
    ).not.toBeInTheDocument();
    expect(within(tableRow).queryByLabelText('ФИО, строка 5')).not.toBeInTheDocument();
    fireEvent.change(within(tableRow).getByLabelText('Дата заселения, строка 5'), {
      target: { value: '2026-10-07' },
    });
    expect(within(tableRow).getByRole('link', { name: 'Иванов Иван' })).toBeInTheDocument();
    await user.type(within(tableRow).getByLabelText('Кол-во смен, строка 5'), '10x');
    expect(within(tableRow).getByLabelText('Кол-во смен, строка 5')).toHaveValue('10');
    await user.tab();
    await waitFor(() => expect((row as InflowRow | null)?.shift_count).toBe(10));
    expect((row as InflowRow | null)?.full_name).toBe('Иванов Иван');
    await user.click(within(tableRow).getByRole('button', { name: 'Удалить строку' }));
    const dialog = screen.getByRole('dialog', { name: 'Удалить строку притока?' });
    await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
    expect(screen.getByTestId('inflow-row-5')).toBeInTheDocument();
    await user.click(within(tableRow).getByRole('button', { name: 'Удалить строку' }));
    await user.click(
      await within(screen.getByRole('dialog')).findByRole('button', { name: 'Удалить строку' }),
    );
    await waitFor(() => expect(screen.queryByTestId('inflow-row-5')).not.toBeInTheDocument());
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('from=2026-10-01&to=2026-10-31')),
    ).toBe(true);
  });
});
