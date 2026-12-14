import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api, ApiError } from '../../api/client';
import type { OutflowRow } from '../../api/client';
import { mockTableFetch as mockFetch, simpleRowDeletion } from '../../test/tableColumns';
import { OutflowTable } from './OutflowTable';
import { SettingsContext } from './settingsContext';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const blank: OutflowRow = {
  id: 8,
  departure_date: null,
  personnel_number: null,
  full_name: null,
  shift_start: null,
  reason: null,
  notes: null,
  additional_info: null,
};

describe('Отток', () => {
  it('создаёт строку по карточке, сохраняет поля и удаляет после подтверждения', async () => {
    let row: OutflowRow | null = null;
    const employee = {
      id: '00000000-0000-4000-8000-000000000001',
      full_name: 'Иванов Иван',
      personnel_number: 'T-8',
      phone: null,
      identity_status: 'confirmed',
      member_ids: ['00000000-0000-4000-8000-000000000001'],
      current: [],
      sources: [],
      history_dormitory_ids: [7],
      variants: {},
    };
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/api/dormitories/7/outflow?') && !init?.method)
        return { status: 200, body: row ? [row] : [] };
      if (url.includes('/api/personnel/lookup?'))
        return {
          status: 200,
          body: { items: [employee], total: 1, page: 1, per_page: 20, pages: 1 },
        };
      if (url.endsWith('/api/personnel/rows') && init?.method === 'POST') {
        row = {
          ...blank,
          employee_id: employee.id,
          full_name: employee.full_name,
          personnel_number: employee.personnel_number,
        };
        return {
          status: 201,
          body: { row_id: 8, employee_id: employee.id },
        };
      }
      if (url.endsWith('/api/dormitories/7/outflow/8') && init?.method === 'PATCH') {
        row = { ...row!, ...(JSON.parse(String(init.body)) as Partial<OutflowRow>) };
        return { status: 200, body: row };
      }
      if (url.endsWith('/tables/outflow/rows/8/deletion/preview'))
        return { status: 200, body: simpleRowDeletion('outflow') };
      if (url.endsWith('/tables/outflow/rows/8/deletion') && init?.method === 'POST') {
        row = null;
        return { status: 204, body: undefined };
      }
      return { status: 404, body: {} };
    });
    const user = userEvent.setup();
    render(<OutflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />);
    await user.click(await screen.findByRole('button', { name: /Добавить строку/ }));
    const picker = await screen.findByTestId('employee-picker');
    await user.type(within(picker).getByTestId('employee-picker-search'), 'Иванов');
    await waitFor(() => expect(within(picker).getByText('Иванов Иван')).toBeInTheDocument());
    await user.click(within(picker).getByTestId('employee-picker-submit'));
    const tableRow = await screen.findByTestId('outflow-row-8');
    expect(within(screen.getByRole('table')).getAllByRole('columnheader')).toHaveLength(9);
    expect(within(tableRow).getByRole('link', { name: 'Иванов Иван' })).toBeInTheDocument();
    expect(
      within(tableRow).queryByRole('textbox', { name: 'ФИО, строка 8' }),
    ).not.toBeInTheDocument();
    expect(within(tableRow).getByText('T-8')).toBeInTheDocument();
    fireEvent.change(within(tableRow).getByLabelText('Дата выезда, строка 8'), {
      target: { value: '2026-10-15' },
    });
    fireEvent.change(within(tableRow).getByLabelText('Начало вахты, строка 8'), {
      target: { value: '2026-09-01' },
    });
    await user.type(within(tableRow).getByLabelText('Причина, строка 8'), 'Завершил вахту');
    await user.tab();
    await user.type(within(tableRow).getByLabelText('Доп. информация, строка 8'), 'Возврат домой');
    await user.tab();
    await waitFor(() => expect((row as OutflowRow | null)?.additional_info).toBe('Возврат домой'));
    expect(within(tableRow).getByRole('button', { name: 'Выселение' })).toBeEnabled();
    await user.click(within(tableRow).getByRole('button', { name: 'Удалить строку' }));
    const dialog = screen.getByRole('dialog', { name: 'Удалить строку оттока?' });
    await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
    expect(screen.getByTestId('outflow-row-8')).toBeInTheDocument();
    await user.click(within(tableRow).getByRole('button', { name: 'Удалить строку' }));
    await user.click(
      await within(screen.getByRole('dialog')).findByRole('button', { name: 'Удалить строку' }),
    );
    await waitFor(() => expect(screen.queryByTestId('outflow-row-8')).not.toBeInTheDocument());
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('from=2026-10-01&to=2026-10-31')),
    ).toBe(true);
  });

  it('сохраняет отметку выселения и действие удаления при повторной загрузке', async () => {
    let row: OutflowRow = { ...blank, full_name: 'Иванов Иван', employee_id: 'person' };
    mockFetch((url) =>
      url.includes('/outflow?') ? { status: 200, body: [row] } : { status: 404 },
    );
    const preview = vi
      .spyOn(api, 'previewOutflowEviction')
      .mockResolvedValue({ preview_token: 'a'.repeat(64) });
    const evict = vi
      .spyOn(api, 'evictOutflowEmployee')
      .mockRejectedValueOnce(new ApiError(503, 'Не удалось сохранить'))
      .mockImplementation(async () => {
        row = { ...row, evicted_at: '2026-10-14T10:00:00Z' };
        return row;
      });
    const renderTable = () =>
      render(
        <SettingsContext.Provider value={{ open: vi.fn(), revision: 0, readOnly: false }}>
          <OutflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />
        </SettingsContext.Provider>,
      );
    const view = renderTable();
    const user = userEvent.setup();
    const source = await screen.findByTestId('outflow-row-8');
    await user.click(within(source).getByRole('button', { name: 'Действия, строка 8' }));
    await user.click(screen.getByRole('button', { name: 'Выселение' }));
    let dialog = await screen.findByRole('dialog', { name: 'Выселение сотрудника' });
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Подтвердить' })).toBeEnabled(),
    );
    expect(dialog).toHaveTextContent('Выселить сотрудника «Иванов Иван»?');
    expect(evict).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
    expect(evict).not.toHaveBeenCalled();
    await user.click(within(source).getByRole('button', { name: 'Действия, строка 8' }));
    await user.click(screen.getByRole('button', { name: 'Выселение' }));
    dialog = await screen.findByRole('dialog', { name: 'Выселение сотрудника' });
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Подтвердить' })).toBeEnabled(),
    );
    await user.click(within(dialog).getByRole('button', { name: 'Подтвердить' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Не удалось сохранить');
    expect(source).not.toHaveTextContent('Выселен');
    await user.click(within(dialog).getByRole('button', { name: 'Подтвердить' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(source).toHaveTextContent('Выселен');
    expect(within(source).getByRole('button', { name: 'Действия, строка 8' })).toBeVisible();
    expect(evict).toHaveBeenLastCalledWith('7', 8, 'a'.repeat(64));
    expect(preview).toHaveBeenCalledTimes(2);
    view.unmount();
    renderTable();
    const loaded = await screen.findByTestId('outflow-row-8');
    expect(loaded).toHaveTextContent('Выселен');
    expect(within(loaded).getByRole('button', { name: 'Действия, строка 8' })).toBeVisible();
  });

  it('показывает для перевода отметку о выезде и меню с удалением строки', async () => {
    const transferred: OutflowRow = { ...blank, is_transfer_departure: true };
    const manual: OutflowRow = { ...blank, id: 9 };
    mockFetch((url) =>
      url.includes('/outflow?') ? { status: 200, body: [transferred, manual] } : { status: 404 },
    );
    const user = userEvent.setup();
    render(
      <SettingsContext.Provider value={{ open: vi.fn(), revision: 0, readOnly: false }}>
        <OutflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />
      </SettingsContext.Provider>,
    );
    const transferRow = await screen.findByTestId('outflow-row-8');
    expect(transferRow).toHaveTextContent('Выезд по переводу');
    await user.click(within(transferRow).getByRole('button', { name: 'Действия, строка 8' }));
    const menu = screen.getByRole('group', { name: 'Действия, строка 8' });
    expect(within(menu).queryByRole('button', { name: 'Выселение' })).not.toBeInTheDocument();
    expect(within(menu).getByRole('button', { name: 'Удалить строку' })).toBeEnabled();
    await user.keyboard('{Escape}');
    await user.click(
      within(screen.getByTestId('outflow-row-9')).getByRole('button', {
        name: 'Действия, строка 9',
      }),
    );
    expect(
      within(screen.getByRole('group', { name: 'Действия, строка 9' })).getByRole('button', {
        name: 'Выселение',
      }),
    ).toBeEnabled();
  });

  it('показывает последствия обоих действий и повторно проверяет записи после конфликта', async () => {
    let rows = [{ ...blank, full_name: 'Иванов Иван', evicted_at: '2026-10-14T10:00:00Z' }];
    let revision = 'a';
    const applied = vi.fn();
    mockFetch((url, init) => {
      if (url.includes('/outflow?')) return { status: 200, body: rows };
      if (url.endsWith('/tables/outflow/rows/8/deletion/preview')) {
        return {
          status: 200,
          body: {
            row_label: 'Иванов Иван',
            options: [
              {
                mode: 'cancel_departure',
                preview_token: revision.repeat(64),
                effects: [
                  {
                    table: 'residents',
                    dormitory_name: 'Северное',
                    count: 1,
                    operation: 'restore',
                  },
                ],
                warnings: ['Ранее удалённые выплаты требуют проверки.'],
              },
              {
                mode: 'delete_stay',
                preview_token: 'd'.repeat(64),
                effects: [
                  {
                    table: 'resident_history',
                    dormitory_name: 'Северное',
                    count: 1,
                    operation: 'delete',
                    from_date: '2026-10-01',
                    to_date: '2026-10-14',
                  },
                ],
              },
            ],
          },
        };
      }
      if (url.endsWith('/tables/outflow/rows/8/deletion') && init?.method === 'POST') {
        applied(JSON.parse(String(init.body)));
        if (revision === 'a') {
          revision = 'b';
          return { status: 409, body: { detail: 'Связанные записи изменились.' } };
        }
        rows = [];
        return { status: 204 };
      }
      return { status: 404 };
    });
    render(
      <SettingsContext.Provider value={{ open: vi.fn(), revision: 0, readOnly: false }}>
        <OutflowTable dormitoryId="7" range={{ from: '2026-10-01', to: '2026-10-31' }} />
      </SettingsContext.Provider>,
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Действия, строка 8' }));
    const menu = await screen.findByRole('group', { name: 'Действия, строка 8' });
    await user.click(within(menu).getByRole('button', { name: 'Удалить строку' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Удалить строку оттока?' }));
    const restore = await dialog.findByRole('radio', { name: 'Отменить выезд' });
    expect(dialog.getByRole('button', { name: 'Подтвердить' })).toBeDisabled();
    await user.click(dialog.getByRole('radio', { name: 'Удалить проживание целиком' }));
    expect(dialog.getByText(/История проживания/)).toHaveTextContent('01.10.2026 — 14.10.2026');
    expect(applied).not.toHaveBeenCalled();
    await user.click(restore);
    expect(dialog.getByText(/Восстановление · Проживающие/)).toBeInTheDocument();
    expect(dialog.getByText('Ранее удалённые выплаты требуют проверки.')).toBeInTheDocument();
    await user.click(dialog.getByRole('button', { name: 'Отменить выезд' }));
    expect(await dialog.findByRole('alert')).toHaveTextContent('Связанные записи изменились.');
    const renewed = await dialog.findByRole('radio', { name: 'Отменить выезд' });
    expect(renewed).not.toBeChecked();
    await user.click(renewed);
    await user.click(dialog.getByRole('button', { name: 'Отменить выезд' }));
    await waitFor(() => expect(screen.queryByTestId('outflow-row-8')).not.toBeInTheDocument());
    expect(applied.mock.calls).toEqual([
      [{ mode: 'cancel_departure', preview_token: 'a'.repeat(64) }],
      [{ mode: 'cancel_departure', preview_token: 'b'.repeat(64) }],
    ]);
  });
});
