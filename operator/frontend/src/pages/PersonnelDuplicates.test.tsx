import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { PersonnelDuplicates } from './PersonnelDuplicates';
import { OperatorContext } from '../auth/operatorContext';
import { mockFetch } from '../test/mockFetch';
import type { MockResponse, MockStep } from '../test/mockFetch';

const CARD_ONE = {
  id: 'e1',
  full_name: 'Петров Сергей Михайлович',
  personnel_number: '0147',
  alias_numbers: [],
  phone: '+7 (495) 112-33-44',
  identity_status: 'confirmed' as const,
  is_archived: false,
  sources: { residents: 2, inflow: 1, outflow: 0, archive: 0, custom: 0, payments: 2 },
  created_at: '2026-12-01T10:00:00Z',
};
const CARD_TWO = {
  id: 'e2',
  full_name: 'Петров С.М.',
  personnel_number: '0147',
  alias_numbers: ['0147А'],
  phone: '+7 (495) 112-33-44',
  identity_status: 'confirmed' as const,
  is_archived: false,
  sources: { residents: 0, inflow: 1, outflow: 1, archive: 0, custom: 1, payments: 2 },
  created_at: '2026-12-02T10:00:00Z',
};
const CARD_ARCHIVE = {
  id: 'e3',
  full_name: 'Петров Сергей',
  personnel_number: null,
  alias_numbers: ['0147'],
  phone: null,
  identity_status: 'pending' as const,
  is_archived: true,
  sources: { residents: 0, inflow: 0, outflow: 0, archive: 1, custom: 0, payments: 0 },
  created_at: '2026-12-03T10:00:00Z',
};
const CARD_BY_NAME_ONE = {
  ...CARD_ONE,
  id: 'n1',
  full_name: 'Иванова Анна Павловна',
  personnel_number: '0203',
};
const CARD_BY_NAME_TWO = {
  ...CARD_TWO,
  id: 'n2',
  full_name: 'Иванова Анна Павловна',
  personnel_number: '0203',
};

const BY_NUMBER_GROUP = {
  key: '1:0147',
  value: '0147',
  organization_id: 1,
  cards: [CARD_ONE, CARD_TWO, CARD_ARCHIVE],
};
const BY_NAME_GROUP = {
  key: '1:иванова анна павловна',
  value: 'Иванова Анна Павловна',
  organization_id: 1,
  cards: [CARD_BY_NAME_ONE, CARD_BY_NAME_TWO],
};
const PAGE = {
  by_number: [BY_NUMBER_GROUP],
  by_name: [BY_NAME_GROUP],
};
const SECOND_BY_NUMBER_GROUP = {
  key: '1:0203',
  value: '0203',
  organization_id: 1,
  cards: [CARD_BY_NAME_ONE, CARD_BY_NAME_TWO],
};
const PAGE_WITH_TWO_GROUPS = {
  by_number: [BY_NUMBER_GROUP, SECOND_BY_NUMBER_GROUP],
  by_name: [],
};
const OVERLAP_PAGE = {
  by_number: [{ ...BY_NUMBER_GROUP, cards: [CARD_ONE, CARD_TWO] }],
  by_name: [
    {
      key: '1:петров сергей михайлович',
      value: 'Петров Сергей Михайлович',
      organization_id: 1,
      cards: [CARD_ONE, CARD_TWO],
    },
  ],
};
const OVERLAP_AFTER = {
  by_number: [{ ...BY_NUMBER_GROUP, cards: [CARD_TWO, CARD_ARCHIVE] }],
  by_name: [],
};
const EMPTY = { by_number: [], by_name: [] };
const MERGED = {
  ok: true,
  kept_id: 'e1',
  removed_ids: ['e2', 'e3'],
  moved: {
    residents: 2,
    inflow: 2,
    outflow: 1,
    archive: 1,
    custom: 1,
    payments: 4,
    events: 3,
    aliases: 2,
    notes: 0,
    plans: 0,
    arrivals: 0,
  },
};

function renderPage(steps: MockStep[]) {
  const network = mockFetch(steps);
  render(
    <OperatorContext.Provider value={{ username: 'operator' }}>
      <MemoryRouter initialEntries={['/personnel-duplicates']}>
        <Routes>
          <Route path="/personnel-duplicates" element={<PersonnelDuplicates />} />
          <Route path="/" element={<p data-testid="organizations-probe">Организации</p>} />
        </Routes>
      </MemoryRouter>
    </OperatorContext.Provider>,
  );
  return network;
}

describe('страница «Дубли персонала» кабинета оператора', () => {
  it('показывает загрузку с прочерками в счётчиках вкладок', () => {
    renderPage([
      () =>
        new Promise(() => {
          // Ответ не приходит: проверяем состояние загрузки.
        }),
    ]);

    expect(screen.getByRole('status')).toHaveTextContent('Загружаем дубли…');
    expect(screen.getByTestId('duplicates-tab-number')).toHaveTextContent('—');
    expect(screen.getByTestId('duplicates-tab-name')).toHaveTextContent('—');
  });

  it('показывает группы, карточки, счётчики, алиасы, статус и бейдж «Архив»', async () => {
    renderPage([{ status: 200, body: PAGE }]);

    const group = await screen.findByTestId('duplicates-group-1:0147');
    expect(screen.getByTestId('duplicates-tab-number')).toHaveTextContent('1');
    expect(screen.getByTestId('duplicates-tab-name')).toHaveTextContent('1');
    expect(within(group).getAllByTestId(/^duplicates-card-/)).toHaveLength(3);
    expect(within(group).getByText('Петров Сергей Михайлович')).toBeInTheDocument();
    expect(within(group).getByText(/0147А/)).toBeInTheDocument();
    expect(within(group).getAllByText('+7 (495) 112-33-44')).toHaveLength(2);
    expect(within(group).getByText('Архив', { selector: '.badge' })).toBeInTheDocument();
    expect(screen.getByTestId('duplicates-merge-1:0147')).toBeDisabled();

    await userEvent.setup().click(screen.getByTestId('duplicates-tab-name'));
    const nameGroup = await screen.findByTestId('duplicates-group-1:иванова анна павловна');
    expect(within(nameGroup).getAllByTestId(/^duplicates-card-/)).toHaveLength(2);
  });

  it('показывает «Дублей нет» на пустой выдаче', async () => {
    renderPage([{ status: 200, body: EMPTY }]);

    expect(await screen.findByText('Дублей нет')).toBeInTheDocument();
    expect(screen.queryByTestId(/^duplicates-group-/)).not.toBeInTheDocument();
  });

  it('показывает ошибку загрузки дословно и повторяет запрос', async () => {
    const network = renderPage([
      { status: 502, body: { detail: 'Основной API недоступен' } },
      { status: 200, body: PAGE },
    ]);
    const user = userEvent.setup();

    const error = await screen.findByTestId('duplicates-error');
    expect(error).toHaveTextContent('Основной API недоступен');
    await user.click(screen.getByTestId('duplicates-status'));

    expect(await screen.findByTestId('duplicates-group-1:0147')).toBeInTheDocument();
    expect(network.calls).toHaveLength(2);
    expect(network.calls[1].url).toBe('/api/personnel-duplicates');
  });

  it('выбирает ровно одну карточку и отправляет keep_id с остальными id', async () => {
    const network = renderPage([
      { status: 200, body: PAGE },
      { status: 200, body: MERGED },
      { status: 200, body: EMPTY },
    ]);
    const user = userEvent.setup();
    await screen.findByTestId('duplicates-group-1:0147');

    const keepOne = screen.getByTestId('duplicates-keep-e1');
    const keepTwo = screen.getByTestId('duplicates-keep-e2');
    const mergeButton = screen.getByTestId('duplicates-merge-1:0147');
    expect(mergeButton).toBeDisabled();

    await user.click(keepOne);
    expect(keepOne).toBeChecked();
    expect(mergeButton).toBeEnabled();

    await user.click(keepTwo);
    expect(keepOne).not.toBeChecked();
    expect(keepTwo).toBeChecked();
    expect(mergeButton).toBeEnabled();

    await user.click(mergeButton);

    const call = network.calls[1];
    expect(call.url).toBe('/api/personnel-duplicates/merge');
    expect(call.init.method).toBe('POST');
    expect(JSON.parse(String(call.init.body))).toEqual({
      keep_id: 'e2',
      remove_ids: ['e1', 'e3'],
    });
    expect(await screen.findByText('Объединено карточек: 3')).toBeInTheDocument();
    expect(await screen.findByTestId('duplicates-empty')).toBeInTheDocument();
    expect(network.calls[2].url).toBe('/api/personnel-duplicates');
  });

  it('блокирует чекбоксы и кнопку на время отправки', async () => {
    let resolveMerge: (response: MockResponse) => void = () => undefined;
    const pending = new Promise<MockResponse>((resolve) => {
      resolveMerge = resolve;
    });
    renderPage([{ status: 200, body: PAGE }, () => pending, { status: 200, body: PAGE }]);
    const user = userEvent.setup();
    await screen.findByTestId('duplicates-group-1:0147');

    await user.click(screen.getByTestId('duplicates-keep-e1'));
    await user.click(screen.getByTestId('duplicates-merge-1:0147'));

    expect(screen.getByTestId('duplicates-merge-1:0147')).toBeDisabled();
    expect(screen.getByTestId('duplicates-merge-1:0147')).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByTestId('duplicates-keep-e1')).toBeDisabled();
    expect(screen.getByTestId('duplicates-keep-e2')).toBeDisabled();

    resolveMerge({ status: 200, body: MERGED });
    await waitFor(() => expect(screen.getByTestId('duplicates-keep-e2')).toBeEnabled());
  });

  it('во время отправки блокирует чекбоксы и «ОК» во всех группах', async () => {
    let resolveMerge: (response: MockResponse) => void = () => undefined;
    const pending = new Promise<MockResponse>((resolve) => {
      resolveMerge = resolve;
    });
    renderPage([
      { status: 200, body: PAGE_WITH_TWO_GROUPS },
      () => pending,
      { status: 200, body: PAGE_WITH_TWO_GROUPS },
    ]);
    const user = userEvent.setup();
    await screen.findByTestId('duplicates-group-1:0147');

    await user.click(screen.getByTestId('duplicates-keep-n1'));
    expect(screen.getByTestId('duplicates-merge-1:0203')).toBeEnabled();
    await user.click(screen.getByTestId('duplicates-keep-e1'));
    await user.click(screen.getByTestId('duplicates-merge-1:0147'));

    expect(screen.getByTestId('duplicates-merge-1:0147')).toBeDisabled();
    expect(screen.getByTestId('duplicates-merge-1:0203')).toBeDisabled();
    for (const testId of [
      'duplicates-keep-e1',
      'duplicates-keep-e2',
      'duplicates-keep-n1',
      'duplicates-keep-n2',
    ]) {
      expect(screen.getByTestId(testId)).toBeDisabled();
    }

    resolveMerge({ status: 200, body: MERGED });
    await screen.findByText('Объединено карточек: 3');
    await waitFor(() => expect(screen.getByTestId('duplicates-keep-n1')).toBeEnabled());
  });

  it('после перезагрузки сброшенный выбор не делает «ОК» активной и не отправляет старый id', async () => {
    const network = renderPage([
      { status: 200, body: OVERLAP_PAGE },
      { status: 200, body: { ...MERGED, kept_id: 'e2', removed_ids: ['e1'] } },
      { status: 200, body: OVERLAP_AFTER },
    ]);
    const user = userEvent.setup();
    await screen.findByTestId('duplicates-group-1:0147');

    await user.click(screen.getByTestId('duplicates-keep-e1'));
    await user.click(screen.getByTestId('duplicates-tab-name'));
    await user.click(screen.getByTestId('duplicates-keep-e2'));
    await user.click(screen.getByTestId('duplicates-merge-1:петров сергей михайлович'));

    expect(await screen.findByTestId('duplicates-empty')).toBeInTheDocument();
    await user.click(screen.getByTestId('duplicates-tab-number'));

    expect(await screen.findByTestId('duplicates-group-1:0147')).toBeInTheDocument();
    expect(screen.getByTestId('duplicates-merge-1:0147')).toBeDisabled();
    expect(screen.queryByTestId('duplicates-keep-e1')).not.toBeInTheDocument();
    expect(network.calls).toHaveLength(3);
  });

  it('показывает ошибку слияния дословно, сохраняет выбор и не перезагружает список', async () => {
    const network = renderPage([
      { status: 200, body: PAGE },
      { status: 409, body: { detail: 'Состав дублей изменился. Обновите страницу' } },
    ]);
    const user = userEvent.setup();
    await screen.findByTestId('duplicates-group-1:0147');

    await user.click(screen.getByTestId('duplicates-keep-e1'));
    await user.click(screen.getByTestId('duplicates-merge-1:0147'));

    const error = await screen.findByTestId('duplicates-error');
    expect(error).toHaveTextContent('Состав дублей изменился. Обновите страницу');
    expect(screen.getByTestId('duplicates-keep-e1')).toBeChecked();
    expect(screen.getByTestId('duplicates-group-1:0147')).toBeInTheDocument();
    expect(network.calls).toHaveLength(2);
    expect(screen.queryByText(/Объединено карточек/)).not.toBeInTheDocument();
  });

  it('показывает пункт навигации «Дубли персонала» и уходит в организации', async () => {
    renderPage([{ status: 200, body: PAGE }]);
    const user = userEvent.setup();

    const nav = await screen.findByTestId('operator-nav-personnel-duplicates');
    expect(nav).toHaveAttribute('aria-current', 'page');
    expect(nav).toHaveTextContent('Дубли персонала');

    await user.click(screen.getByTestId('operator-nav-organizations'));
    expect(await screen.findByTestId('organizations-probe')).toBeInTheDocument();
  });
});
