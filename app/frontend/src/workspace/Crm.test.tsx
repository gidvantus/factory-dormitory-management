import { render, screen, waitFor, within } from '@testing-library/react';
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
  is_archived: false,
  created_at: '2026-12-24T10:00:00Z',
};

const LEGAL = {
  id: 2,
  kind: 'legal_entity' as const,
  name: 'ООО «Вектор Фасад»',
  phone: null,
  email: 'office@example.com',
  inn: '7707083893',
  is_archived: false,
  created_at: '2026-12-23T09:00:00Z',
};

const ARCHIVED_INDIVIDUAL = {
  ...INDIVIDUAL,
  id: 3,
  name: 'Елена Крылова',
  phone: '+7 (915) 440-61-28',
  email: 'e.krylova@example.com',
  is_archived: true,
  created_at: '2026-10-09T09:00:00Z',
};

const ARCHIVED_LEGAL = {
  ...LEGAL,
  id: 4,
  name: 'ООО «ПромЛиния»',
  email: null,
  inn: '5024123987',
  is_archived: true,
  created_at: '2026-09-21T09:00:00Z',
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

  it('показывает активные контакты отдельно от свёрнутого архива', async () => {
    mockFetch(() => ({ status: 200, body: [INDIVIDUAL, LEGAL, ARCHIVED_INDIVIDUAL] }));
    const user = userEvent.setup();

    renderCrm('/cabinet/crm');

    const list = await screen.findByTestId('crm-list');
    expect(within(list).getByTestId('crm-card-1')).toBeInTheDocument();
    expect(within(list).getByTestId('crm-card-2')).toBeInTheDocument();
    expect(within(list).queryByTestId('crm-card-3')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Контакты' })).toBeInTheDocument();
    expect(screen.getByText('2 контакта')).toBeInTheDocument();

    const section = screen.getByTestId('crm-archive-section');
    expect(section).not.toHaveAttribute('open');
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (1)');
    const archivedRow = screen.getByTestId('crm-card-3');
    expect(section).toContainElement(archivedRow);
    expect(archivedRow).toHaveAttribute('data-archived', 'true');
    expect(archivedRow).toHaveTextContent('Архив');
    expect(archivedRow).toHaveTextContent('Елена Крылова');

    await user.click(screen.getByTestId('crm-archive-summary'));
    expect(section).toHaveAttribute('open');
  });

  it('раскрывает архив и показывает «только архив» без пустого состояния', async () => {
    mockFetch(() => ({ status: 200, body: [ARCHIVED_INDIVIDUAL, ARCHIVED_LEGAL] }));

    renderCrm('/cabinet/crm');

    expect(await screen.findByTestId('crm-empty-active')).toHaveTextContent(
      'Активных контактов нет',
    );
    expect(screen.queryByTestId('crm-empty')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-list')).not.toBeInTheDocument();
    expect(screen.getByText('0 контактов')).toBeInTheDocument();
    expect(screen.getByTestId('crm-archive-section')).toHaveAttribute('open');
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (2)');
    expect(screen.getByTestId('crm-card-3')).toHaveAttribute('data-archived', 'true');
    expect(screen.getByTestId('crm-card-4')).toHaveAttribute('data-archived', 'true');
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

  it('показывает действия активной карточки', async () => {
    mockFetch(() => ({ status: 200, body: INDIVIDUAL }));

    renderCrm('/cabinet/crm/1');

    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-edit')).toHaveTextContent('Редактировать');
    expect(screen.getByTestId('crm-archive')).toHaveTextContent('В архив');
    expect(screen.queryByTestId('crm-restore')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-card-archive-badge')).not.toBeInTheDocument();
  });

  it('показывает бейдж и восстановление на архивной карточке', async () => {
    mockFetch(() => ({ status: 200, body: ARCHIVED_INDIVIDUAL }));

    renderCrm('/cabinet/crm/3');

    expect(await screen.findByTestId('crm-card')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-archive-badge')).toHaveTextContent('Архив');
    expect(screen.getByTestId('crm-restore')).toHaveTextContent('Восстановить');
    expect(screen.queryByTestId('crm-edit')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-archive')).not.toBeInTheDocument();
  });
});

describe('редактирование CRM-карточки', () => {
  it('предзаполняет и сохраняет физлицо, отправляя только изменённые поля', async () => {
    const requests: { url: string; method?: string; body: unknown }[] = [];
    const updated = { ...INDIVIDUAL, name: 'Мария Петровна Ковальчук' };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        requests.push({ url, method: init.method, body: JSON.parse(String(init.body)) });
        return { status: 200, body: updated };
      }
      return { status: 200, body: INDIVIDUAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));

    expect(screen.getByTestId('crm-edit-modal')).toBeInTheDocument();
    expect(screen.getByText('Редактировать карточку')).toBeInTheDocument();
    expect(screen.getByTestId('crm-edit-kind')).toHaveTextContent('Физическое лицо');
    expect(screen.getByTestId('crm-edit-name')).toHaveValue('Мария Ковальчук');
    expect(screen.getByTestId('crm-edit-phone')).toHaveValue('+7 (921) 555-18-42');
    expect(screen.getByTestId('crm-edit-email')).toHaveValue('maria@example.com');
    expect(screen.queryByTestId('crm-edit-inn')).not.toBeInTheDocument();
    expect(screen.getByTestId('crm-edit-submit')).toBeDisabled();

    await user.clear(screen.getByTestId('crm-edit-name'));
    await user.type(screen.getByTestId('crm-edit-name'), 'Мария Петровна Ковальчук');
    expect(screen.getByTestId('crm-edit-submit')).toBeEnabled();
    await user.click(screen.getByTestId('crm-edit-submit'));

    await waitFor(() => expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument());
    expect(requests).toEqual([
      {
        url: '/api/crm/cards/1',
        method: 'PATCH',
        body: { name: 'Мария Петровна Ковальчук' },
      },
    ]);
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Петровна Ковальчук');
  });

  it('предзаполняет и сохраняет юрлицо с ИНН', async () => {
    const requests: unknown[] = [];
    const updated = { ...LEGAL, inn: '7707083894' };
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/2') && init?.method === 'PATCH') {
        requests.push(JSON.parse(String(init.body)));
        return { status: 200, body: updated };
      }
      return { status: 200, body: LEGAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/2');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));

    expect(screen.getByTestId('crm-edit-kind')).toHaveTextContent('Юридическое лицо');
    expect(screen.getByTestId('crm-edit-name')).toHaveValue('ООО «Вектор Фасад»');
    expect(screen.getByTestId('crm-edit-inn')).toHaveValue('7707083893');
    expect(screen.getByTestId('crm-edit-phone')).toHaveValue('');
    expect(screen.getByTestId('crm-edit-email')).toHaveValue('office@example.com');
    expect(screen.getByTestId('crm-edit-submit')).toBeDisabled();

    await user.clear(screen.getByTestId('crm-edit-inn'));
    await user.type(screen.getByTestId('crm-edit-inn'), '7707083894');
    await user.click(screen.getByTestId('crm-edit-submit'));

    await waitFor(() => expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument());
    expect(requests).toEqual([{ inn: '7707083894' }]);
    expect(screen.getByTestId('crm-card-inn')).toHaveTextContent('7707083894');
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('ООО «Вектор Фасад»');
  });

  it('показывает ошибку 422 дословно и не закрывает модалку', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        return { status: 422, body: { detail: 'Укажите ФИО или наименование' } };
      }
      return { status: 200, body: INDIVIDUAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));
    await user.clear(screen.getByTestId('crm-edit-name'));
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Укажите ФИО или наименование',
    );
    expect(screen.getByTestId('crm-edit-modal')).toBeInTheDocument();
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
  });

  it('показывает 401 и сетевой fallback при правке дословно', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        return { status: 401, body: { detail: 'Требуется авторизация' } };
      }
      return { status: 200, body: INDIVIDUAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Сессия завершилась. Войдите в аккаунт снова.',
    );

    await user.click(screen.getByTestId('crm-edit-cancel'));
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        throw new Error('network');
      }
      return { status: 200, body: INDIVIDUAL };
    });
    await user.click(screen.getByTestId('crm-edit'));
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-submit'));

    expect(await screen.findByTestId('crm-edit-error')).toHaveTextContent(
      'Не удалось сохранить карточку. Проверьте соединение и попробуйте ещё раз.',
    );
  });

  it('закрывает модалку правки по «Отмена» без запроса', async () => {
    const fetchMock = mockFetch(() => ({ status: 200, body: INDIVIDUAL }));
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-edit'));
    await user.type(screen.getByTestId('crm-edit-name'), '!');
    await user.click(screen.getByTestId('crm-edit-cancel'));

    expect(screen.queryByTestId('crm-edit-modal')).not.toBeInTheDocument();
    const patchCalls = fetchMock.mock.calls.filter((call) => call[1]?.method === 'PATCH');
    expect(patchCalls).toHaveLength(0);
    expect(screen.getByTestId('crm-card-name')).toHaveTextContent('Мария Ковальчук');
  });
});

describe('архивирование и восстановление CRM-карточки', () => {
  it('подтверждает архивацию: отмена без запроса, успех переводит в архив', async () => {
    const requests: unknown[] = [];
    let archived = false;
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body));
        requests.push(body);
        archived = true;
        return { status: 200, body: { ...INDIVIDUAL, is_archived: archived } };
      }
      return { status: 200, body: archived ? { ...INDIVIDUAL, is_archived: true } : INDIVIDUAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-archive'));

    expect(screen.getByTestId('crm-archive-modal')).toBeInTheDocument();
    expect(screen.getByText('Перенести «Мария Ковальчук» в архив?')).toBeInTheDocument();
    expect(screen.getByTestId('crm-archive-modal')).toHaveTextContent(
      'Карточка уйдёт в архив. Данные сохранятся, восстановить можно в любой момент.',
    );
    await user.click(screen.getByTestId('crm-archive-cancel'));
    expect(screen.queryByTestId('crm-archive-modal')).not.toBeInTheDocument();
    expect(requests).toEqual([]);

    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));

    await waitFor(() => expect(screen.queryByTestId('crm-archive-modal')).not.toBeInTheDocument());
    expect(requests).toEqual([{ is_archived: true }]);
    expect(screen.getByTestId('crm-card-archive-badge')).toHaveTextContent('Архив');
    expect(screen.getByTestId('crm-restore')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-edit')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-archive')).not.toBeInTheDocument();
  });

  it('показывает ошибку архивации в модалке', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        return {
          status: 403,
          body: { detail: 'Доступ к разделу «CRM» отключён для вашей должности' },
        };
      }
      return { status: 200, body: INDIVIDUAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));

    expect(await screen.findByTestId('crm-archive-error')).toHaveTextContent(
      'Доступ к разделу «CRM» отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-archive-modal')).toBeInTheDocument();
    expect(screen.getByTestId('crm-edit')).toBeInTheDocument();
  });

  it('восстанавливает карточку без подтверждения', async () => {
    const requests: unknown[] = [];
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/3') && init?.method === 'PATCH') {
        requests.push(JSON.parse(String(init.body)));
        return { status: 200, body: { ...ARCHIVED_INDIVIDUAL, is_archived: false } };
      }
      return { status: 200, body: ARCHIVED_INDIVIDUAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/3');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-restore'));

    await waitFor(() => expect(screen.getByTestId('crm-edit')).toBeInTheDocument());
    expect(requests).toEqual([{ is_archived: false }]);
    expect(screen.queryByTestId('crm-card-archive-badge')).not.toBeInTheDocument();
    expect(screen.queryByTestId('crm-restore')).not.toBeInTheDocument();
    expect(screen.getByTestId('crm-archive')).toBeInTheDocument();
  });

  it('показывает ошибку восстановления в crm-action-error', async () => {
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/3') && init?.method === 'PATCH') {
        return {
          status: 403,
          body: { detail: 'Доступ к разделу «CRM» отключён для вашей должности' },
        };
      }
      return { status: 200, body: ARCHIVED_INDIVIDUAL };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/3');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-restore'));

    expect(await screen.findByTestId('crm-action-error')).toHaveTextContent(
      'Доступ к разделу «CRM» отключён для вашей должности',
    );
    expect(screen.getByTestId('crm-card-archive-badge')).toBeInTheDocument();
    expect(screen.getByTestId('crm-restore')).toBeEnabled();
  });

  it('пересчитывает счётчики списка после архивации и восстановления', async () => {
    let cards = [INDIVIDUAL, ARCHIVED_INDIVIDUAL];
    mockFetch((url, init) => {
      if (url.endsWith('/api/crm/cards/1') && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body));
        const current = cards.find((card) => card.id === 1);
        const changed = { ...current!, is_archived: Boolean(body.is_archived) };
        cards = cards.map((card) => (card.id === 1 ? changed : card));
        return { status: 200, body: changed };
      }
      if (url.endsWith('/api/crm/cards/1')) {
        return { status: 200, body: cards.find((card) => card.id === 1)! };
      }
      if (url.endsWith('/api/crm/cards')) {
        return { status: 200, body: cards };
      }
      return { status: 200, body: [] };
    });
    const user = userEvent.setup();

    renderCrm('/cabinet/crm/1');
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-archive'));
    await user.click(screen.getByTestId('crm-archive-confirm'));
    await waitFor(() => expect(screen.queryByTestId('crm-archive-modal')).not.toBeInTheDocument());
    await user.click(screen.getByTestId('crm-back'));

    expect(await screen.findByTestId('crm-empty-active')).toHaveTextContent(
      'Активных контактов нет',
    );
    expect(screen.getByText('0 контактов')).toBeInTheDocument();
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (2)');
    expect(screen.getByTestId('crm-archive-section')).toHaveAttribute('open');

    await user.click(screen.getByTestId('crm-card-1'));
    await screen.findByTestId('crm-card');
    await user.click(screen.getByTestId('crm-restore'));
    await waitFor(() => expect(screen.getByTestId('crm-edit')).toBeInTheDocument());
    await user.click(screen.getByTestId('crm-back'));

    expect(await screen.findByTestId('crm-list')).toBeInTheDocument();
    expect(screen.getByText('1 контакт')).toBeInTheDocument();
    expect(screen.getByTestId('crm-archive-summary')).toHaveTextContent('Архивные контакты (1)');
  });
});
