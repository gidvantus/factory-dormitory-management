import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { personnelCardColumnsApi } from '../../api/personnelCardColumns';
import { PersonnelSettingsDialog } from './PersonnelSettingsDialog';

afterEach(() => vi.restoreAllMocks());

it('показывает точные совпадения и сохраняет выбранные ID вместе с прежними назначениями', async () => {
  vi.spyOn(personnelCardColumnsApi, 'load').mockResolvedValue({
    dormitories: [
      {
        id: 1,
        name: 'Индилайн',
        client_name: 'Первый клиент',
        tables: [
          {
            key: 'inflow',
            name: 'Приток',
            columns: [
              { id: 11, name: 'Фамилия Имя Отчество', kind: 'text' },
              { id: 12, name: 'Т/Н', kind: 'number' },
              { id: 13, name: 'Контакт', kind: 'text' },
              { id: 14, name: 'Номер мобильного', kind: 'text' },
            ],
            fields: { full_name: 11, phone: 13 },
          },
        ],
      },
      {
        id: 2,
        name: 'Северное',
        client_name: null,
        tables: [
          {
            key: 'inflow',
            name: 'Приток',
            columns: [
              { id: 21, name: 'Табельный номер', kind: 'text' },
              { id: 22, name: 'Т/Н', kind: 'text' },
              { id: 23, name: 'Номер мобильного', kind: 'text' },
              { id: 24, name: 'Телефон клиента', kind: 'text' },
            ],
            fields: {},
          },
        ],
      },
      {
        id: 3,
        name: 'Южное',
        client_name: null,
        tables: [{ key: 'residents', name: 'Проживающие', columns: [], fields: {} }],
      },
    ],
  });
  const save = vi.spyOn(personnelCardColumnsApi, 'save').mockResolvedValue({ updated_cards: 3 });
  const saved = vi.fn();
  render(
    <PersonnelSettingsDialog
      initialPage="cards"
      dormitory={1}
      onClose={vi.fn()}
      onCardsSaved={saved}
    />,
  );
  const user = userEvent.setup();
  const dialog = within(screen.getByRole('dialog', { name: 'Настройки персонала' }));
  const scope = await dialog.findByLabelText('Область применения');
  expect(scope).toHaveValue('selected');
  expect(dialog.getByRole('checkbox', { name: 'Индилайн (Первый клиент)' })).toBeChecked();
  expect(dialog.queryByLabelText('Табельный номер для «Северное»')).not.toBeInTheDocument();

  await user.selectOptions(scope, 'all');
  const phoneIndiline = dialog.getByLabelText('Телефон для «Индилайн»');
  const phoneNorth = dialog.getByLabelText('Телефон для «Северное»');
  await user.selectOptions(phoneNorth, '24');
  fireEvent.change(dialog.getByRole('textbox', { name: 'Табельный номер' }), {
    target: { value: '  т/н  | Табельный номер' },
  });
  fireEvent.change(dialog.getByRole('textbox', { name: 'Телефон' }), {
    target: { value: 'Номер мобильного' },
  });
  expect(dialog.getByText('Совпадение: Т/Н')).toBeInTheDocument();
  expect(dialog.getByText('Несколько совпадений. Выберите столбец.')).toBeInTheDocument();
  expect(dialog.getByText('Таблица не найдена.')).toBeInTheDocument();
  expect(dialog.getByText('Текущее назначение сохранится')).toBeInTheDocument();
  expect(dialog.getByText('Ручной выбор сохранится')).toBeInTheDocument();
  expect(dialog.getByText('Доступно к применению: 1')).toBeInTheDocument();
  await user.click(dialog.getByRole('button', { name: 'Применить совпадения' }));
  expect(dialog.getByLabelText('Табельный номер для «Индилайн»')).toHaveValue('12');
  expect(dialog.getByLabelText('ФИО для «Индилайн»')).toHaveValue('11');
  expect(phoneIndiline).toHaveValue('13');
  expect(phoneNorth).toHaveValue('24');
  expect(dialog.getByText('Доступно к применению: 0')).toBeInTheDocument();
  await user.click(dialog.getByRole('checkbox', { name: 'Заменять существующие назначения' }));
  expect(dialog.getByText('Доступно к применению: 2')).toBeInTheDocument();
  await user.click(dialog.getByRole('button', { name: 'Применить совпадения' }));
  expect(phoneIndiline).toHaveValue('14');
  expect(phoneNorth).toHaveValue('23');
  await user.selectOptions(dialog.getByLabelText('Табельный номер для «Северное»'), '21');
  await user.click(dialog.getByRole('button', { name: 'Сохранить настройки' }));
  expect(save.mock.lastCall?.[0]).toHaveLength(2);
  expect(save).toHaveBeenCalledWith(
    expect.arrayContaining([
      {
        dormitory_id: 1,
        table_key: 'inflow',
        fields: { full_name: 11, phone: 14, personnel_number: 12 },
      },
      { dormitory_id: 2, table_key: 'inflow', fields: { personnel_number: 21, phone: 23 } },
    ]),
  );
  expect(
    await dialog.findByText('Настройки сохранены. Обновлено карточек: 3.'),
  ).toBeInTheDocument();
  expect(saved).toHaveBeenCalledOnce();
});
