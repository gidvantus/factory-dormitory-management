import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, api } from '../../api/client';
import type { HostelRow, HostelSettings as Settings } from '../../api/client';
import { HostelSettings } from './HostelSettings';

afterEach(() => vi.restoreAllMocks());

const rows: HostelRow[] = [
  { key: 'paid', name: 'Оплачено', formula: null, link: null, archived: false },
  {
    key: 'free',
    name: 'Свободно',
    formula: '=[Оплачено]-10',
    display_percent: true,
    link: null,
    archived: false,
  },
  { key: 'old', name: 'Старая', formula: null, link: null, archived: true },
];

const settings: Settings = {
  defaults: rows,
  hostels: [{ id: 10, name: 'Корпус', version: 3, rows, until: '2026-12-01' }],
  templates: [{ id: 5, name: 'Общежитие завода' }],
};

function mount(overrides: Partial<Parameters<typeof HostelSettings>[0]> = {}) {
  const onChanged = vi.fn();
  const onDirty = vi.fn();
  const onBusy = vi.fn();
  render(
    <HostelSettings
      dormitoryId="7"
      month="2026-11-01"
      creating={false}
      onChanged={onChanged}
      onDirty={onDirty}
      onBusy={onBusy}
      {...overrides}
    />,
  );
  return { onChanged, onDirty, onBusy };
}

describe('HostelSettings', () => {
  it('показывает ошибку загрузки и повторяет запрос', async () => {
    const load = vi
      .spyOn(api, 'hostelSettings')
      .mockRejectedValueOnce(new ApiError(500, 'Настройки недоступны'))
      .mockResolvedValueOnce(settings);
    mount();

    expect(await screen.findByRole('alert')).toHaveTextContent('Настройки недоступны');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Повторить' }));

    expect(await screen.findByText('Хостел')).toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('показывает общий текст ошибки не из ApiError', async () => {
    vi.spyOn(api, 'hostelSettings').mockRejectedValue(new Error('offline'));

    mount();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Не удалось сохранить или загрузить настройки хостела.',
    );
  });

  it('открывает существующий хостел, переключает архив и восстанавливает строку', async () => {
    vi.spyOn(api, 'hostelSettings').mockResolvedValue(settings);
    mount();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: /Корпус/ }));
    expect(screen.getByLabelText('Название хостела')).toHaveValue('Корпус');
    expect(screen.getByText(/Строки действуют с 11.2026/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Архивные строки' }));
    expect(screen.getAllByRole('button', { name: /Старая/ }).length).toBeGreaterThan(0);
    await user.click(screen.getByRole('button', { name: 'Восстановить строку «Старая»' }));

    expect(await screen.findByRole('button', { name: 'Архивные строки' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /Старая/ }).length).toBeGreaterThan(0);
  });

  it('создаёт строку, переключает способ заполнения и сохраняет хостел', async () => {
    vi.spyOn(api, 'hostelSettings').mockResolvedValue(settings);
    const create = vi.spyOn(api, 'createHostel').mockResolvedValue(undefined as never);
    const { onChanged } = mount({ creating: true });
    const user = userEvent.setup();

    expect(await screen.findByRole('button', { name: 'Добавить хостел' })).toBeInTheDocument();
    await user.clear(screen.getByLabelText('Название хостела'));
    await user.type(screen.getByLabelText('Название хостела'), 'Новый');
    await user.click(screen.getByRole('button', { name: '+ Добавить строку' }));
    await user.type(screen.getByLabelText('Название строки'), 'Мест');
    await user.click(screen.getByRole('radio', { name: 'Формулой для всех дней' }));
    expect(screen.getByRole('textbox', { name: 'Формула' })).toHaveValue('=');
    await user.click(screen.getByRole('button', { name: 'Добавить хостел' }));

    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create).toHaveBeenCalledWith(
      '7',
      'Новый',
      '2026-11-01',
      expect.arrayContaining([expect.objectContaining({ name: 'Мест', formula: '=' })]),
    );
    expect(onChanged).toHaveBeenCalled();
    expect(await screen.findByText('Хостел сохранён.')).toBeInTheDocument();
  });

  it('обновляет сохранённый хостел и убирает новую строку из черновика', async () => {
    vi.spyOn(api, 'hostelSettings').mockResolvedValue(settings);
    const update = vi.spyOn(api, 'updateHostelSettings').mockResolvedValue(undefined as never);
    mount();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Корпус/ }));

    await user.click(screen.getByRole('button', { name: '+ Добавить строку' }));
    await user.type(screen.getByLabelText('Название строки'), 'Временная');
    await user.click(screen.getByRole('button', { name: 'Убрать строку' }));
    await user.click(screen.getByRole('button', { name: 'Сохранить хостел' }));

    await waitFor(() =>
      expect(update).toHaveBeenCalledWith(
        '7',
        10,
        '2026-11-01',
        'Корпус',
        expect.not.arrayContaining([expect.objectContaining({ name: 'Временная' })]),
        3,
      ),
    );
  });

  it('проверяет пустое название хостела и пустые названия строк', async () => {
    vi.spyOn(api, 'hostelSettings').mockResolvedValue({ ...settings, hostels: [] });
    mount();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: '+ Добавить хостел' }));
    await user.click(screen.getByRole('button', { name: 'Добавить хостел' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Введите название хостела.');

    await user.type(screen.getByLabelText('Название хостела'), 'Тест');
    await user.click(screen.getByRole('button', { name: '+ Добавить строку' }));
    await user.click(screen.getByRole('button', { name: 'Добавить хостел' }));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Заполните названия строк и выберите источники для всех связей.',
    );
  });

  it('загружает строки из шаблона и показывает предупреждения', async () => {
    vi.spyOn(api, 'hostelSettings').mockResolvedValue(settings);
    const template = vi.spyOn(api, 'hostelTemplate').mockResolvedValue({
      rows: [{ key: 't1', name: 'Из шаблона', formula: null, link: null, archived: false }],
      warnings: { t1: 'Источник не найден' },
    });
    mount({ creating: true });
    const user = userEvent.setup();

    const select = await screen.findByLabelText('Загрузить строки из шаблона');
    await user.selectOptions(select, '5');

    await waitFor(() => expect(template).toHaveBeenCalledWith('7', 5));
    expect(await screen.findByText('Из шаблона')).toBeInTheDocument();
    expect(screen.getAllByRole('alert').map((node) => node.textContent)).toContain(
      'Источник не найден',
    );
    expect(
      screen.getByText('Выберите источники для строк с пометкой об ошибке.'),
    ).toBeInTheDocument();
  });

  it('сохраняет шаблон строк и добавляет его в список', async () => {
    vi.spyOn(api, 'hostelSettings').mockResolvedValue(settings);
    const save = vi.spyOn(api, 'saveHostelTemplate').mockResolvedValue({ id: 6, name: 'Мой' });
    mount();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Корпус/ }));

    await user.click(screen.getByRole('button', { name: 'Сохранить как шаблон' }));
    await user.clear(screen.getByLabelText('Название шаблона'));
    await user.type(screen.getByLabelText('Название шаблона'), 'Мой');
    await user.click(screen.getByRole('button', { name: 'Сохранить шаблон' }));

    await waitFor(() => expect(save).toHaveBeenCalledWith('7', 'Мой', rows));
    expect(
      await screen.findByText('Шаблон «Мой» доступен в общежитиях организации.'),
    ).toBeInTheDocument();
  });

  it('показывает ошибку сохранения и остаётся в редакторе', async () => {
    vi.spyOn(api, 'hostelSettings').mockResolvedValue(settings);
    vi.spyOn(api, 'updateHostelSettings').mockRejectedValue(
      new ApiError(409, 'Настройки уже изменены.'),
    );
    mount();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Корпус/ }));

    await user.click(screen.getByRole('button', { name: 'Сохранить хостел' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Настройки уже изменены.');
    expect(screen.getByLabelText('Название хостела')).toHaveValue('Корпус');
  });

  it('возвращает к списку с подтверждением несохранённых правок', async () => {
    vi.spyOn(api, 'hostelSettings').mockResolvedValue(settings);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    mount();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Корпус/ }));
    const field = screen.getByLabelText('Название строки');
    await user.clear(field);
    await user.type(field, 'Переименовано');

    await user.click(screen.getByRole('button', { name: '← К списку хостелов' }));

    expect(confirm).toHaveBeenCalledWith('Есть несохранённые изменения. Уйти без сохранения?');
    expect(await screen.findByText('Хостелы и строки')).toBeInTheDocument();
  });
});
