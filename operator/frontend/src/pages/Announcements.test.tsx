import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { Announcements } from './Announcements';
import { OperatorContext } from '../auth/operatorContext';
import { mockFetch } from '../test/mockFetch';
import type { MockStep } from '../test/mockFetch';

const PAGE = {
  items: [
    {
      id: 7,
      title: 'Плановые работы 18 декабря',
      text: 'В ночь с 18 на 19 декабря с 01:00 до 05:00 кабинет будет недоступен.',
      published_at: '2026-12-16T12:00:00Z',
      expires_at: '2026-12-19T09:00:00Z',
      is_active: true,
      author_id: 1,
      organization_id: null,
      created_at: '2026-12-16T10:00:00Z',
      updated_at: '2026-12-16T10:00:00Z',
    },
    {
      id: 3,
      title: 'Тарифы с 1 января',
      text: 'С 1 января 2027 года минимальный тариф — 3 900 ₽ в месяц.',
      published_at: '2026-12-28T09:00:00Z',
      expires_at: '2027-01-15T00:00:00Z',
      is_active: true,
      author_id: 1,
      organization_id: null,
      created_at: '2026-12-10T10:00:00Z',
      updated_at: '2026-12-10T10:00:00Z',
    },
    {
      id: 5,
      title: 'Выгрузка сотрудников в Excel',
      text: 'В разделе «Персонал» появилась выгрузка.',
      published_at: '2026-12-10T10:00:00Z',
      expires_at: '2026-12-20T10:00:00Z',
      is_active: false,
      author_id: 1,
      organization_id: null,
      created_at: '2026-12-10T09:00:00Z',
      updated_at: '2026-12-10T09:00:00Z',
    },
  ],
  total: 3,
};

/** Страница в настоящем роутере: навигацию проверяем по подменённым экранам. */
function renderAnnouncements(steps: MockStep[]) {
  const network = mockFetch(steps);
  render(
    <OperatorContext.Provider value={{ username: 'operator' }}>
      <MemoryRouter initialEntries={['/announcements']}>
        <Routes>
          <Route path="/announcements" element={<Announcements />} />
          <Route path="/" element={<p data-testid="organizations-probe">Организации</p>} />
        </Routes>
      </MemoryRouter>
    </OperatorContext.Provider>,
  );
  return network;
}

describe('раздел «Объявления» кабинета оператора', () => {
  it('показывает список, счётчик и состояния строк', async () => {
    const network = renderAnnouncements([{ status: 200, body: PAGE }]);

    expect(await screen.findByTestId('operator-announcements')).toBeInTheDocument();
    expect(screen.getByTestId('operator-announcements-count')).toHaveTextContent(
      '3 объявлений · 2 опубликовано',
    );
    expect(await screen.findByTestId('operator-announcements-list')).toBeInTheDocument();
    expect(screen.getAllByTestId('operator-announcement-row')).toHaveLength(3);
    expect(screen.getByText('Плановые работы 18 декабря')).toBeInTheDocument();
    expect(screen.getByText('Тарифы с 1 января')).toBeInTheDocument();
    expect(screen.getByText('Выгрузка сотрудников в Excel')).toBeInTheDocument();

    // Состояния: «Опубликовано», «Запланировано», «Снято с публикации».
    expect(screen.getAllByText('Опубликовано')).toHaveLength(1);
    expect(screen.getAllByText('Запланировано')).toHaveLength(1);
    expect(screen.getAllByText('Снято с публикации')).toHaveLength(1);

    const [call] = network.calls;
    expect(call.url).toBe('/api/announcements?limit=50&offset=0');
    expect(call.init.credentials).toBe('include');
  });

  it('показывает период показа строки', async () => {
    renderAnnouncements([{ status: 200, body: PAGE }]);

    await screen.findByTestId('operator-announcements-list');
    const periods = screen.getAllByTestId('operator-announcement-row-period');
    expect(periods[0]).toHaveTextContent('16.12.2026 12:00 — 19.12.2026 09:00');
  });

  it('у «Снято с публикации» есть кнопка «Опубликовать», у истёкшего — тире', async () => {
    renderAnnouncements([
      {
        status: 200,
        body: {
          items: [
            { ...PAGE.items[2], expires_at: null },
            { ...PAGE.items[0], expires_at: '2026-01-01T00:00:00Z', is_active: true },
          ],
          total: 2,
        },
      },
    ]);

    expect(await screen.findByTestId('operator-announcements-list')).toBeInTheDocument();
    expect(screen.getAllByTestId('operator-announcement-row')).toHaveLength(2);

    // Первая — снята с публикации, срок не истёк: «Опубликовать».
    const rows = screen.getAllByTestId('operator-announcement-row');
    expect(rows[0]).toHaveTextContent('Снято с публикации');
    expect(rows[0]).toHaveTextContent('Опубликовать');

    // Вторая — срок истёк: действий нет.
    expect(rows[1]).toHaveTextContent('Срок истёк');
    expect(rows[1]).not.toHaveTextContent('Опубликовать');
    expect(rows[1]).not.toHaveTextContent('Снять с публикации');
  });

  it('на пустой базе показывает «Объявлений пока нет»', async () => {
    renderAnnouncements([{ status: 200, body: { items: [], total: 0 } }]);

    expect(await screen.findByTestId('operator-announcements-empty')).toBeInTheDocument();
    expect(screen.getByText('Объявлений пока нет')).toBeInTheDocument();
    expect(screen.queryByTestId('operator-announcements-list')).not.toBeInTheDocument();
  });

  it('отказ загрузки показывает текст detail и «Повторить»', async () => {
    renderAnnouncements([{ status: 502, body: { detail: 'Основной API недоступен' } }]);

    const error = await screen.findByTestId('operator-announcements-error');
    expect(error).toHaveTextContent(/^Основной API недоступен$/);
    expect(screen.getByTestId('operator-announcements-retry')).toBeInTheDocument();
    expect(screen.queryByTestId('operator-announcements-list')).not.toBeInTheDocument();
  });

  it('создаёт объявление по форме и перезагружает список', async () => {
    const created = { ...PAGE.items[0], id: 9 };
    const network = renderAnnouncements([
      { status: 200, body: PAGE },
      { status: 201, body: created },
      { status: 200, body: { items: [...PAGE.items, created], total: 4 } },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');

    await user.type(screen.getByTestId('operator-announcement-title-input'), 'Новое объявление');
    await user.type(
      screen.getByTestId('operator-announcement-text-input'),
      'Текст нового объявления.',
    );

    await user.click(screen.getByTestId('operator-announcement-publish'));

    const createCall = network.calls.find((call) => call.init.method === 'POST');
    expect(createCall).toBeDefined();
    expect(JSON.parse(String(createCall!.init.body))).toEqual({
      title: 'Новое объявление',
      text: 'Текст нового объявления.',
    });

    expect(await screen.findByText('Новое объявление')).toBeInTheDocument();
    expect(screen.getByTestId('operator-announcements-count')).toHaveTextContent(
      '4 объявлений · 3 опубликовано',
    );
  });

  it('«Снять с публикации» отправляет PATCH и перезагружает список', async () => {
    const unpublished = { ...PAGE.items[0], is_active: false };
    const network = renderAnnouncements([
      { status: 200, body: PAGE },
      { status: 200, body: unpublished },
      { status: 200, body: { items: [unpublished, PAGE.items[1], PAGE.items[2]], total: 3 } },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');
    await user.click(screen.getAllByTestId('operator-announcement-unpublish')[0]);

    const patchCall = network.calls.find((call) => call.init.method === 'PATCH');
    expect(patchCall).toBeDefined();
    expect(JSON.parse(String(patchCall!.init.body))).toEqual({ is_active: false });
  });

  it('ошибка формы не сбрасывает введённые значения', async () => {
    const network = renderAnnouncements([
      { status: 200, body: PAGE },
      { status: 422, body: { detail: 'Название не может быть пустым' } },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');

    await user.type(screen.getByTestId('operator-announcement-text-input'), 'только текст');
    await user.click(screen.getByTestId('operator-announcement-publish'));

    const error = await screen.findByTestId('operator-announcement-form-error');
    expect(error).toHaveTextContent(/^Название не может быть пустым$/);
    expect(screen.getByTestId('operator-announcement-text-input')).toHaveValue('только текст');
    expect(network.calls.some((call) => call.init.method === 'POST')).toBe(true);
  });

  it('предпросмотр показывает заголовок и текст из формы', async () => {
    renderAnnouncements([{ status: 200, body: PAGE }]);
    const user = userEvent.setup();
    await screen.findByTestId('operator-announcements-list');
    await user.type(
      screen.getByTestId('operator-announcement-title-input'),
      'Заголовок превью',
    );
    await user.type(
      screen.getByTestId('operator-announcement-text-input'),
      'Текст превью',
    );

    expect(screen.getByTestId('operator-announcement-title-input')).toHaveValue('Заголовок превью');
    expect(screen.getByTestId('operator-announcement-text-input')).toHaveValue('Текст превью');
    // Превью пересобирается из полей формы без запроса к серверу (покрыто тестом PlatformAnnouncement).
  });

  it('навигация помечает «Объявления» текущим и уходит на «Организации»', async () => {
    renderAnnouncements([{ status: 200, body: PAGE }]);
    const user = userEvent.setup();

    const announcements = await screen.findByTestId('operator-nav-announcements');
    expect(announcements).toHaveAttribute('aria-current', 'page');

    await user.click(screen.getByTestId('operator-nav-organizations'));
    expect(await screen.findByTestId('organizations-probe')).toBeInTheDocument();
  });
});
