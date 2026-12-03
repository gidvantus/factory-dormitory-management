import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { TableColumn } from '../../api/client';
import type { CatalogDormitory } from '../../api/dashboardBlocks';
import { statisticsApi } from '../../api/statistics';
import type { StatisticsBlock, StatisticsResult } from '../../api/statistics';
import { StatisticsEditor } from './StatisticsEditor';

afterEach(() => vi.restoreAllMocks());

function tableColumns(base: number): TableColumn[] {
  return [
    {
      id: base + 1,
      table_key: 'custom_1',
      builtin_key: null,
      name: 'Оплата',
      kind: 'number',
      position: 0,
      options: [],
      archived: false,
    },
    {
      id: base + 2,
      table_key: 'custom_1',
      builtin_key: null,
      name: 'Дата',
      kind: 'date',
      position: 1,
      options: [],
      archived: false,
    },
    {
      id: base + 3,
      table_key: 'custom_1',
      builtin_key: null,
      name: 'Пол',
      kind: 'select',
      position: 2,
      options: [{ id: 'm', label: 'М', archived: false }],
      archived: false,
    },
    {
      id: base + 4,
      table_key: 'custom_1',
      builtin_key: null,
      name: 'Активен',
      kind: 'checkbox',
      position: 3,
      options: [],
      archived: false,
    },
  ];
}

const catalog: CatalogDormitory[] = [
  {
    id: 1,
    name: 'Северное',
    is_archived: false,
    sources: [
      {
        key: 'report',
        name: 'Общий отчёт',
        kind: 'report',
        rows: [{ id: 10, name: 'Выход Итого' }],
        columns: [],
        hostels: [],
      },
      {
        key: 'places',
        name: 'Размещение',
        kind: 'places',
        rows: [],
        columns: [],
        hostels: [
          { id: 2, name: 'Корпус' },
          { id: 3, name: 'Второй' },
        ],
      },
      {
        key: 'custom_1',
        name: 'Смена',
        kind: 'table',
        rows: [],
        columns: tableColumns(20),
        hostels: [],
      },
    ],
  },
  {
    id: 2,
    name: 'Южное',
    is_archived: true,
    sources: [
      {
        key: 'report',
        name: 'Общий отчёт',
        kind: 'report',
        rows: [{ id: 11, name: 'Выход Итого' }],
        columns: [],
        hostels: [],
      },
      {
        key: 'custom_1',
        name: 'Смена',
        kind: 'table',
        rows: [],
        columns: tableColumns(30),
        hostels: [],
      },
    ],
  },
];

const range = { from: '2026-11-01', to: '2026-11-03' };
const result: StatisticsResult = {
  id: 'b',
  value: 5,
  items: [],
  daily: [],
  errors: ['Часть данных недоступна'],
};

function blockWithTable(allDormitories = false): StatisticsBlock {
  return {
    id: 'b',
    name: 'Смена',
    display: 'table',
    aggregation: 'sum',
    breakdown: 'date',
    selected_dormitory_ids: [1],
    query: {
      name: 'Смена',
      display: 'chart',
      chart_mode: 'dormitories',
      source_kind: 'table',
      period: 'range',
      operation: 'sum',
      grouping: 'dormitory',
      all_dormitories: allDormitories,
      excluded_dormitory_ids: [],
      selected_dormitory_ids: [1],
      sources: [
        {
          kind: 'table',
          dormitory_id: 1,
          table_key: 'custom_1',
          value_column_id: 21,
          date_column_id: 22,
          group_column_id: null,
          filter: null,
        },
      ],
    },
  } as StatisticsBlock;
}

function mount(block: StatisticsBlock, overrides: Record<string, unknown> = {}) {
  const onSave = vi.fn(() => Promise.resolve());
  const onCancel = vi.fn();
  const onRefresh = vi.fn();
  render(
    <StatisticsEditor
      initial={block}
      catalog={catalog}
      range={range}
      busy={false}
      onSave={onSave}
      onCancel={onCancel}
      onRefresh={onRefresh}
      {...overrides}
    />,
  );
  return { onSave, onCancel, onRefresh };
}

describe('StatisticsEditor: настройки табличного источника', () => {
  it('показывает поля таблицы и переключает условие отбора', async () => {
    vi.spyOn(statisticsApi, 'preview').mockResolvedValue(result);
    mount(blockWithTable());
    const user = userEvent.setup();

    expect(screen.getByLabelText('Числовой столбец')).toHaveValue('21');
    expect(screen.getByLabelText('Дата для расчёта')).toHaveValue('22');

    await user.selectOptions(screen.getByLabelText('Условие по столбцу'), '23');
    expect(screen.getByLabelText('Условие')).toHaveValue('not_empty');
    await user.selectOptions(screen.getByLabelText('Условие'), 'equals');
    await user.selectOptions(screen.getByLabelText('Значение'), 'm');
    expect(screen.getByLabelText('Значение')).toHaveValue('m');

    await user.selectOptions(screen.getByLabelText('Условие по столбцу'), '24');
    await user.selectOptions(screen.getByLabelText('Условие'), 'equals');
    expect(screen.getByLabelText('Значение')).toHaveValue('true');
    await user.selectOptions(screen.getByLabelText('Значение'), 'false');

    await user.selectOptions(screen.getByLabelText('Условие по столбцу'), '21');
    await user.selectOptions(screen.getByLabelText('Условие'), 'equals');
    await user.type(screen.getByLabelText('Значение'), '100');

    await user.selectOptions(screen.getByLabelText('Условие по столбцу'), '22');
    await user.selectOptions(screen.getByLabelText('Условие'), 'equals');
    expect((screen.getByLabelText('Значение') as HTMLInputElement).type).toBe('date');

    await user.selectOptions(screen.getByLabelText('Условие по столбцу'), '');
    expect(screen.queryByLabelText('Условие')).not.toBeInTheDocument();
  });

  it('переключает операцию, период, разбивку и вид блока', async () => {
    vi.spyOn(statisticsApi, 'preview').mockResolvedValue(result);
    const { onSave } = mount(blockWithTable());
    const user = userEvent.setup();

    await user.selectOptions(screen.getByLabelText('Что считать'), 'count');
    expect(screen.queryByLabelText('Числовой столбец')).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Данные на каждой дате'), 'snapshot');
    expect(screen.getByLabelText('Данные на каждой дате')).toHaveValue('snapshot');

    await user.selectOptions(screen.getByLabelText('Как считать за период'), 'average');
    await user.selectOptions(screen.getByLabelText('Разбивка'), 'dormitory');
    await user.click(screen.getByRole('button', { name: 'Круговой' }));
    expect(screen.getByRole('button', { name: 'Круговой' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    await user.click(screen.getByRole('button', { name: 'Таблица' }));
    expect(screen.getByRole('button', { name: 'Таблица' })).toHaveAttribute('aria-pressed', 'true');

    await waitFor(() => expect(statisticsApi.preview).toHaveBeenCalled());
    expect(onSave).not.toHaveBeenCalled();
  });

  it('показывает ошибку предпросмотра и повторную загрузку источников', async () => {
    vi.spyOn(statisticsApi, 'preview').mockRejectedValue(new ApiError(500, 'Расчёт не удался'));
    const { onRefresh } = mount(blockWithTable());
    const user = userEvent.setup();

    expect(await screen.findByText('Расчёт не удался')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Обновить источники сейчас/ }));
    expect(onRefresh).toHaveBeenCalled();
  });

  it('показывает выпадающие значения места и хостела', async () => {
    vi.spyOn(statisticsApi, 'preview').mockResolvedValue(result);
    const block = blockWithTable();
    block.query = {
      ...block.query,
      source_kind: 'places',
      sources: [{ kind: 'places', dormitory_id: 1, metric: 'residents_total', hostel_id: null }],
    };
    mount(block);
    const user = userEvent.setup();

    expect(screen.getByLabelText('Показатель')).toHaveValue('residents_total');
    await user.selectOptions(screen.getByLabelText('Хостел'), '2');
    expect(screen.getByLabelText('Хостел')).toHaveValue('2');
    await user.selectOptions(screen.getByLabelText('Хостел'), '');
    expect(screen.getByLabelText('Хостел')).toHaveValue('');
  });

  it('переключает общежития и настраивает связь второго общежития вручную', async () => {
    vi.spyOn(statisticsApi, 'preview').mockResolvedValue(result);
    const block = blockWithTable(true);
    block.query.sources = [
      block.query.sources[0],
      {
        kind: 'table',
        dormitory_id: 2,
        table_key: 'custom_1',
        value_column_id: 31,
        date_column_id: 32,
        group_column_id: null,
        filter: null,
      },
    ];
    mount(block);
    const user = userEvent.setup();

    await user.selectOptions(screen.getByLabelText('Общежития'), 'selected');
    expect(screen.getByRole('checkbox', { name: 'Северное' })).toBeInTheDocument();
    await user.click(screen.getByRole('checkbox', { name: 'Южное (Архив)' }));

    const override = screen.getByLabelText('Настроить общежитие');
    await user.selectOptions(override, '2');
    expect(await screen.findByText('Источник задан явно')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Вернуть автоматический подбор' }));
    expect(screen.queryByText('Источник задан явно')).not.toBeInTheDocument();
  });

  it('меняет общежитие-образец и обновляет источник', async () => {
    vi.spyOn(statisticsApi, 'preview').mockResolvedValue(result);
    const block = blockWithTable();
    block.query = {
      ...block.query,
      source_kind: 'report',
      sources: [{ kind: 'report', dormitory_id: 1, row_id: 10 }],
    };
    mount(block);
    const user = userEvent.setup();

    expect(screen.getByLabelText('Строка отчёта')).toHaveValue('10');
    await user.selectOptions(screen.getByLabelText('Строка отчёта'), '10');

    await user.selectOptions(screen.getByLabelText('Общежитие для образца'), '2');
    expect(screen.getByLabelText('Строка отчёта')).toHaveValue('11');
  });

  it('сохраняет блок и подтверждает отмену несохранённых правок', async () => {
    vi.spyOn(statisticsApi, 'preview').mockResolvedValue(result);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { onSave, onCancel } = mount(blockWithTable());
    const user = userEvent.setup();

    await user.clear(screen.getByLabelText('Название блока'));
    await user.type(screen.getByLabelText('Название блока'), 'Новое имя');
    await user.click(screen.getByRole('button', { name: 'Сохранить блок' }));
    expect(onSave).toHaveBeenCalledWith(
      expect.objectContaining({
        name: 'Новое имя',
        query: expect.objectContaining({ name: 'Новое имя' }),
      }),
    );

    await user.click(screen.getByRole('button', { name: 'Отмена' }));
    expect(confirm).toHaveBeenCalled();
    expect(onCancel).toHaveBeenCalled();
  });

  it('не сохраняет блок с пустым названием', async () => {
    vi.spyOn(statisticsApi, 'preview').mockResolvedValue(result);
    mount(blockWithTable());
    const user = userEvent.setup();

    await user.clear(screen.getByLabelText('Название блока'));
    expect(screen.getByRole('button', { name: 'Сохранить блок' })).toBeDisabled();
  });
});
