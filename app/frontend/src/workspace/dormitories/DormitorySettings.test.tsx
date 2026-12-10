import { createRef } from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type {
  DormitorySettings,
  SettingsColumn,
  StructureTemplateDetail,
  TableColumn,
} from '../../api/client';
import { mockFetch } from '../../test/mockFetch';
import { defaultTabCatalog } from '../../test/tableColumns';
import { DormitorySettingsDialog } from './DormitorySettingsDialog';
import { CreateDormitoryDialog } from './CreateDormitoryDialog';
import {
  ConfiguredCells,
  ConfiguredHeaders,
  ConfiguredTable,
  TableColumnsProvider,
} from './ConfigurableColumns';
import { SettingsContext } from './settingsContext';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function snapshot(): DormitorySettings {
  return {
    revision: 'a'.repeat(64),
    sections: [
      {
        key: 'residents',
        name: 'Проживающие',
        parent_key: null,
        status: 'active',
        has_data: true,
        delete_block_reason: 'Во вкладке есть данные за всё время.',
      },
    ],
    tabs: [],
    rules: [],
    tables: {
      residents: [
        {
          id: 10,
          table_key: 'residents',
          builtin_key: 'full_name',
          name: 'ФИО',
          kind: 'text',
          position: 0,
          options: [],
          archived: false,
          used_by: ['Проживает'],
        },
      ],
    },
  };
}

it('помечает системные поля только в таблицах с карточкой, а выплаты — нет', async () => {
  const data = snapshot();
  data.sections.push(
    {
      key: 'advance',
      name: 'На аванс',
      parent_key: null,
      status: 'active',
      has_data: true,
      delete_block_reason: null,
    },
    {
      key: 'settlement',
      name: 'На расчёт',
      parent_key: null,
      status: 'active',
      has_data: true,
      delete_block_reason: null,
    },
  );
  const nameColumn: SettingsColumn = {
    ...data.tables.residents[0],
    id: 20,
    table_key: 'advance',
    used_by: [],
  };
  data.tables.advance = [
    nameColumn,
    {
      ...nameColumn,
      id: 21,
      builtin_key: 'personnel_number',
      name: 'Табельный номер',
      used_by: [],
    },
  ];
  data.tables.settlement = [{ ...nameColumn, id: 30, table_key: 'settlement' }];
  vi.spyOn(api, 'dormitorySettings').mockResolvedValue(data);
  render(
    <DormitorySettingsDialog
      dormitoryId="7"
      onClose={vi.fn()}
      onChanged={vi.fn()}
      onOpen={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  // «Проживающие» открыты по умолчанию: ФИО — системное поле с подписью.
  expect(await screen.findByTestId(/^system-column-/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /На аванс/ }));
  expect(screen.queryByTestId(/^system-column-/)).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /На расчёт/ }));
  expect(screen.queryByTestId(/^system-column-/)).not.toBeInTheDocument();
});

it('показывает сохранённое соответствие и позволяет вернуть автоматический перенос', async () => {
  vi.spyOn(api, 'dormitorySettings').mockResolvedValue(snapshot());
  const choice = {
    source: { id: 10, name: 'Фамилия Имя Отчество' },
    targets: [{ id: 81, name: 'ФИО' }],
    target_id: 81,
  };
  vi.spyOn(api, 'transferColumns')
    .mockResolvedValueOnce([choice])
    .mockResolvedValue([{ ...choice, target_id: null }]);
  const save = vi.spyOn(api, 'saveTransferColumns').mockResolvedValue(undefined);
  render(
    <DormitorySettingsDialog
      dormitoryId="7"
      onClose={vi.fn()}
      onChanged={vi.fn()}
      onOpen={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('tab', { name: 'Перенос столбцов' }));
  await user.selectOptions(screen.getByLabelText('Направление переноса'), '0');
  const destination = await screen.findByLabelText('Столбец назначения для «Фамилия Имя Отчество»');
  expect(destination).toHaveValue('81');
  await user.selectOptions(destination, '');
  await user.click(screen.getByRole('button', { name: 'Сохранить соответствия' }));
  expect(save).toHaveBeenCalledWith(
    '7',
    { source: 'residents', target: 'outflow', targetDormitoryId: undefined },
    { 10: null },
  );
  expect(await screen.findByText('Соответствия сохранены.')).toBeInTheDocument();
});

it('сохраняет новый столбец даты вместе с настройкой фильтра и показывает зависимости', async () => {
  const data = snapshot();
  const firstColumn = data.tables.residents[0];
  data.tables.residents.push(
    {
      ...firstColumn,
      id: 11,
      builtin_key: 'shift_start',
      name: 'Начало вахты',
      kind: 'date',
      used_by: [],
    },
    {
      ...firstColumn,
      id: 12,
      builtin_key: null,
      name: 'Дата в архиве',
      kind: 'date',
      archived: true,
      used_by: [],
    },
  );
  data.standard_period_filters = {
    residents: { source: 'none', column_id: null, include_undated: false },
  };
  vi.spyOn(api, 'dormitorySettings').mockResolvedValue(data);
  const save = vi
    .spyOn(api, 'saveDormitorySettings')
    .mockResolvedValue({ ...data, revision: 'b'.repeat(64) });
  const changed = vi.fn();
  render(
    <DormitorySettingsDialog
      dormitoryId="7"
      onClose={vi.fn()}
      onChanged={changed}
      onOpen={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  await screen.findByLabelText('Название столбца 1');
  const period = screen.getByLabelText('Столбец для фильтра по периоду');
  expect(
    within(period)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['Без фильтра', 'Начало вахты']);
  expect(screen.getByRole('button', { name: 'Удалить пустую вкладку' })).toBeDisabled();
  expect(screen.getByTitle('Используется в связях: Проживает')).toBeDisabled();
  expect(screen.getByText(/Используется в отчёте: Проживает/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '+ Добавить столбец' }));
  await user.type(screen.getByLabelText('Название столбца 3'), 'Причина');
  await user.selectOptions(screen.getByLabelText('Формат столбца 3'), 'select');
  await user.type(screen.getByLabelText('Вариант 1 столбца 3'), 'Сбежал');
  await user.click(screen.getByRole('button', { name: '+ Добавить столбец' }));
  await user.type(screen.getByLabelText('Название столбца 4'), 'Дата');
  await user.selectOptions(screen.getByLabelText('Формат столбца 4'), 'date');
  await user.click(screen.getByRole('button', { name: 'Выше: Дата' }));
  await user.selectOptions(period, within(period).getByRole('option', { name: 'Дата' }));
  const matrix = within(screen.getByRole('table', { name: 'Настройки таблицы' }));
  expect(matrix.getByRole('columnheader', { name: 'Что меняется' })).toBeInTheDocument();
  await user.click(matrix.getByRole('checkbox', { name: 'Показывать записи без даты' }));
  await user.click(matrix.getByRole('checkbox', { name: 'Импорт данных по шаблону' }));
  expect(save).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: 'Сохранить изменения' }));
  await waitFor(() => expect(changed).toHaveBeenCalled());
  expect(save).toHaveBeenCalledTimes(1);
  const input = save.mock.calls[0][1];
  const active = input.tables[0].columns.filter((column) => !column.archived);
  expect(active.map((column) => [column.name, column.kind])).toEqual([
    ['ФИО', 'text'],
    ['Начало вахты', 'date'],
    ['Дата', 'date'],
    ['Причина', 'select'],
  ]);
  expect(active[3].options[0].label).toBe('Сбежал');
  expect(active[2].client_id).toBeLessThan(0);
  expect(input.standard_period_filters).toEqual({
    residents: { source: 'column', column_id: active[2].client_id, include_undated: true },
  });
  expect(input.exchange_options?.residents).toEqual({ import_enabled: false });
});

it.each([false, true])(
  'переключает действие удаления строки в конструкторе (%s)',
  async (archived) => {
    const data = snapshot();
    const action = {
      ...data.tables.residents[0],
      id: 11,
      builtin_key: 'action_delete',
      name: 'Удалить',
      kind: 'action' as const,
      archived,
      used_by: [],
    };
    data.tables.residents.push(action);
    vi.spyOn(api, 'dormitorySettings').mockResolvedValue(data);
    const save = vi.spyOn(api, 'saveDormitorySettings').mockResolvedValue({
      ...data,
      tables: { residents: [data.tables.residents[0], { ...action, archived: !archived }] },
    });
    const changed = vi.fn();
    render(
      <DormitorySettingsDialog
        dormitoryId="7"
        onClose={vi.fn()}
        onOpen={vi.fn()}
        onChanged={changed}
      />,
    );
    const user = userEvent.setup();
    const setting = await screen.findByRole('checkbox', { name: 'Удалить строку' });
    expect(setting).toHaveProperty('checked', !archived);
    await user.click(setting);
    await user.click(screen.getByRole('button', { name: 'Сохранить изменения' }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(save.mock.calls[0][1].tables[0].columns).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ id: 11, name: 'Удалить строку', archived: !archived }),
      ]),
    );
  },
);

it('настраивает связь пользовательской таблицы в её параметрах, сохраняя правильный ID вкладки', async () => {
  const data = snapshot();
  data.tabs = [
    {
      id: 9,
      dormitory_id: 7,
      name: 'Документы',
      table_key: 'custom_9',
      table_created: true,
      is_active: true,
      has_data: true,
      delete_block_reason: null,
    },
  ];
  data.tables.custom_9 = [
    { ...data.tables.residents[0], id: 101, table_key: 'custom_9', builtin_key: null, used_by: [] },
  ];
  vi.spyOn(api, 'dormitorySettings').mockResolvedValue(data);
  const loadBinding = vi.spyOn(personnelApi, 'binding').mockResolvedValue({
    fields: { full_name: 101 },
    columns: data.tables.custom_9,
  });
  const saveBinding = vi.spyOn(personnelApi, 'saveBinding').mockResolvedValue({ ok: true });
  const changed = vi.fn();
  render(
    <DormitorySettingsDialog
      dormitoryId="7"
      initialKey="custom_9"
      onClose={vi.fn()}
      onChanged={changed}
      onOpen={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Связь с персоналом' }));
  const name = await screen.findByRole('combobox', { name: /^ФИО/ });
  expect(name).toHaveValue('101');
  expect(loadBinding).toHaveBeenCalledWith('7', 'custom_9');
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
  await user.click(screen.getByRole('button', { name: 'Сохранить связь' }));
  expect(await screen.findByText('Связь с персоналом сохранена')).toBeInTheDocument();
  expect(saveBinding).toHaveBeenCalledWith('7', 'custom_9', { full_name: 101 });
  expect(changed).toHaveBeenCalledWith(data);
  await user.type(screen.getByLabelText('Название столбца 1'), ' сотрудника');
  expect(screen.getByRole('button', { name: 'Связь с персоналом' })).toBeDisabled();
});

it('не теряет черновик при конфликте и требует явного отказа от несохранённых изменений', async () => {
  vi.spyOn(api, 'dormitorySettings').mockResolvedValue(snapshot());
  vi.spyOn(api, 'saveDormitorySettings').mockRejectedValue(
    new ApiError(409, 'Структуру изменили в другом окне.'),
  );
  const close = vi.fn();
  render(
    <DormitorySettingsDialog
      dormitoryId="7"
      onClose={close}
      onChanged={vi.fn()}
      onOpen={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  await user.clear(await screen.findByLabelText('Название столбца 1'));
  await user.type(screen.getByLabelText('Название столбца 1'), 'Сотрудник');
  await user.click(screen.getByRole('button', { name: 'Сохранить изменения' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('другом окне');
  expect(screen.getByLabelText('Название столбца 1')).toHaveValue('Сотрудник');
  await user.click(screen.getByRole('button', { name: 'Обновить настройки' }));
  expect(screen.getByText(/При обновлении несохранённые изменения/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Продолжить настройку' }));
  await user.click(screen.getByRole('button', { name: 'Закрыть' }));
  expect(close).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: 'Закрыть без сохранения' }));
  expect(close).toHaveBeenCalledTimes(1);
});

it('объясняет подсчёт по датам и сохраняет отдельный шаблон всей структуры', async () => {
  const data = snapshot();
  data.rules = [
    {
      id: 1,
      name: 'Заселились',
      formula: null,
      link: {
        table_key: 'residents',
        column_id: 10,
        value: null,
        operator: 'not_empty',
        date_column_id: null,
      },
    },
  ];
  vi.spyOn(api, 'dormitorySettings').mockResolvedValue(data);
  vi.spyOn(api, 'structureTemplates').mockResolvedValue([]);
  const save = vi.spyOn(api, 'saveStructureTemplate').mockResolvedValue({
    id: 20,
    name: 'Основная структура',
    created_at: '2026-10-09T12:00:00Z',
    tab_count: 1,
  });
  const open = vi.fn();
  render(
    <DormitorySettingsDialog
      dormitoryId="7"
      initialPage="links"
      onClose={vi.fn()}
      onChanged={vi.fn()}
      onOpen={open}
    />,
  );
  const user = userEvent.setup();
  expect(await screen.findByText(/Группировать по дате создания записи/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'К источнику ↗' }));
  expect(open).toHaveBeenCalledWith('residents');
  await user.click(screen.getByRole('tab', { name: 'Шаблоны' }));
  await user.type(screen.getByLabelText('Название нового шаблона'), 'Основная структура');
  await user.click(screen.getByRole('button', { name: 'Сохранить структуру' }));
  expect(await screen.findByText('Независимый шаблон сохранён')).toBeInTheDocument();
  expect(save).toHaveBeenCalledWith('7', 'Основная структура');
});

it('собирает действия строки в одну ячейку и оставляет сообщение видимым после сворачивания', async () => {
  const cols: TableColumn[] = [
    {
      id: 4,
      table_key: 'residents',
      builtin_key: 'row_number',
      name: '№',
      kind: 'action',
      position: 0,
      options: [],
      archived: false,
    },
    {
      id: 1,
      table_key: 'residents',
      builtin_key: 'full_name',
      name: 'ФИО',
      kind: 'text',
      position: 0,
      options: [],
      archived: false,
    },
    {
      id: 2,
      table_key: 'residents',
      builtin_key: 'action_advance',
      name: 'Записать на аванс',
      kind: 'action',
      position: 1,
      options: [],
      archived: false,
    },
    {
      id: 3,
      table_key: 'residents',
      builtin_key: 'action_settlement',
      name: 'Записать на расчёт',
      kind: 'action',
      position: 2,
      options: [],
      archived: false,
    },
  ];
  vi.spyOn(api, 'tableColumns').mockResolvedValue(cols);
  const action = vi.fn();
  render(
    <SettingsContext.Provider value={{ open: vi.fn(), revision: 0, readOnly: false }}>
      <TableColumnsProvider dormitoryId="7" table="residents">
        <ConfiguredTable className="table">
          <thead>
            <tr>
              <ConfiguredHeaders />
            </tr>
          </thead>
          <tbody>
            <tr>
              <ConfiguredCells
                fields={['row_number', 'full_name', 'action_advance', 'action_settlement']}
                row={{ id: 20 }}
              >
                <th scope="row">1</th>
                <td>Иванов Иван</td>
                <td>
                  <>
                    <button type="button" onClick={action}>
                      Записать
                    </button>
                    <span role="status">Уже записан</span>
                  </>
                </td>
                <td>
                  <button type="button">Записать</button>
                </td>
              </ConfiguredCells>
            </tr>
          </tbody>
        </ConfiguredTable>
      </TableColumnsProvider>
    </SettingsContext.Provider>,
  );
  await screen.findByRole('columnheader', { name: 'Действия' });
  expect(screen.getAllByRole('columnheader')).toHaveLength(3);
  expect(screen.getByRole('rowheader', { name: '1' })).toBeInTheDocument();
  const user = userEvent.setup();
  const trigger = screen.getByRole('button', { name: 'Действия, строка 20' });
  await user.click(trigger);
  const menu = screen.getByRole('group', { name: 'Действия, строка 20' });
  expect(screen.getByRole('rowheader', { name: '1' }).closest('tr')).not.toContainElement(menu);
  expect(screen.getByRole('button', { name: 'Записать на аванс' })).toHaveFocus();
  await user.click(screen.getByRole('button', { name: 'Записать на аванс' }));
  expect(action).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('group', { name: 'Действия, строка 20' })).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  await user.click(trigger);
  await user.keyboard('{Escape}');
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(trigger).toHaveFocus();
  await user.click(trigger);
  await user.click(screen.getByRole('columnheader', { name: 'ФИО' }));
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(screen.getByRole('status')).toBeVisible();
});

it('создаёт по сохранённому шаблону с выбором отдельной подвкладки', async () => {
  const template: StructureTemplateDetail = {
    id: 10,
    name: 'Проверки',
    tab_count: 2,
    created_at: '2026-10-09T00:00:00Z',
    snapshot: {
      sections: { residents: 'active' },
      parents: {},
      tabs: [{ key: 'custom_9', name: 'Документы', parent: 'residents', is_active: true }],
      columns: {},
      rows: [],
    },
  };
  const create = vi.spyOn(api, 'createDormitory').mockResolvedValue({
    id: 30,
    name: 'Новое',
    client_name: 'Клиент',
    is_archived: false,
    created_at: '',
  });
  mockFetch((url) => {
    if (url.endsWith('/dormitory-tab-catalog')) return { status: 200, body: defaultTabCatalog };
    if (url.endsWith('/report-templates')) return { status: 200, body: [] };
    if (url.endsWith('/dormitory-templates/10')) return { status: 200, body: template };
    if (url.endsWith('/dormitory-templates')) return { status: 200, body: [template] };
    return { status: 404 };
  });
  render(
    <CreateDormitoryDialog
      triggerRef={createRef<HTMLButtonElement>()}
      onClose={vi.fn()}
      onCreated={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  await user.type(screen.getByLabelText('Название общежития'), 'Новое');
  await user.type(screen.getByLabelText('Название клиента'), 'Клиент');
  await user.click(screen.getByRole('button', { name: 'По образцу' }));
  await screen.findByRole('option', { name: 'Проверки · 2 вкладок' });
  await user.selectOptions(screen.getByLabelText('Образец структуры'), 'template:10');
  await user.click(await screen.findByRole('checkbox', { name: 'Проживающие' }));
  const preview = within(screen.getByRole('complementary', { name: 'Предпросмотр структуры' }));
  expect(preview.getByText('Документы')).toBeInTheDocument();
  expect(preview.queryByText('Проживающие')).not.toBeInTheDocument();
  await user.click(screen.getByTestId('create-dormitory-submit'));
  await waitFor(() =>
    expect(create).toHaveBeenCalledWith({
      name: 'Новое',
      client_name: 'Клиент',
      structure_template_id: 10,
      structure_template_keys: ['custom_9'],
    }),
  );
});
