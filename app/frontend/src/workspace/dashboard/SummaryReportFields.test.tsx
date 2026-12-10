import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';

import { api } from '../../api/client';
import { DEFAULT_LAYOUT } from '../../api/dashboardBlocks';
import { WidgetDialog } from './WidgetDialog';

afterEach(() => vi.restoreAllMocks());

it('сохраняет выбранный вид сводного отчёта и восстанавливает его при редактировании', async () => {
  vi.spyOn(api, 'dashboardSources').mockResolvedValue([
    {
      id: 1,
      name: 'Северное',
      is_archived: false,
      sources: [
        {
          key: 'report',
          name: 'Общий отчёт',
          kind: 'report',
          columns: [],
          hostels: [],
          rows: [{ id: 10, name: 'Проживает' }],
        },
      ],
    },
  ]);
  const save = vi.spyOn(api, 'saveDashboardBlock').mockResolvedValue(DEFAULT_LAYOUT);
  const user = userEvent.setup();
  const props = {
    revision: 3,
    range: { from: '2026-10-01', to: '2026-10-31' },
    onClose: vi.fn(),
    onSaved: vi.fn(),
  };
  const dialog = render(<WidgetDialog {...props} initial={null} />);

  await user.type(screen.getByLabelText('Название блока'), 'Сводный');
  await user.selectOptions(screen.getByLabelText('Отображение'), 'summary');
  const view = screen.getByLabelText('Данные в отчёте');
  expect(view).toHaveValue('totals');
  expect(screen.getByRole('option', { name: 'Только итоги' })).toHaveProperty('selected', true);
  await user.selectOptions(view, 'Календарная таблица');
  expect(view).toHaveValue('daily');
  await user.selectOptions(view, 'Сводка с раскрытием');
  await user.click(await screen.findByRole('checkbox', { name: 'Проживает' }));
  await user.click(screen.getByRole('button', { name: 'Добавить блок' }));
  await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith(DEFAULT_LAYOUT));
  expect(save).toHaveBeenCalledWith(
    props.revision,
    expect.objectContaining({ summary: expect.objectContaining({ view: 'expandable' }) }),
    undefined,
  );

  const savedConfig = save.mock.calls[0][1];
  dialog.unmount();
  render(<WidgetDialog {...props} initial={{ id: 17, config: savedConfig }} />);
  expect(await screen.findByRole('checkbox', { name: 'Проживает' })).toBeChecked();
  expect(screen.getByLabelText('Данные в отчёте')).toHaveValue('expandable');
});
