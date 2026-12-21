import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { CustomTab, DormitorySettings } from '../../api/client';
import { CreateCustomTabDialog } from './CreateCustomTabDialog';
import { DormitorySettingsDialog } from './DormitorySettingsDialog';
import { defaultTabOptions } from './customTabOptions';

afterEach(() => vi.restoreAllMocks());

const fields = [
  { id: 'date', label: 'Дата заезда', kind: 'date' },
  { id: 'full_name', label: 'ФИО', kind: 'text' },
  { id: 'person:shifts', label: 'Количество смен', kind: 'number' },
  { id: 'arrival:comment', label: 'Комментарий', kind: 'textarea' },
  { id: 'manager', label: 'Менеджер', kind: 'text' },
  { id: 'status', label: 'Статус', kind: 'text' },
];

const tab: CustomTab = {
  id: 8,
  dormitory_id: 37,
  table_key: 'custom_8',
  name: 'Предприезд',
  table_created: true,
  is_active: true,
  has_data: false,
  delete_block_reason: null,
  options: { ...defaultTabOptions, data_source: 'arrival_plan', arrival_columns: { 3: 'date' } },
};

function snapshot(tabs: CustomTab[]): DormitorySettings {
  return {
    revision: 'a'.repeat(64),
    sections: [],
    tabs,
    rules: [],
    tables: {
      custom_8: [
        {
          id: 3,
          table_key: 'custom_8',
          name: 'Дата',
          kind: 'date',
          builtin_key: null,
          position: 0,
          archived: false,
          options: [],
          used_by: [],
        },
      ],
    },
  };
}

function openSettings(tabs: CustomTab[]): void {
  vi.spyOn(api, 'dormitorySettings').mockResolvedValue(snapshot(tabs));
  render(
    <DormitorySettingsDialog
      dormitoryId="37"
      initialKey="custom_8"
      onClose={vi.fn()}
      onChanged={vi.fn()}
      onOpen={vi.fn()}
    />,
  );
}

it('создаёт вкладку с полями формы заезда без ручного сопоставления', async () => {
  const user = userEvent.setup();
  const onCreated = vi.fn();
  const source = vi.spyOn(api, 'arrivalSourceFields').mockResolvedValue(fields);
  const create = vi.spyOn(api, 'createCustomTab').mockResolvedValue(tab);
  render(<CreateCustomTabDialog dormitoryId="37" onClose={vi.fn()} onCreated={onCreated} />);
  await user.type(screen.getByLabelText('Название вкладки'), tab.name);
  await user.selectOptions(screen.getByLabelText('Источник данных'), 'arrival_plan');
  const list = await screen.findByRole('list', { name: 'Столбцы из плана заездов' });
  expect(source).toHaveBeenCalledWith('37', expect.any(AbortSignal));
  expect(
    within(list)
      .getAllByRole('listitem')
      .map((item) => item.textContent),
  ).toEqual(fields.map((item) => item.label));
  expect(screen.getByText('Приехал')).toBeInTheDocument();
  expect(screen.getByText('Не приехал')).toBeInTheDocument();
  expect(screen.queryByLabelText('Добавить строку')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Удалить строку через «Действия»')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Импорт данных по шаблону')).not.toBeInTheDocument();
  expect(screen.getByLabelText('Выбор периода')).toHaveValue('month');
  await user.selectOptions(screen.getByLabelText('Выбор периода'), 'range');
  await user.click(screen.getByLabelText('Экспорт данных в Excel'));
  await user.click(screen.getByRole('button', { name: 'Создать вкладку' }));
  await waitFor(() => expect(onCreated).toHaveBeenCalledWith(tab));
  expect(create.mock.calls[0][6]).toMatchObject({
    data_source: 'arrival_plan',
    arrival_columns: {},
    add_row: false,
    row_actions: false,
    import_enabled: false,
    export_enabled: false,
    period_mode: 'range',
  });
});

it('при подключении источника убирает ручной конструктор и его несохранённые столбцы', async () => {
  const user = userEvent.setup();
  vi.spyOn(api, 'arrivalSourceFields').mockResolvedValue(fields);
  const save = vi.spyOn(api, 'saveDormitorySettings').mockResolvedValue(snapshot([tab]));
  openSettings([{ ...tab, options: defaultTabOptions }]);
  await user.click(await screen.findByRole('button', { name: '+ Добавить столбец' }));
  await user.selectOptions(screen.getByLabelText('Источник данных'), 'arrival_plan');
  expect(await screen.findByText('Количество смен')).toBeInTheDocument();
  expect(screen.queryByLabelText(/Название столбца/)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '+ Добавить столбец' })).not.toBeInTheDocument();
  expect(screen.queryByText('Связь с персоналом')).not.toBeInTheDocument();
  expect(screen.queryByText('Как заполнять ячейки')).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/Поле плана заездов/)).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Сохранить изменения' }));
  await screen.findByText('Изменения сохранены');
  expect(save.mock.calls[0][1].tables).toEqual([]);
  expect(save.mock.calls[0][1].tabs[0].options?.data_source).toBe('arrival_plan');
  await user.selectOptions(screen.getByLabelText('Источник данных'), 'manual');
  expect(screen.getByLabelText('Название столбца 1')).toBeInTheDocument();
});

it('открывает одно направление для общежития даже при нескольких связанных вкладках', async () => {
  const user = userEvent.setup();
  vi.spyOn(api, 'arrivalSourceFields').mockResolvedValue(fields);
  const standard = vi.spyOn(api, 'transferColumns');
  const load = vi.spyOn(api, 'arrivalInflowMap').mockResolvedValue({
    revision: 'v1',
    fields: [
      {
        id: 'person:shifts',
        kind: 'number',
        label: 'Количество смен',
        target_id: null,
        system: null,
        targets: [{ id: 21, name: 'Смены', kind: 'number' }],
      },
    ],
  });
  const save = vi.spyOn(api, 'saveArrivalInflowMap').mockResolvedValue(undefined);
  openSettings([
    { ...tab, is_group: true },
    { ...tab, id: 9, table_key: 'custom_9', name: 'Заезд', parent_id: 8 },
  ]);
  await user.click(await screen.findByRole('button', { name: 'Настроить перенос в «Приток»' }));
  expect(screen.getByRole('tab', { name: 'Перенос столбцов' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByLabelText('Направление переноса')).toHaveValue('arrival_plan');
  expect(screen.getByRole('option', { name: 'План заездов → Приток' })).toBeInTheDocument();
  const column = await screen.findByLabelText('Столбец Притока для «Количество смен»');
  expect(load).toHaveBeenCalledWith('37', 8, expect.any(AbortSignal));
  await user.selectOptions(column, '21');
  await user.click(screen.getByRole('button', { name: 'Сохранить соответствия' }));
  expect(save).toHaveBeenCalledWith('37', 8, 'v1', { 'person:shifts': 21 });
  expect(await screen.findByText(/Соответствия сохранены/)).toBeInTheDocument();
  expect(standard).not.toHaveBeenCalled();
});

it('показывает настройки переноса только для действующих источников', async () => {
  const user = userEvent.setup();
  vi.spyOn(api, 'arrivalSourceFields').mockResolvedValue(fields);
  openSettings([{ ...tab, is_active: false }]);
  await screen.findByText('Количество смен');
  await user.click(screen.getByRole('tab', { name: 'Перенос столбцов' }));
  expect(screen.queryByRole('option', { name: 'План заездов → Приток' })).not.toBeInTheDocument();
});

it('позволяет повторить загрузку списка после ошибки', async () => {
  const user = userEvent.setup();
  vi.spyOn(api, 'arrivalSourceFields').mockRejectedValueOnce(new Error()).mockResolvedValue(fields);
  openSettings([tab]);
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить поля');
  await user.click(screen.getByRole('button', { name: 'Повторить' }));
  expect(await screen.findByText('Количество смен')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
