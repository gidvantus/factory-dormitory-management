import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { InflowRow, SettlementCancellationPreview } from '../../api/client';
import { CancelSettlementDialog } from './CancelSettlementDialog';

const row: InflowRow = {
  id: 5,
  full_name: 'Иванов Иван',
  settlement_date: '2026-12-06',
  personnel_number: null,
  citizenship: null,
  notes: null,
  shift_count: null,
  processed_as: 'residents',
  processed_row_id: 15,
};

afterEach(() => vi.restoreAllMocks());

it.each<{ scenario: string; deletes: SettlementCancellationPreview['deletes']; labels: string[] }>([
  { scenario: 'с уже удалённым оттоком', deletes: [], labels: [] },
  {
    scenario: 'со строкой в оттоке',
    deletes: [{ dormitory_name: 'Северное', table: 'outflow', count: 1 }],
    labels: ['Отток (Северное) — 1'],
  },
])('подтверждает отмену закрытого заселения $scenario', async ({ deletes, labels }) => {
  const preview_token = 'a'.repeat(64);
  vi.spyOn(api, 'previewSettlementCancellation').mockResolvedValue({ preview_token, deletes });
  const updated = { ...row, processed_as: null, processed_row_id: null };
  const cancel = vi.spyOn(api, 'cancelInflowSettlement').mockResolvedValue(updated);
  const onCancelled = vi.fn();
  const user = userEvent.setup();

  render(
    <CancelSettlementDialog
      dormitoryId="7"
      row={row}
      onClose={vi.fn()}
      onCancelled={onCancelled}
    />,
  );

  const dialog = within(screen.getByRole('dialog', { name: 'Отменить заселение?' }));
  expect(await dialog.findByText(/исключён из истории/)).toHaveTextContent('«Общего отчёта»');
  expect(dialog.queryAllByRole('listitem').map((item) => item.textContent)).toEqual(labels);
  await user.click(dialog.getByRole('button', { name: 'Отменить заселение' }));
  expect(cancel).toHaveBeenCalledWith('7', row.id, preview_token);
  expect(onCancelled).toHaveBeenCalledWith(updated);
});
