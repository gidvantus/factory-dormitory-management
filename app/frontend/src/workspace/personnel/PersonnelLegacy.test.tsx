import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';

import { personnelApi } from '../../api/personnel';
import type { LegacyReport } from '../../api/personnel';
import { PersonnelLegacy } from './PersonnelLegacy';

afterEach(() => vi.restoreAllMocks());

const report: LegacyReport = {
  generated_at: '2026-12-10T10:00:00Z',
  summary: {
    total: 2,
    with_number: 1,
    without_number: 1,
    ready: 1,
    missing_number: 1,
    unknown_number: 0,
    ambiguous_number: 0,
  },
  items: [
    {
      table_key: 'residents',
      source_name: 'Проживающие',
      row_id: 5,
      dormitory_id: 1,
      dormitory_name: 'Индилайн',
      full_name: 'Иванов Иван',
      personnel_number: 'A-1',
      phone: null,
      status: 'ready',
      candidates: [{ id: 'emp-1', full_name: 'Иванов Иван', personnel_number: 'A-1' }],
    },
    {
      table_key: 'archive',
      source_name: 'Архив',
      row_id: 6,
      dormitory_id: 1,
      dormitory_name: 'Индилайн',
      full_name: null,
      personnel_number: null,
      phone: null,
      status: 'missing_number',
      candidates: [],
    },
  ],
  total: 2,
  page: 1,
  per_page: 100,
  pages: 1,
};

it('показывает отчёт и результат проверки привязки', async () => {
  vi.spyOn(personnelApi, 'legacy').mockResolvedValue(report);
  const backfill = vi.spyOn(personnelApi, 'backfillLegacy').mockResolvedValue({
    dry_run: true,
    linked: 1,
    skipped_missing: 1,
    skipped_unknown: 0,
    skipped_ambiguous: 0,
    items: [],
  });
  render(<PersonnelLegacy />);

  expect(await screen.findByText('Старые строки без карточки')).toBeInTheDocument();
  expect(screen.getByTestId('legacy-row-residents-5')).toHaveTextContent('Иванов Иван');
  expect(screen.getByTestId('legacy-summary')).toHaveTextContent('С номером: 1');
  expect(screen.getByTestId('legacy-summary')).toHaveTextContent('Без номера: 1');

  await userEvent.click(screen.getByTestId('legacy-dry-run'));
  await waitFor(() => expect(backfill).toHaveBeenCalledWith(true));
  expect(await screen.findByTestId('legacy-result')).toHaveTextContent('связано 1');
});

it('показывает пустое состояние и переживает ошибку', async () => {
  vi.spyOn(personnelApi, 'legacy').mockRejectedValueOnce(new Error('boom'));
  const { rerender } = render(<PersonnelLegacy />);
  expect(await screen.findByTestId('legacy-error')).toBeInTheDocument();

  vi.spyOn(personnelApi, 'legacy').mockResolvedValue({ ...report, items: [], total: 0, pages: 0 });
  rerender(<PersonnelLegacy />);
  await userEvent.click(screen.getByText('Обновить'));
  expect(await screen.findByTestId('legacy-empty')).toBeInTheDocument();
});
