import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type { Employee, EmployeeDetail, EmployeeProfileContext } from '../../api/personnel';
import { PersonnelProfile } from './PersonnelProfile';

afterEach(() => vi.restoreAllMocks());

const employee: Employee = {
  id: 'e1',
  member_ids: ['e2'],
  identity_status: 'pending',
  full_name: 'Иванов Иван',
  personnel_number: '0007',
  phone: '+7 912 000 00 01',
  current: [
    {
      table_key: 'residents',
      row_id: 10,
      dormitory_id: 1,
      source_name: 'Проживающие',
      values: {
        full_name: 'Иванов Иван',
        personnel_number: '0007',
        phone: '+7 912 000 00 01',
        hostel_name: 'Корпус',
        shift_start: '2026-11-01',
        shift_end: '2026-12-01',
      },
    },
    {
      table_key: 'inflow',
      row_id: 11,
      dormitory_id: 2,
      source_name: 'Приток',
      values: { full_name: 'Иванов Иван' },
    },
  ],
  sources: [],
  history_dormitory_ids: [1],
  variants: { full_name: ['Иванов Иван', 'Иванов И. И.'] },
};

const data: EmployeeProfileContext = {
  dormitories: [
    { id: 1, name: 'Северное', client_name: 'Клиент', is_archived: false },
    { id: 2, name: 'Южное', client_name: 'Клиент', is_archived: false },
  ],
};

const detail: EmployeeDetail = {
  employee_id: 'e1',
  events: [
    {
      id: 2,
      kind: 'inflow',
      title: 'Заселение',
      date: '2026-11-01',
      created_at: '2026-11-01T09:00:00Z',
      actor: 'Оператор',
      dormitory_id: 1,
      source_table: 'residents',
      source_id: 10,
      snapshot: {
        shift_start: '2026-11-01',
        shift_end: '2026-12-01',
        reason: 'Заезд по плану',
        text: 'Комментарий события',
        comment: 'Примечание',
      },
    },
    {
      id: 1,
      kind: 'outflow',
      title: 'Выезд',
      date: '2026-10-01',
      created_at: '2026-10-01T09:00:00Z',
      actor: 'Оператор',
      dormitory_id: 2,
      source_table: 'outflow',
      source_id: 11,
      snapshot: { shift_start: '2026-09-01', departure_date: '2026-10-01' },
    },
  ],
  notes: [
    {
      id: 'n1',
      text: 'Договорились о переносе',
      author: 'Оператор',
      created_at: '2026-11-02T09:00:00Z',
    },
  ],
  merges: [
    {
      id: 'm1',
      source_id: 'e2',
      target_id: 'e1',
      reason: 'Один человек',
      actor: 'Оператор',
      created_at: '2026-11-03T09:00:00Z',
      undone_at: null,
    },
    {
      id: 'm2',
      source_id: 'e3',
      target_id: 'e1',
      reason: 'Отменено',
      actor: 'Оператор',
      created_at: '2026-11-04T09:00:00Z',
      undone_at: '2026-11-05T09:00:00Z',
    },
  ],
};

function renderProfile(overrides: Partial<Parameters<typeof PersonnelProfile>[0]> = {}): {
  onClose: ReturnType<typeof vi.fn>;
  onReload: ReturnType<typeof vi.fn>;
  mutate: ReturnType<typeof vi.fn>;
} {
  const onClose = vi.fn();
  const onReload = vi.fn();
  const mutate = vi.fn(async (action: () => Promise<unknown>): Promise<void> => {
    await action();
  });
  render(
    <PersonnelProfile
      employee={employee}
      data={data}
      loadedDetail={detail}
      tab="overview"
      onClose={onClose}
      mutate={mutate}
      onReload={onReload}
      {...overrides}
    />,
  );
  return { onClose, onReload, mutate };
}

describe('PersonnelProfile', () => {
  it('показывает карточку, текущее проживание и варианты данных', () => {
    renderProfile();

    expect(screen.getByRole('heading', { name: 'Иванов Иван' })).toBeInTheDocument();
    expect(screen.getByText('Личность требует проверки')).toBeInTheDocument();
    expect(screen.getByText(/несколько записей проживания/)).toBeInTheDocument();
    expect(screen.getByText('Другие варианты данных из источников')).toBeInTheDocument();
    expect(screen.getByText('Северное · Проживающие')).toBeInTheDocument();
    expect(screen.getByText('Южное · Приток')).toBeInTheDocument();
  });

  it('открывает историю с событиями, связыванием и отменой объединения', async () => {
    const { mutate } = renderProfile();
    const undo = vi.spyOn(personnelApi, 'undoMerge').mockResolvedValue({ ok: true } as never);
    const user = userEvent.setup();

    await user.click(screen.getByRole('tab', { name: /История/ }));

    expect(screen.getByText('Заселение')).toBeInTheDocument();
    expect(screen.getByText('Заезд по плану')).toBeInTheDocument();
    expect(screen.queryByText('Сводка')).not.toBeInTheDocument();
    expect(screen.getByText('Один человек')).toBeInTheDocument();
    expect(screen.getByText(/Объединение отменено/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Отменить объединение' }));
    expect(mutate).toHaveBeenCalledTimes(1);
    expect(undo).toHaveBeenCalledWith('m1');
  });

  it('показывает периоды вахт и заметки', async () => {
    renderProfile();
    const user = userEvent.setup();

    await user.click(screen.getByRole('tab', { name: 'Вахты' }));
    expect(screen.getByText('Периоды проживания и вахт')).toBeInTheDocument();
    expect(screen.getByText(/1 дек\. 2026 г\./)).toBeInTheDocument();
    expect(screen.getByText(/Оформлен отток/)).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Заметки' }));
    expect(screen.getByText('Договорились о переносе')).toBeInTheDocument();
  });

  it('открывает действия сотрудника', async () => {
    renderProfile();
    const user = userEvent.setup();

    await user.click(screen.getByRole('tab', { name: 'Действия' }));

    expect(screen.getByRole('tabpanel', { name: 'Действия' })).toBeInTheDocument();
  });

  it('показывает ошибку истории и повторяет загрузку', async () => {
    const detailMock = vi
      .spyOn(personnelApi, 'detail')
      .mockRejectedValueOnce(new ApiError(500, 'История недоступна'))
      .mockResolvedValueOnce(detail);
    renderProfile({ loadedDetail: undefined, tab: 'history' });

    expect(await screen.findByRole('alert')).toHaveTextContent('История недоступна');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Повторить загрузку истории' }));
    await waitFor(() => expect(detailMock).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('Заселение')).toBeInTheDocument();
  });

  it('показывает ошибку фонового обновления и повторную загрузку карточки', async () => {
    const { onReload } = renderProfile({ refreshError: 'Связь прервалась' });
    const user = userEvent.setup();

    expect(screen.getByRole('alert')).toHaveTextContent('Связь прервалась');
    await user.click(screen.getByRole('button', { name: 'Повторить загрузку карточки' }));
    expect(onReload).toHaveBeenCalledTimes(1);
  });

  it('без активного проживания объясняет, где искать историю', () => {
    renderProfile({
      employee: { ...employee, current: [] },
    });

    expect(screen.getByText('Сейчас не проживает')).toBeInTheDocument();
    expect(screen.getByText(/Активного проживания нет/)).toBeInTheDocument();
  });
});
