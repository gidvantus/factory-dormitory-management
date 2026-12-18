import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { Announcements } from './Announcements';
import { OperatorContext } from '../auth/operatorContext';
import { mockFetch } from '../test/mockFetch';
import type { MockStep } from '../test/mockFetch';

/** ISO-момент относительно «сейчас»: тесты не зависят от календарной даты. */
function iso(minutesFromNow: number): string {
  return new Date(Date.now() + minutesFromNow * 60_000).toISOString();
}

function announcement(overrides: Record<string, unknown>) {
  return {
    id: 7,
    title: 'Плановые работы 18 декабря',
    text: 'В ночь с 18 на 19 декабря с 01:00 до 05:00 кабинет будет недоступен.',
    published_at: iso(-60 * 24),
    expires_at: iso(60 * 24),
    is_active: true,
    author_id: 1,
    organization_id: null,
    created_at: iso(-60 * 25),
    updated_at: iso(-60 * 24),
    ...overrides,
  };
}

const PUBLISHED = announcement({ id: 7 });
const SCHEDULED = announcement({
  id: 3,
  title: 'Тарифы с 1 января',
  text: 'С 1 января 2027 года минимальный тариф — 3 900 ₽ в месяц.',
  published_at: iso(60 * 24),
  expires_at: iso(60 * 48),
});
const INACTIVE = announcement({
  id: 5,
  title: 'Выгрузка сотрудников в Excel',
  text: 'В разделе «Персонал» появилась выгрузка.',
  is_active: false,
});
const EXPIRED = announcement({
  id: 9,
  title: 'Прошедшее объявление',
  text: 'Срок показа закончился.',
  published_at: iso(-60 * 48),
  expires_at: iso(-60),
});

const PAGE = { items: [PUBLISHED, SCHEDULED, INACTIVE, EXPIRED], total: 4 };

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
      '4 объявлений · 1 опубликовано',
    );
    expect(await screen.findByTestId('operator-announcements-list')).toBeInTheDocument();
    expect(screen.getAllByTestId('operator-announcement-row')).toHaveLength(4);
    expect(screen.getByText(PUBLISHED.title)).toBeInTheDocument();
    expect(screen.getByText(SCHEDULED.title)).toBeInTheDocument();
    expect(screen.getByText(INACTIVE.title)).toBeInTheDocument();
    expect(screen.getByText(EXPIRED.title)).toBeInTheDocument();

    // Состояния: по одной строке каждого вида.
    expect(screen.getAllByText('Опубликовано')).toHaveLength(1);
    expect(screen.getAllByText('Запланировано')).toHaveLength(1);
    expect(screen.getAllByText('Снято с публикации')).toHaveLength(1);
    expect(screen.getAllByText('Срок истёк')).toHaveLength(1);

    const [call] = network.calls;
    expect(call.url).toBe('/api/announcements?limit=50&offset=0');
    expect(call.init.credentials).toBe('include');
  });

  it('показывает период показа строки', async () => {
    renderAnnouncements([{ status: 200, body: { items: [PUBLISHED], total: 1 } }]);

    await screen.findByTestId('operator-announcements-list');
    const period = screen.getByTestId('operator-announcement-row-period');
    // Формат без пересчёта часового пояса: `дд.мм.гггг чч:мм — дд.мм.гггг чч:мм`.
    expect(period).toHaveTextContent(
      /\d{2}\.\d{2}\.\d{4} \d{2}:\d{2} — \d{2}\.\d{2}\.\d{4} \d{2}:\d{2}/,
    );
  });

  it('у «Снято с публикации» есть «Опубликовать», у истёкшего — тире', async () => {
    renderAnnouncements([{ status: 200, body: { items: [INACTIVE, EXPIRED], total: 2 } }]);

    expect(await screen.findByTestId('operator-announcements-list')).toBeInTheDocument();
    const rows = screen.getAllByTestId('operator-announcement-row');
    expect(rows[0]).toHaveTextContent('Снято с публикации');
    expect(rows[0]).toHaveTextContent('Опубликовать');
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
    const network = renderAnnouncements([
      { status: 502, body: { detail: 'Основной API недоступен' } },
      { status: 200, body: PAGE },
    ]);
    const user = userEvent.setup();

    const error = await screen.findByTestId('operator-announcements-error');
    expect(error).toHaveTextContent(/^Основной API недоступен$/);
    expect(screen.queryByTestId('operator-announcements-list')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('operator-announcements-retry'));

    expect(await screen.findByTestId('operator-announcements-list')).toBeInTheDocument();
    expect(network.calls).toHaveLength(2);
  });

  it('создаёт объявление по форме, показывает превью и перезагружает список', async () => {
    const created = announcement({ id: 11, title: 'Праздничный график' });
    const network = renderAnnouncements([
      { status: 200, body: PAGE },
      { status: 200, body: created },
      { status: 200, body: { items: [created, ...PAGE.items], total: 5 } },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');
    expect(screen.getByTestId('operator-announcement-preview')).toHaveTextContent(
      'Заполните заголовок и текст',
    );

    await user.type(screen.getByTestId('operator-announcement-title-input'), 'Праздничный график');
    await user.type(
      screen.getByTestId('operator-announcement-text-input'),
      'Текст нового объявления.',
    );

    // Превью — тот же компонент и те же data-testid, что у пользователя.
    expect(screen.getByTestId('platform-announcement-title')).toHaveTextContent(
      'Праздничный график',
    );
    expect(screen.getByTestId('platform-announcement-text')).toHaveTextContent(
      'Текст нового объявления.',
    );
    expect(screen.getByTestId('platform-announcement-close')).toBeDisabled();

    await user.click(screen.getByTestId('operator-announcement-publish'));

    const createCall = network.calls.find((call) => call.init.method === 'POST');
    expect(createCall).toBeDefined();
    expect(JSON.parse(String(createCall!.init.body))).toEqual({
      title: 'Праздничный график',
      text: 'Текст нового объявления.',
    });

    expect(await screen.findByText('Праздничный график')).toBeInTheDocument();
    expect(screen.getByTestId('operator-announcements-count')).toHaveTextContent(
      '5 объявлений · 2 опубликовано',
    );
  });

  it('передаёт даты показа как ISO UTC и не шлёт пустые поля', async () => {
    const created = announcement({ id: 12 });
    const network = renderAnnouncements([
      { status: 200, body: { items: [], total: 0 } },
      { status: 200, body: created },
      { status: 200, body: { items: [created], total: 1 } },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-empty');
    await user.type(screen.getByTestId('operator-announcement-title-input'), 'Новое');
    await user.type(screen.getByTestId('operator-announcement-text-input'), 'Текст');

    const starts = screen.getByTestId('operator-announcement-starts-input') as HTMLInputElement;
    const expires = screen.getByTestId('operator-announcement-expires-input') as HTMLInputElement;
    const startsValue = '2027-01-10T09:00';
    const expiresValue = '2027-01-12T18:30';
    fireEvent.change(starts, { target: { value: startsValue } });
    fireEvent.change(expires, { target: { value: expiresValue } });
    await user.click(screen.getByTestId('operator-announcement-publish'));

    const createCall = network.calls.find((call) => call.init.method === 'POST');
    expect(JSON.parse(String(createCall!.init.body))).toEqual({
      title: 'Новое',
      text: 'Текст',
      published_at: new Date(startsValue).toISOString(),
      expires_at: new Date(expiresValue).toISOString(),
    });
  });

  it('пустые поля не отправляются: ошибки под полями и POST нет', async () => {
    const network = renderAnnouncements([{ status: 200, body: PAGE }]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');
    await user.click(screen.getByTestId('operator-announcement-publish'));

    expect(await screen.findByTestId('operator-announcement-title-error')).toHaveTextContent(
      'Укажите заголовок',
    );
    expect(screen.getByTestId('operator-announcement-text-error')).toHaveTextContent(
      'Напишите текст объявления',
    );
    expect(screen.getByTestId('operator-announcement-title-input')).toHaveAttribute(
      'aria-invalid',
      'true',
    );
    expect(network.calls.some((call) => call.init.method === 'POST')).toBe(false);
  });

  it('конец показа раньше начала — ошибка под полем, POST не уходит', async () => {
    const network = renderAnnouncements([{ status: 200, body: PAGE }]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');
    await user.type(screen.getByTestId('operator-announcement-title-input'), 'Заголовок');
    await user.type(screen.getByTestId('operator-announcement-text-input'), 'Текст');
    fireEvent.change(screen.getByTestId('operator-announcement-starts-input'), {
      target: { value: '2027-01-12T18:30' },
    });
    fireEvent.change(screen.getByTestId('operator-announcement-expires-input'), {
      target: { value: '2027-01-10T09:00' },
    });
    await user.click(screen.getByTestId('operator-announcement-publish'));

    expect(await screen.findByTestId('operator-announcement-expires-error')).toHaveTextContent(
      'Конец показа должен быть позже начала',
    );
    expect(network.calls.some((call) => call.init.method === 'POST')).toBe(false);
  });

  it('отказ публикации показывает detail над кнопкой и не сбрасывает значения', async () => {
    const network = renderAnnouncements([
      { status: 200, body: PAGE },
      { status: 422, body: { detail: 'Название не может быть пустым' } },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');

    await user.type(screen.getByTestId('operator-announcement-title-input'), 'Заголовок');
    await user.type(screen.getByTestId('operator-announcement-text-input'), 'только текст');
    await user.click(screen.getByTestId('operator-announcement-publish'));

    const error = await screen.findByTestId('operator-announcement-form-error');
    expect(error).toHaveTextContent(/^Название не может быть пустым$/);
    expect(screen.getByTestId('operator-announcement-title-input')).toHaveValue('Заголовок');
    expect(screen.getByTestId('operator-announcement-text-input')).toHaveValue('только текст');
    expect(network.calls.some((call) => call.init.method === 'POST')).toBe(true);
  });

  it('«Снять с публикации» отправляет PATCH и перезагружает список', async () => {
    const unpublished = { ...PUBLISHED, is_active: false };
    const network = renderAnnouncements([
      { status: 200, body: PAGE },
      { status: 200, body: unpublished },
      {
        status: 200,
        body: {
          items: [unpublished, SCHEDULED, INACTIVE, EXPIRED],
          total: 4,
        },
      },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');
    await user.click(screen.getAllByTestId('operator-announcement-unpublish')[0]);

    const patchCall = network.calls.find((call) => call.init.method === 'PATCH');
    expect(patchCall).toBeDefined();
    expect(patchCall!.url).toBe('/api/announcements/7');
    expect(JSON.parse(String(patchCall!.init.body))).toEqual({ is_active: false });

    await waitFor(() => expect(screen.getAllByText('Снято с публикации')).toHaveLength(2));
  });

  it('«Опубликовать» у снятого отправляет PATCH is_active=true', async () => {
    const republished = { ...INACTIVE, is_active: true };
    const network = renderAnnouncements([
      { status: 200, body: { items: [INACTIVE], total: 1 } },
      { status: 200, body: republished },
      { status: 200, body: { items: [republished], total: 1 } },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');
    await user.click(screen.getByTestId('operator-announcement-republish'));

    const patchCall = network.calls.find((call) => call.init.method === 'PATCH');
    expect(patchCall).toBeDefined();
    expect(patchCall!.url).toBe('/api/announcements/5');
    expect(JSON.parse(String(patchCall!.init.body))).toEqual({ is_active: true });
    expect(await screen.findByText('Опубликовано')).toBeInTheDocument();
  });

  it('отказ действия строки показывает ошибку над списком, список остаётся', async () => {
    const network = renderAnnouncements([
      { status: 200, body: PAGE },
      { status: 502, body: { detail: 'Основной API недоступен' } },
    ]);
    const user = userEvent.setup();

    await screen.findByTestId('operator-announcements-list');
    await user.click(screen.getAllByTestId('operator-announcement-unpublish')[0]);

    const error = await screen.findByTestId('operator-announcement-error');
    expect(error).toHaveTextContent(/^Основной API недоступен$/);
    expect(screen.getByTestId('operator-announcements-list')).toBeInTheDocument();
    expect(screen.queryByTestId('operator-announcements-error')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(network.calls.filter((call) => call.init.method === 'PATCH')).toHaveLength(1),
    );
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
