import { beforeEach, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CardsLab } from './CardsLab';
import { storageKey, loadDemo, demoManagers } from './model';

beforeEach(() => {
  sessionStorage.removeItem(storageKey);
});

function start() {
  const user = userEvent.setup();
  render(<CardsLab />);
  const dialog = () => within(screen.getByRole('dialog'));
  const click = (name: string | RegExp) =>
    user.click((screen.queryByRole('dialog') ? dialog() : screen).getByRole('button', { name }));
  async function title(value: string) {
    const input = dialog().getByLabelText('Название поля');
    await user.clear(input);
    await user.type(input, value);
  }
  const switchTab = (name: string) => user.click(dialog().getByRole('tab', { name }));
  return { user, dialog, click, title, switchTab };
}

it('показывает контакты и статус в одной карточке, позволяет найти и открыть её', async () => {
  const { user, dialog } = start();
  const search = screen.getByRole('searchbox', { name: 'Поиск по карточкам' });
  await user.type(search, 'sokolova@');
  const cards = screen.getAllByRole('button', { name: /^Открыть / });
  expect(cards).toHaveLength(1);
  const card = cards[0];
  expect(card).toHaveTextContent('Соколова Анна Игоревна');
  expect(card).toHaveTextContent('+7 (900) 000-01-03');
  expect(card).toHaveTextContent('sokolova@example.org');
  expect(card).toHaveTextContent('В работе');
  await user.click(within(card).getByText('В работе'));
  expect(dialog().getByLabelText(/ФИО/)).toHaveValue('Соколова Анна Игоревна');
  await user.click(dialog().getByRole('button', { name: 'Готово' }));
  expect(search).toHaveValue('sokolova@');
});

it('показывает в открытой карточке неактивное действие «В план заезда»', async () => {
  const { click, dialog } = start();
  await click(/Открыть Соколова/);
  const actions = dialog().getByRole('complementary', { name: 'Действия' });
  const button = within(actions).getByRole('button', { name: 'В план заезда' });
  expect(button).toBeDisabled();
  expect(button).toHaveAttribute('type', 'button');
  await click('Готово');
  await click('Создать карточку');
  expect(dialog().queryByRole('button', { name: 'В план заезда' })).toBeNull();
});

it('сохраняет значения после переименования и добавляет поле в старые и новые карточки', async () => {
  const { user, dialog, click, title } = start();
  await click('Настройки');
  await click(/Количество мест/);
  await title('Нужно мест');
  expect(
    within(dialog().getByLabelText('Предпросмотр')).getByText('Нужно мест'),
  ).toBeInTheDocument();
  await click('Добавить поле');
  await title('Дата звонка');
  await user.selectOptions(dialog().getByRole('combobox'), 'date');
  await click('Сохранить настройки');
  for (const [name, count] of [
    [/Открыть Соколова/, '24'],
    [/Открыть Орлов/, '68'],
  ] as const) {
    await click(name);
    expect(dialog().getByText('Нужно мест')).toBeInTheDocument();
    expect(dialog().getByLabelText('Нужно мест')).toHaveValue(Number(count));
    expect(dialog().getByText('Дата звонка')).toBeInTheDocument();
    await click('Закрыть');
  }
  await click('Создать карточку');
  expect(dialog().getByLabelText('Дата звонка')).toHaveAttribute('type', 'date');
  await user.type(dialog().getByLabelText(/ФИО/), 'Петров Илья');
  await user.type(dialog().getByLabelText(/Телефон/), '+7 900 000 00 01');
  await user.type(dialog().getByLabelText('Дата звонка'), '2026-12-30');
  await click('Создать карточку');
  expect(dialog().getByLabelText('Дата звонка')).toHaveValue('2026-12-30');
  expect(dialog().getByText('Карточка создана')).toBeInTheDocument();
  await click('Закрыть');
  await click('Настройки');
  await click(/Дата звонка/);
  expect(dialog().queryByRole('combobox')).toBeNull();
});

it('добавляет варианты списка, сохраняя прежние значения и запрещая дубли', async () => {
  const { user, dialog, click, title } = start();
  await click('Настройки');
  expect(dialog().queryByRole('combobox')).toBeNull();
  await click('Добавить поле');
  await title('Источник');
  await user.selectOptions(dialog().getByRole('combobox'), 'select');
  await user.type(dialog().getByLabelText('Новый вариант'), 'Сайт');
  await click('Добавить');
  await click('Сохранить настройки');
  await click('Настройки');
  await click(/Источник/);
  const option = dialog().getByLabelText('Новый вариант');
  await user.type(option, ' сайт ');
  await click('Добавить');
  expect(dialog().getByRole('alert')).toHaveTextContent('Такой вариант уже есть');
  await user.clear(option);
  await user.type(option, 'На согласовании{Enter}');
  await click('Сохранить настройки');
  await click(/Открыть Орлов/);
  const select = dialog().getByLabelText('Источник');
  expect(select).toHaveValue('');
  await user.selectOptions(select, 'На согласовании');
  await click('Сохранить изменения');
  const history = within(dialog().getByRole('table'));
  expect(history.getByText('На согласовании')).toBeInTheDocument();
  expect(history.getByText('Не заполнено')).toBeInTheDocument();
});

it('проверяет название и варианты, отмена сохраняет исходные поля', async () => {
  const { user, dialog, click, title } = start();
  await click('Настройки');
  await click('Добавить поле');
  await title('Телефон');
  await click('Сохранить настройки');
  expect(dialog().getByRole('alert')).toHaveTextContent('Поле с таким названием уже есть');
  await title('Источник заявки');
  await user.selectOptions(dialog().getByRole('combobox'), 'select');
  await click('Сохранить настройки');
  expect(dialog().getByRole('alert')).toHaveTextContent('Добавьте хотя бы один вариант');
  await click('Отмена');
  await click('Создать карточку');
  expect(dialog().queryByRole('group', { name: 'Тип карточки' })).toBeNull();
  expect(dialog().queryByText('Источник заявки')).toBeNull();
  expect(dialog().queryByLabelText(/ИНН/)).toBeNull();
});

it('пишет в историю только сохранённые правки нужного контакта, включая очистку', async () => {
  const { user, dialog, click } = start();
  const log = () => within(dialog().getByRole('table'));
  await click(/Открыть Поляков/);
  expect(dialog().queryByText('Редактировать')).toBeNull();
  const phone = dialog().getByLabelText(/Телефон/);
  await user.clear(phone);
  await user.type(phone, '+7 123');
  expect(log().getAllByRole('row')).toHaveLength(2);
  await click('Отменить правки');
  expect(phone).toHaveValue('+7 (900) 000-03-05');
  await user.clear(phone);
  await user.type(phone, '+7 999');
  await user.clear(dialog().getByLabelText('Email'));
  await user.selectOptions(dialog().getByLabelText('Статус'), 'В работе');
  await click('Сохранить изменения');
  const changes = log().getAllByRole('row').slice(1, 4);
  expect(log().getAllByRole('row')).toHaveLength(5);
  for (const row of changes) {
    const cells = within(row).getAllByRole('cell');
    expect(cells[0]).toHaveTextContent(demoManagers[0]);
    expect(cells[1]).toHaveTextContent(/^\d{2}\.\d{2}\.\d{4}$/);
    expect(cells[2]).toHaveTextContent(/^\d{2}:\d{2}:\d{2}$/);
  }
  expect(changes[0]).toHaveTextContent(/Телефон.*000-03-05.*999/);
  expect(changes[1]).toHaveTextContent(/Email.*polyakov.*Поле очищено/);
  expect(changes[2]).toHaveTextContent(/Статус.*Новый.*В работе/);
  expect(dialog().getByRole('button', { name: 'Сохранить изменения' })).toBeDisabled();
  await click('Готово');
  await click(/Открыть Миронова/);
  expect(log().getAllByRole('row')).toHaveLength(2);
  await click('Закрыть');
  await click(/Открыть Поляков/);
  expect(log().getAllByRole('row')).toHaveLength(5);
  expect(dialog().getByLabelText(/Телефон/)).toHaveValue('+7 999');
});

it('записывает правки полей из настроек, сохраняет историю при переименовании и перезагрузке', async () => {
  const { user, dialog, click, title } = start();
  await click('Настройки');
  await click('Добавить поле');
  await title('Позвонить');
  await user.selectOptions(dialog().getByRole('combobox'), 'checkbox');
  await click('Сохранить настройки');
  await click(/Открыть Миронова/);
  await user.click(dialog().getByRole('checkbox'));
  await user.type(dialog().getByLabelText('Дата встречи'), '2026-12-31');
  await click('Сохранить изменения');
  await click('Готово');
  await click('Настройки');
  await click(/Позвонить/);
  await title('Связаться');
  await click('Сохранить настройки');
  const demo = loadDemo();
  const card = demo.contacts.find((contact) => contact.id === '5')!;
  expect(card.history).toHaveLength(3);
  expect(card.history[1]).toMatchObject({ field: { title: 'Позвонить' }, after: 'yes' });
  await click(/Открыть Миронова/);
  expect(dialog().getByRole('checkbox')).toBeChecked();
  const log = within(dialog().getByRole('table'));
  expect(log.getByText('31.12.2026')).toBeInTheDocument();
  expect(log.getByText('Позвонить')).toBeInTheDocument();
  expect(dialog().getByText('Связаться')).toBeInTheDocument();
});

it('указывает автора создания и правок, независимо от ответственного в карточке', async () => {
  const { user, dialog, click } = start();
  const pick = () => screen.getByRole('combobox', { name: 'Менеджер в примере' });
  await user.selectOptions(pick(), demoManagers[1]);
  await click('Создать карточку');
  await user.type(dialog().getByLabelText(/ФИО/), 'Тестовый контакт');
  await user.type(dialog().getByLabelText(/Телефон/), '001');
  await click('Создать карточку');
  await click('Готово');
  await user.selectOptions(pick(), demoManagers[2]);
  await click(/Открыть Тестовый контакт/);
  await user.type(dialog().getByLabelText('Ответственный'), 'Иван Иванов');
  await click('Сохранить изменения');
  const log = within(dialog().getByRole('table'));
  expect(log.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
    'Менеджер',
    'Дата',
    'Время',
    'Действие',
  ]);
  const [, changed, created] = log.getAllByRole('row');
  expect(within(changed).getAllByRole('cell')[0]).toHaveTextContent(demoManagers[2]);
  expect(within(created).getAllByRole('cell')[0]).toHaveTextContent(demoManagers[1]);
  expect(loadDemo().contacts[0].history.map((entry) => entry.author)).toEqual([
    demoManagers[2],
    demoManagers[1],
  ]);
});

it('не приписывает старую запись текущему менеджеру', async () => {
  const demo = loadDemo();
  const old = {
    ...demo.contacts[0],
    history: [{ at: new Date().toISOString(), action: 'created' }],
  };
  sessionStorage.setItem(storageKey, JSON.stringify({ ...demo, contacts: [old] }));
  const { dialog, click } = start();
  await click(/Открыть Соколова/);
  expect(within(dialog().getByRole('table')).getByText('Не указан')).toBeInTheDocument();
});

it('отправляет сообщение от выбранного менеджера отдельно от несохранённых полей', async () => {
  const { user, dialog, click } = start();
  await user.selectOptions(
    screen.getByRole('combobox', { name: 'Менеджер в примере' }),
    demoManagers[2],
  );
  await click(/Открыть Поляков/);
  const input = dialog().getByRole('textbox', { name: 'Сообщение' });
  const send = dialog().getByRole('button', { name: 'Отправить' });
  const phone = dialog().getByLabelText(/Телефон/);
  const initialPhone = (phone as HTMLInputElement).value;
  await user.clear(phone);
  await user.type(input, '   ');
  expect(send).toBeDisabled();
  await user.keyboard('{Enter}');
  expect(dialog().getAllByRole('row')).toHaveLength(2);
  const text = 'Перезвонить после обеда';
  await user.type(input, text);
  await user.click(send);
  expect(input).toHaveValue('');
  expect(send).toBeDisabled();
  expect(phone).toHaveValue('');
  const [, row] = dialog().getAllByRole('row');
  const saved = loadDemo().contacts.find((contact) => contact.id === '3')!;
  const sent = new Date(saved.history[0].at);
  const expected = [
    demoManagers[2],
    sent.toLocaleDateString('ru-RU'),
    sent.toLocaleTimeString('ru-RU'),
    text,
  ];
  expect(
    within(row)
      .getAllByRole('cell')
      .map((cell) => cell.textContent),
  ).toEqual(expected);
  expect(saved.values.phone).toBe(initialPhone);
  expect(saved.history[0]).toMatchObject({ action: 'message', author: demoManagers[2], text });
  await click('Отменить правки');
  await click('Готово');
  await click(/Открыть Орлов/);
  expect(dialog().queryByText(text)).toBeNull();
  await click('Готово');
  await click(/Открыть Поляков/);
  const reopened = dialog().getAllByRole('row')[1];
  expect(
    within(reopened)
      .getAllByRole('cell')
      .map((cell) => cell.textContent),
  ).toEqual(expected);
});

it('сохраняет перенос строки и порядок сообщений с правками карточки', async () => {
  const { user, dialog, click } = start();
  await click(/Открыть Миронова/);
  const input = dialog().getByRole('textbox', { name: 'Сообщение' });
  await user.type(input, 'Контакт{Shift>}{Enter}{/Shift}уточнён');
  expect(input).toHaveValue('Контакт\nуточнён');
  expect(dialog().getAllByRole('row')).toHaveLength(2);
  await user.keyboard('{Enter}');
  expect(input).toHaveValue('');
  await user.type(dialog().getByLabelText('Ответственный'), 'Тест');
  await user.type(input, 'Черновик');
  expect(dialog().getByLabelText('Ответственный')).toHaveValue('Тест');
  await click('Сохранить изменения');
  expect(input).toHaveValue('Черновик');
  await click('Отправить');
  const saved = loadDemo().contacts.find((contact) => contact.id === '5')!;
  expect(saved.history.map((entry) => entry.action)).toEqual([
    'message',
    'changed',
    'message',
    'created',
  ]);
  expect(saved.history[2]).toMatchObject({ text: 'Контакт\nуточнён' });
  expect(saved.history[0]).toMatchObject({ text: 'Черновик' });
});

it('оставляет раздел в меню и переключает вкладки внутри центрального редактора', async () => {
  const { click, dialog, user } = start();
  await click('Настройки');
  const menu = within(dialog().getByRole('navigation', { name: 'Разделы настроек' }));
  expect(menu.getByRole('button', { name: 'Настройка карточек' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  expect(menu.queryByRole('tablist')).toBeNull();
  const editor = within(dialog().getByRole('region', { name: 'Настройка карточек' }));
  const tabs = within(editor.getByRole('tablist'));
  const inside = tabs.getByRole('tab', { name: 'Внутренняя', selected: true });
  const outside = tabs.getByRole('tab', { name: 'Внешняя', selected: false });
  await user.click(inside);
  await user.keyboard('{ArrowRight}');
  expect(outside).toHaveFocus();
  expect(editor.getByRole('tabpanel', { name: 'Внешняя' })).toHaveTextContent(
    'Карточка в списке контактов',
  );
  await click('Предпросмотр');
  await click('Настройка карточек');
  expect(outside).toHaveAttribute('aria-selected', 'true');
  await user.click(outside);
  await user.keyboard('{Home}');
  expect(inside).toHaveFocus();
  expect(editor.getByRole('tabpanel', { name: 'Внутренняя' })).toHaveTextContent('Поля карточки');
});

it('закрепляет ФИО и меняет до двух полей в предпросмотре и списке', async () => {
  const { click, switchTab, dialog, user } = start();
  await click('Настройки');
  await switchTab('Внешняя');
  const box = (name: string) => dialog().getByRole('checkbox', { name });
  expect(dialog().getAllByRole('checkbox')).toHaveLength(loadDemo().fields.length);
  expect(box('ФИО')).toBeChecked();
  expect(box('ФИО')).toBeDisabled();
  expect(box('Телефон')).toBeChecked();
  expect(box('Email')).toBeChecked();
  expect(box('Ответственный')).toBeDisabled();
  await user.click(box('Email'));
  await user.click(box('Дата встречи'));
  expect(box('Количество мест')).toBeDisabled();
  const preview = dialog().getByLabelText('Предпросмотр');
  expect(preview).toHaveTextContent('29.12.2026');
  expect(preview).not.toHaveTextContent('sokolova@example.org');
  await click('Сохранить настройки');
  const first = screen.getByRole('button', { name: /Открыть Соколова/ });
  expect(first).toHaveTextContent('29.12.2026');
  expect(first).toHaveTextContent('+7 (900) 000-01-03');
  expect(first).not.toHaveTextContent('sokolova@example.org');
  expect(screen.getByRole('button', { name: /Открыть Орлов/ })).toHaveTextContent('17.12.2026');
  expect(loadDemo().tileFieldIds).toEqual(['phone', 'meeting']);
  await click(/Открыть Соколова/);
  expect(dialog().getByLabelText('Email')).toHaveValue('sokolova@example.org');
});

it('разрешает убрать оба дополнительных поля и отменить последующие правки', async () => {
  const { click, switchTab, dialog, user } = start();
  await click('Настройки');
  await switchTab('Внешняя');
  await user.click(dialog().getByLabelText('Телефон'));
  await user.click(dialog().getByLabelText('Email'));
  await click('Сохранить настройки');
  expect(loadDemo().tileFieldIds).toEqual([]);
  await click('Настройки');
  await switchTab('Внешняя');
  expect(dialog().getAllByRole('checkbox', { checked: true })).toHaveLength(1);
  await user.click(dialog().getByLabelText('Ответственный'));
  expect(dialog().getByLabelText('Предпросмотр')).toHaveTextContent('Ольга Орлова');
  await click('Отмена');
  const card = screen.getByRole('button', { name: /Открыть Соколова/ });
  expect(card).toHaveTextContent('Соколова Анна Игоревна');
  expect(card).toHaveTextContent('В работе');
  expect(card).not.toHaveTextContent(/Ольга Орлова|@|900/);
});

it('связывает внешний вид с новыми полями и сохраняет выбор при переименовании', async () => {
  const { click, switchTab, dialog, title, user } = start();
  await click('Настройки');
  await click('Добавить поле');
  await switchTab('Внешняя');
  await click('Сохранить настройки');
  expect(dialog().getByRole('alert')).toHaveTextContent('Введите название поля');
  await title('Город');
  await switchTab('Внешняя');
  await user.click(dialog().getByLabelText('Телефон'));
  await user.click(dialog().getByLabelText('Email'));
  await user.click(dialog().getByLabelText('Город'));
  await switchTab('Внутренняя');
  await click('Сохранить настройки');
  await click(/Открыть Соколова/);
  await user.type(dialog().getByLabelText('Город'), 'Тверь');
  await click('Сохранить изменения');
  await click('Готово');
  await click('Настройки');
  await click(/Город/);
  await title('Город проживания');
  await switchTab('Внешняя');
  expect(dialog().getByLabelText('Город проживания')).toBeChecked();
  await click('Сохранить настройки');
  const card = screen.getByRole('button', { name: /Открыть Соколова/ });
  expect(card).toHaveTextContent('Город проживания Тверь');
});
