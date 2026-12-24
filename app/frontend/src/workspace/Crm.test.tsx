import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockFetch } from '../test/mockFetch';
import { Crm } from './Crm';

afterEach(() => vi.unstubAllGlobals());

const INDIVIDUAL = {
  id: 1,
  kind: 'individual' as const,
  name: 'Мария Ковальчук',
  phone: '+7 (921) 555-18-42',
  email: 'maria@example.com',
  inn: null,
  created_at: '2026-12-24T10:00:00Z',
};

const LEGAL = {
  id: 2,
  kind: 'legal_entity' as const,
  name: 'ООО «Вектор Фасад»',
  phone: null,
  email: 'office@example.com',
  inn: '7707083893',
  created_at: '2026-12-23T09:00:00Z',
};

function renderCrm(initial: string): ReturnType<typeof render> {
  return render(
    <MemoryRouter initialEntries={[initial]}>
      <Routes>
        <Route path="/cabinet/crm" element={<Crm />} />
        <Route path="/cabinet/crm/:cardId" element={<Crm />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('список CRM', () => {
  it('показывает загрузку и карточки организации', async () => {
    mockFetch(() => ({ status: 200, body: [INDIVIDUAL, LEGAL] }));

    renderCrm('/cabinet/crm');

    expect(screen.getByText('Загружаем карточки…')).toBeInTheDocument();
    const list = await screen.findByTestId('crm-list');
    expect(list).toContainElement(screen.getByTestId('crm-card-1'));
    expect(list).toContainElement(screen.getByTestId('crm-card-2'));
    expect(screen.getByTestId('crm-card-1')).toHaveTextContent('Мария Ковальчук');
    expect(screen.getByTestId('crm-card-1')).toHaveTextContent('Физическое лицо');
    expect(screen.getByTestId('crm-card-2')).toHaveTextContent('ООО «Вектор Фасад»');
    expect(screen.getByTestId('crm-card-2')).toHaveTextContent('7707083893');
    expect(screen.getByText('2 контакта')).toBeInTheDocument();
    // Доступное имя строки — её видимый текст: отдельный aria-label его не подменяет.
    expect(screen.getByTestId('crm-card-1')).not.toHaveAttribute('aria-label');
    expect(screen.getByTestId('crm-card-1')).toHaveAccessibleName(
      /Мария Ковальчук.*Физическое лицо.*\+7 \(921\) 555-18-42.*maria@example\.com/,
    );
  });

  it('склоняет счётчик контактов по числу', async () => {
    mockFetch(() => ({ status: 200, body: [INDIVIDUAL] }));

    renderCrm('/cabinet/crm');

    await screen.findByTestId('crm-list');
    expect(screen.getByText('1 контакт')).toBeInTheDocument();
  });

  it('показывает пустое состояние с кнопкой добавления', async () => {
    mockFetch(() => ({ status: 200, body: [] }));

    renderCrm('/cabinet/crm');

    const empty = await screen.findByTestId('crm-empty');
    expect(empty).toHaveTextContent('Карточек пока нет');
    expect(screen.getByTestId('crm-add-empty')).toBeInTheDocument();
  });

  it('показывает ошибку загрузки и повторяет запрос', async () => {
    let calls = 0;
    mockFetch(() => {
      calls += 1;
      return calls === 1 ? { status: 500, body: {} } : { status: 200, body: [INDIVIDUAL] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');

    expect(await screen.findByTestId('crm-error')).toHaveTextContent('Запрос не удался (500)');
    // В состоянии ошибки форму не открыть: на экране ровно один crm-error.
    expect(screen.getByTestId('crm-add')).toBeDisabled();
    await user.click(screen.getByTestId('crm-add'));
    expect(screen.queryByTestId('crm-submit')).not.toBeInTheDocument();
    expect(screen.getAllByTestId('crm-error')).toHaveLength(1);
    await user.click(screen.getByTestId('crm-retry'));
    expect(await screen.findByTestId('crm-card-1')).toBeInTheDocument();
    expect(calls).toBe(2);
  });
});

describe('создание CRM-карточки', () => {
  it('по умолчанию выбирает физлицо, отправляет поля и уводит на карточку', async () => {
    const requests: { url: string; body: unknown }[] = [];
    const created = {
      ...INDIVIDUAL,
      id: 7,
      name: 'Мария Ковальчук',
      phone: '+7 (921) 555-18-42',
      email: null,
    };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        requests.push({ url, body: JSON.parse(String(init.body)) });
        return { status: 201, body: created };
      }
      if (url.endsWith('/api/crm/cards/7')) return { status: 200, body: created };
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));

    expect(screen.getByTestId('crm-kind-individual')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('crm-kind-legal')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByTestId('crm-name')).toHaveFocus();
    expect(screen.queryByTestId('crm-inn')).not.toBeInTheDocument();
    await user.type(screen.getByTestId('crm-name'), 'Мария Ковальчук');
    await user.type(screen.getByTestId('crm-phone'), '+7 (921) 555-18-42');
    await user.type(screen.getByTestId('crm-email'), 'maria@example.com');
    await user.click(screen.getByTestId('crm-submit'));

    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
    expect(screen.getByTestId('crm-card-kind')).toHaveTextContent('Физическое лицо');
    expect(requests).toEqual([
      {
        url: '/api/crm/cards',
        body: {
          kind: 'individual',
          name: 'Мария Ковальчук',
          phone: '+7 (921) 555-18-42',
          email: 'maria@example.com',
          inn: null,
        },
      },
    ]);
  });

  it('показывает поле ИНН для юрлица и отправляет его', async () => {
    const requests: unknown[] = [];
    const created = { ...LEGAL, id: 9, phone: null, email: null };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        requests.push(JSON.parse(String(init.body)));
        return { status: 201, body: created };
      }
      if (url.endsWith('/api/crm/cards/9')) return { status: 200, body: created };
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));
    await user.click(screen.getByTestId('crm-kind-legal'));

    expect(screen.getByTestId('crm-kind-legal')).toHaveAttribute('aria-pressed', 'true');
    await user.type(screen.getByTestId('crm-name'), 'ООО «Вектор Фасад»');
    await user.type(screen.getByTestId('crm-inn'), '7707083893');
    await user.click(screen.getByTestId('crm-submit'));

    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-kind')).toHaveTextContent('Юридическое лицо');
    expect(screen.getByTestId('crm-card-inn')).toHaveTextContent('7707083893');
    expect(requests).toEqual([
      {
        kind: 'legal_entity',
        name: 'ООО «Вектор Фасад»',
        phone: null,
        email: null,
        inn: '7707083893',
      },
    ]);
  });

  it('показывает текст 422 под формой и не переводит на карточку', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards') && init?.method === 'POST') {
        return { status: 422, body: { detail: 'Укажите телефон для физического лица' } };
      }
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));
    await user.type(screen.getByTestId('crm-name'), 'Иван');
    await user.click(screen.getByTestId('crm-submit'));

    expect(await screen.findByTestId('crm-error')).toHaveTextContent(
      'Укажите телефон для физического лица',
    );
    expect(screen.getByTestId('crm-submit')).toBeEnabled();
    expect(screen.queryByTestId('crm-card')).not.toBeInTheDocument();
  });

  it('закрывает форму по «Отмена»', async () => {
    mockFetch(() => ({ status: 200, body: [] }));
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');
    await screen.findByTestId('crm-empty');
    await user.click(screen.getByTestId('crm-add'));
    expect(screen.getByTestId('crm-submit')).toBeInTheDocument();

    await user.click(screen.getByTestId('crm-cancel'));
    expect(screen.queryByTestId('crm-submit')).not.toBeInTheDocument();
  });
});

describe('страница CRM-карточки', () => {
  it('показывает поля физлица и дату создания', async () => {
    mockFetch(() => ({ status: 200, body: INDIVIDUAL }));

    renderCrm('/cabinet/crm/1');

    expect(screen.getByTestId('crm-back')).toHaveAttribute('href', '/cabinet/crm');
    expect(screen.getByTestId('crm-back')).toHaveTextContent('К списку');
    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
    expect(screen.getByTestId('crm-card-kind')).toHaveTextContent('Физическое лицо');
    expect(screen.getByTestId('crm-card-phone')).toHaveTextContent('+7 (921) 555-18-42');
    expect(screen.getByTestId('crm-card-email')).toHaveTextContent('maria@example.com');
    expect(screen.getByTestId('crm-card-inn')).toHaveTextContent('Не указан');
  });

  it('показывает 404 дословно и не предлагает повтор', async () => {
    mockFetch(() => ({ status: 404, body: { detail: 'Карточка не найдена' } }));

    renderCrm('/cabinet/crm/999');

    expect(await screen.findByTestId('crm-error')).toHaveTextContent('Карточка не найдена');
    expect(screen.queryByTestId('crm-retry')).not.toBeInTheDocument();
  });

  it('повторяет загрузку карточки после ошибки', async () => {
    let calls = 0;
    mockFetch(() => {
      calls += 1;
      return calls === 1 ? { status: 500, body: {} } : { status: 200, body: LEGAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/2');

    expect(await screen.findByTestId('crm-error')).toHaveTextContent('Запрос не удался (500)');
    await user.click(screen.getByTestId('crm-retry'));
    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-inn')).toHaveTextContent('7707083893');
    await waitFor(() => expect(calls).toBe(2));
  });
});
