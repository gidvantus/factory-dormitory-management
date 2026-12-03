import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, api } from '../../api/client';
import type { CatalogDormitory, DashboardLayout, WidgetResult } from '../../api/dashboardBlocks';
import { WidgetDialog } from './WidgetDialog';

afterEach(() => vi.restoreAllMocks());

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
        rows: [
          { id: 10, name: 'Выход Итого' },
          { id: 11, name: 'Выход М' },
        ],
        columns: [],
        hostels: [],
      },
      {
        key: 'places',
        name: 'Размещение персонала',
        kind: 'places',
        rows: [],
        columns: [],
        hostels: [{ id: 4, name: 'Корпус' }],
      },
      {
        key: 'residents',
        name: 'Проживающие',
        kind: 'table',
        rows: [],
        columns: [
          {
            id: 21,
            table_key: 'residents',
            builtin_key: null,
            name: 'Пол',
            kind: 'select',
            position: 0,
            options: [{ id: 'm', label: 'М', archived: false }],
            archived: false,
          },
          {
            id: 22,
            table_key: 'residents',
            builtin_key: null,
            name: 'Дата',
            kind: 'date',
            position: 1,
            options: [],
            archived: false,
          },
          {
            id: 23,
            table_key: 'residents',
            builtin_key: null,
            name: 'Оплата',
            kind: 'number',
            position: 2,
            options: [],
            archived: false,
          },
        ],
        hostels: [],
      },
    ],
  },
];

const range = { from: '2026-11-01', to: '2026-11-03' };

const previewResult: WidgetResult = {
  id: 0,
  value: 5,
  items: [{ label: 'Северное', value: 5, is_archived: false }],
  errors: [],
  daily: [],
  series: [],
};

function mount(overrides: Partial<Parameters<typeof WidgetDialog>[0]> = {}) {
  const onSaved = vi.fn();
  const onClose = vi.fn();
  const onRefresh = vi.fn();
  render(
    <WidgetDialog
      initial={null}
      revision={2}
      range={range}
      onClose={onClose}
      onSaved={onSaved}
      onRefresh={onRefresh}
      {...overrides}
    />,
  );
  return { onSaved, onClose, onRefresh };
}

async function fillValidWidget(user: ReturnType<typeof userEvent.setup>): Promise<void> {
  await user.type(screen.getByLabelText('Название блока'), 'Проживающие');
  await user.selectOptions(await screen.findByLabelText('Строка отчёта — Северное'), '10');
}

describe('WidgetDialog', () => {
  it('загружает источники и сохраняет корректный блок', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    const layout: DashboardLayout = { revision: 3, order: [], hidden: [], blocks: [] };
    const save = vi.spyOn(api, 'saveDashboardBlock').mockResolvedValue(layout);
    const { onSaved } = mount();
    const user = userEvent.setup();

    expect(await screen.findByText('Северное')).toBeInTheDocument();
    await fillValidWidget(user);
    await user.click(screen.getByRole('button', { name: 'Добавить блок' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(layout));
    expect(save).toHaveBeenCalledWith(
      2,
      expect.objectContaining({
        name: 'Проживающие',
        sources: [expect.objectContaining({ kind: 'report', dormitory_id: 1, row_id: 10 })],
      }),
      undefined,
    );
  });

  it('объясняет, что не хватает названия и источника', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    mount();
    const user = userEvent.setup();
    await screen.findByText('Северное');

    await user.click(screen.getByRole('button', { name: 'Добавить блок' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Укажите название блока.');

    await user.type(screen.getByLabelText('Название блока'), 'Без строки');
    await user.click(screen.getByRole('button', { name: 'Добавить блок' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Настройте источники: Северное');
  });

  it('показывает ошибку загрузки и повторяет запрос', async () => {
    const sources = vi
      .spyOn(api, 'dashboardSources')
      .mockRejectedValueOnce(new ApiError(500, 'Источники недоступны'))
      .mockResolvedValueOnce(catalog);
    mount();
    const user = userEvent.setup();

    expect(await screen.findByRole('alert')).toHaveTextContent('Источники недоступны');
    await user.click(screen.getByRole('button', { name: 'Повторить загрузку' }));

    expect(await screen.findByText('Северное')).toBeInTheDocument();
    expect(sources).toHaveBeenCalledTimes(2);
  });

  it('показывает общий текст, если загрузка упала не ApiError', async () => {
    vi.spyOn(api, 'dashboardSources').mockRejectedValue(new Error('network'));

    mount();

    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить источники.');
  });

  it('после 409 предлагает обновить данные и не теряет введённое', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    vi.spyOn(api, 'saveDashboardBlock').mockRejectedValue(
      new ApiError(409, 'Блок уже изменён другим пользователем.'),
    );
    const { onRefresh } = mount();
    const user = userEvent.setup();
    await screen.findByText('Северное');
    await fillValidWidget(user);
    await user.click(screen.getByRole('button', { name: 'Добавить блок' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Блок уже изменён');
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText('Название блока')).toHaveValue('Проживающие');
  });

  it('проверяет расчёт и показывает предпросмотр без сохранения', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    const preview = vi.spyOn(api, 'previewDashboardBlock').mockResolvedValue(previewResult);
    const { onSaved } = mount();
    const user = userEvent.setup();
    await screen.findByText('Северное');
    await fillValidWidget(user);

    await user.click(screen.getByRole('button', { name: 'Проверить расчёт' }));

    expect(await screen.findByText('Предпросмотр: 5')).toBeInTheDocument();
    expect(preview).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'Проживающие' }),
      range.from,
      range.to,
    );
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('переключает отображение и показывает поля сводного отчёта', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    mount();
    const user = userEvent.setup();
    await screen.findByText('Северное');

    await user.selectOptions(screen.getByLabelText('Отображение'), 'summary');

    expect(screen.getByLabelText('Данные в отчёте')).toBeInTheDocument();
    expect(screen.getByLabelText('Название блока')).toHaveValue('');
  });

  it('показывает пустой каталог', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue([]);

    mount();

    expect(
      await screen.findByText(
        'Нет действующих общежитий. Создайте общежитие или восстановите его из архива.',
      ),
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId('dashboard-widget-dialog')).queryByText('Северное'),
    ).toBeNull();
  });

  it('настраивает табличный источник: таблицу, столбцы и условие', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    mount();
    const user = userEvent.setup();
    await screen.findByText('Северное');

    await user.selectOptions(screen.getByLabelText('Источник данных'), 'table');
    await user.selectOptions(screen.getByLabelText('Таблица — Северное'), 'residents');
    await user.selectOptions(screen.getByLabelText('Что считать'), 'sum');
    await user.selectOptions(screen.getByLabelText('Числовой столбец — Северное'), '23');
    await user.selectOptions(screen.getByLabelText('Дата для расчёта — Северное'), '22');
    await user.selectOptions(screen.getByLabelText('Отображение'), 'list');
    await user.selectOptions(screen.getByLabelText('Группировка списка'), 'value');

    await user.click(screen.getByLabelText('Условие отбора — Северное'));
    expect(screen.getByLabelText('Столбец условия — Северное')).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Столбец условия — Северное'), '21');
    await user.selectOptions(screen.getByLabelText('Условие — Северное'), 'not_empty');
    expect(screen.getByLabelText('Столбец условия — Северное')).toHaveValue('21');
  });

  it('настраивает показатель размещения и хостел', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    mount();
    const user = userEvent.setup();
    await screen.findByText('Северное');

    await user.selectOptions(screen.getByLabelText('Источник данных'), 'places');

    expect(screen.getByLabelText('Показатель — Северное')).toHaveValue('paid_total');
    await user.selectOptions(screen.getByLabelText('Показатель — Северное'), 'residents_total');
    await user.selectOptions(screen.getByLabelText('Хостел — Северное'), '4');
    expect(screen.getByLabelText('Хостел — Северное')).toHaveValue('4');
  });

  it('подбирает источник по первому общежитию и отключает общий подбор', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    mount();
    const user = userEvent.setup();
    await screen.findByText('Северное');
    await fillValidWidget(user);

    await user.click(screen.getByRole('button', { name: 'Подобрать по первому общежитию' }));
    expect(screen.getByLabelText('Название блока')).toHaveValue('Проживающие');

    await user.click(screen.getByLabelText('Учитывать все общежития, включая новые'));
    expect(screen.queryByText('Настроить источник')).not.toBeInTheDocument();
  });

  it('показывает предпросмотр списка с ошибками источника', async () => {
    vi.spyOn(api, 'dashboardSources').mockResolvedValue(catalog);
    vi.spyOn(api, 'previewDashboardBlock').mockResolvedValue({
      ...previewResult,
      items: [
        { label: 'Северное', value: 7, is_archived: false },
        { label: 'Южное', value: null, is_archived: true },
      ],
      errors: ['Нет строк за период'],
    });
    mount();
    const user = userEvent.setup();
    await screen.findByText('Северное');
    await fillValidWidget(user);
    await user.selectOptions(screen.getByLabelText('Отображение'), 'list');

    await user.click(screen.getByRole('button', { name: 'Проверить расчёт' }));

    expect(await screen.findByText('Северное: 7')).toBeInTheDocument();
    expect(screen.getByText('Нет строк за период')).toBeInTheDocument();
  });
});
