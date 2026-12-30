import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { Dormitory } from '../../api/client';
import { mockTableFetch } from '../../test/tableColumns';
import { renderApp } from '../../test/renderApp';

afterEach(() => vi.unstubAllGlobals());

const initial: Dormitory = {
  id: 7,
  name: 'Северное',
  client_name: 'Клиент А',
  is_archived: false,
  created_at: '2026-10-01T09:00:00Z',
};

function setup(failFirst = false, otherDormitories: Dormitory[] = []) {
  let dormitory = { ...initial };
  let calls = 0;
  return mockTableFetch((url, init) => {
    if (url.endsWith('/api/me'))
      return {
        status: 200,
        body: { email: 'a@example.com', full_name: 'Пользователь', created_at: initial.created_at },
      };
    if (url.endsWith('/api/dormitories/7') && init?.method === 'PATCH') {
      calls += 1;
      if (failFirst && calls === 1)
        return { status: 503, body: { detail: 'Не удалось сохранить' } };
      dormitory = { ...dormitory, ...(JSON.parse(String(init.body)) as Partial<Dormitory>) };
      return { status: 200, body: dormitory };
    }
    if (url.endsWith('/api/dormitories'))
      return { status: 200, body: [dormitory, ...otherDormitories] };
    if (url.endsWith('/api/dormitories/7')) return { status: 200, body: dormitory };
    if (url.endsWith('/api/report-templates')) return { status: 200, body: [] };
    if (url.includes('/api/dormitories/7/report?')) return { status: 200, body: { rows: [] } };
    return { status: 404, body: {} };
  });
}

it('переименовывает карточку, переносит в архив после подтверждения и восстанавливает без потери перехода', async () => {
  const fetchMock = setup();
  const user = userEvent.setup();
  renderApp('/cabinet/dormitories');
  const card = await screen.findByTestId('dormitory-card-7');
  const item = screen.getByTestId('dormitory-item-7');
  expect(within(card).getByRole('button', { name: 'Редактировать' })).toBeInTheDocument();
  expect(within(card).getByRole('button', { name: 'В архив' })).toBeInTheDocument();
  await user.click(within(item).getByRole('button', { name: 'Редактировать' }));
  let dialog = screen.getByRole('dialog');
  expect(within(dialog).getByLabelText('Название общежития')).toHaveValue('Северное');
  await user.clear(within(dialog).getByLabelText('Название общежития'));
  await user.type(within(dialog).getByLabelText('Название общежития'), 'Новое');
  await user.clear(within(dialog).getByLabelText('Название клиента'));
  await user.type(within(dialog).getByLabelText('Название клиента'), 'Клиент Б');
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(card).toHaveTextContent('Клиент Б');
  expect(card).toHaveTextContent('Новое');
  await user.click(within(item).getByRole('button', { name: 'В архив' }));
  dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent('уйдёт из основного списка');
  expect(dialog).toHaveTextContent('продолжат учитываться на дашборде');
  await user.click(within(dialog).getByRole('button', { name: 'Отмена' }));
  expect(card).toHaveAttribute('data-archived', 'false');
  await user.click(within(item).getByRole('button', { name: 'В архив' }));
  await user.click(
    within(screen.getByRole('dialog')).getByRole('button', { name: 'Перенести в архив' }),
  );
  await waitFor(() =>
    expect(screen.getByTestId('dormitory-card-7')).toHaveAttribute('data-archived', 'true'),
  );
  const archivedCard = screen.getByTestId('dormitory-card-7');
  expect(within(archivedCard).getByText('Архив')).toBeInTheDocument();
  await user.click(within(archivedCard).getByRole('link'));
  const details = await screen.findByTestId('dormitory-details-page');
  expect(
    await within(details).findByRole('heading', { name: 'Общежитие «Новое»' }),
  ).toBeInTheDocument();
  expect(within(details).getByText('Архив', { selector: 'span' })).toBeInTheDocument();
  expect(
    within(details).queryByRole('button', { name: /^(Редактировать|В архив|Восстановить)$/ }),
  ).not.toBeInTheDocument();
  await user.click(screen.getByTestId('dormitory-back'));
  const returnedCard = await screen.findByTestId('dormitory-card-7');
  expect(returnedCard).toHaveAttribute('data-archived', 'true');
  await user.click(within(returnedCard).getByRole('button', { name: 'Восстановить' }));
  await waitFor(() =>
    expect(screen.getByTestId('dormitory-card-7')).toHaveAttribute('data-archived', 'false'),
  );
  const activeCard = screen.getByTestId('dormitory-card-7');
  expect(activeCard).toHaveTextContent('Клиент Б');
  await user.click(within(activeCard).getByRole('link'));
  const activeDetails = await screen.findByTestId('dormitory-details-page');
  await within(activeDetails).findByRole('heading', { name: 'Общежитие «Новое»' });
  expect(
    within(activeDetails).queryByRole('button', { name: /^(Редактировать|В архив|Восстановить)$/ }),
  ).not.toBeInTheDocument();
  const changes = fetchMock.mock.calls
    .filter(([, init]) => init?.method === 'PATCH')
    .map(([, init]) => JSON.parse(String(init!.body)));
  expect(changes).toEqual([
    { name: 'Новое', client_name: 'Клиент Б' },
    { is_archived: true },
    { is_archived: false },
  ]);
});

it('прячет архивные карточки в раскрываемый блок и пересчитывает счётчик при архивации и восстановлении', async () => {
  setup(false, [
    { ...initial, id: 8, name: 'Архивное', is_archived: true },
    { ...initial, id: 9, name: 'Активное' },
  ]);
  const user = userEvent.setup();
  renderApp('/cabinet/dormitories');
  await screen.findByTestId('dormitory-card-7');

  const mainIds = () =>
    within(screen.getByRole('list', { name: 'Список общежитий' }))
      .getAllByRole('listitem')
      .map((node) => node.getAttribute('data-testid'));
  expect(mainIds()).toEqual(['dormitory-item-7', 'dormitory-item-9']);
  expect(
    within(screen.getByRole('list', { name: 'Список общежитий' })).queryByTestId(
      'dormitory-item-8',
    ),
  ).not.toBeInTheDocument();

  const section = screen.getByTestId('dormitory-archive-section');
  expect(section).not.toHaveAttribute('open');
  expect(screen.getByTestId('dormitory-archive-summary')).toHaveTextContent(
    'Архивные общежития (1)',
  );
  expect(within(section).getByTestId('dormitory-item-8')).toBeInTheDocument();

  const activeCard = screen.getByTestId('dormitory-card-7');
  await user.click(within(activeCard).getByRole('button', { name: 'В архив' }));
  await user.click(
    within(screen.getByRole('dialog')).getByRole('button', { name: 'Перенести в архив' }),
  );
  await waitFor(() =>
    expect(screen.getByTestId('dormitory-archive-summary')).toHaveTextContent(
      'Архивные общежития (2)',
    ),
  );
  expect(mainIds()).toEqual(['dormitory-item-9']);
  expect(
    within(screen.getByTestId('dormitory-archive-section')).getByTestId('dormitory-item-7'),
  ).toBeInTheDocument();

  await user.click(screen.getByTestId('dormitory-archive-summary'));
  const archivedCard = within(screen.getByTestId('dormitory-archive-section')).getByTestId(
    'dormitory-card-7',
  );
  await user.click(within(archivedCard).getByRole('button', { name: 'Восстановить' }));
  await waitFor(() =>
    expect(screen.getByTestId('dormitory-archive-summary')).toHaveTextContent(
      'Архивные общежития (1)',
    ),
  );
  expect(mainIds()).toEqual(['dormitory-item-7', 'dormitory-item-9']);
});

it('показывает строку «все в архиве» и раскрывает архив, когда активных общежитий нет', async () => {
  mockTableFetch((url) => {
    if (url.endsWith('/api/me'))
      return {
        status: 200,
        body: { email: 'a@example.com', full_name: 'Пользователь', created_at: initial.created_at },
      };
    if (url.endsWith('/api/dormitories'))
      return {
        status: 200,
        body: [
          { ...initial, id: 8, name: 'Архивное', is_archived: true },
          { ...initial, id: 9, name: 'Тоже архивное', is_archived: true },
        ],
      };
    if (url.endsWith('/api/report-templates')) return { status: 200, body: [] };
    return { status: 404, body: {} };
  });
  renderApp('/cabinet/dormitories');
  await screen.findByTestId('dormitory-archive-section');
  expect(screen.getByText('Активных общежитий нет — все в архиве.')).toBeInTheDocument();
  expect(screen.queryByText('Здесь появятся общежития')).not.toBeInTheDocument();
  expect(screen.queryByRole('list', { name: 'Список общежитий' })).not.toBeInTheDocument();
  expect(screen.getByTestId('dormitory-archive-section')).toHaveAttribute('open');
  expect(screen.getByTestId('dormitory-archive-summary')).toHaveTextContent(
    'Архивные общежития (2)',
  );
});

it('не показывает блок архива и оставляет пустое состояние, когда общежитий нет совсем', async () => {
  mockTableFetch((url) => {
    if (url.endsWith('/api/me'))
      return {
        status: 200,
        body: { email: 'a@example.com', full_name: 'Пользователь', created_at: initial.created_at },
      };
    if (url.endsWith('/api/dormitories')) return { status: 200, body: [] };
    if (url.endsWith('/api/report-templates')) return { status: 200, body: [] };
    return { status: 404, body: {} };
  });
  renderApp('/cabinet/dormitories');
  expect(await screen.findByText('Здесь появятся общежития')).toBeInTheDocument();
  expect(screen.queryByTestId('dormitory-archive-section')).not.toBeInTheDocument();
});

it('для коменданта без назначения показывает пустое состояние про администратора', async () => {
  mockTableFetch((url) => {
    if (url.endsWith('/api/me'))
      return {
        status: 200,
        body: {
          email: 'com@example.com',
          full_name: 'Соколова Марина Александровна',
          created_at: initial.created_at,
          role: 'commandant',
          only_own_dormitories: true,
          permissions: {
            import: 'none',
            export: 'none',
            dormitories: 'view',
          },
        },
      };
    if (url.endsWith('/api/dormitories')) return { status: 200, body: [] };
    if (url.endsWith('/api/report-templates')) return { status: 200, body: [] };
    return { status: 404, body: {} };
  });
  renderApp('/cabinet/dormitories');
  const empty = await screen.findByTestId('dormitories-empty');
  expect(
    within(empty).getByRole('heading', { name: 'Общежития не назначены' }),
  ).toBeInTheDocument();
  expect(empty).toHaveTextContent(
    'Обратитесь к администратору организации — он назначит вас комендантом общежития.',
  );
  expect(screen.queryByText('Здесь появятся общежития')).not.toBeInTheDocument();
  expect(screen.queryByTestId('create-dormitory-button')).not.toBeInTheDocument();
});

it('не сохраняет пустое название и сохраняет введённый текст при ошибке для повторной попытки', async () => {
  const fetchMock = setup(true);
  const user = userEvent.setup();
  renderApp('/cabinet/dormitories');
  const card = await screen.findByTestId('dormitory-card-7');
  await user.click(within(card).getByRole('button', { name: 'Редактировать' }));
  const dialog = screen.getByRole('dialog');
  const name = within(dialog).getByLabelText('Название общежития');
  await user.clear(name);
  await user.type(name, '   ');
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }));
  expect(within(dialog).getByRole('alert')).toHaveTextContent('Заполните');
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false);
  await user.clear(name);
  await user.type(name, 'Изменённое');
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Не удалось сохранить');
  expect(name).toHaveValue('Изменённое');
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(card).toHaveTextContent('Изменённое');
});

const COMMANDANT = {
  id: 42,
  full_name: 'Соколова Марина Александровна',
  email: 'com@example.com',
  is_active: true,
};

type CuratorSetup = {
  role?: string;
  candidates?: Array<typeof COMMANDANT>;
  putStatus?: number;
  putDetail?: string;
};

function curatorSetup(options: CuratorSetup = {}) {
  let dormitory: Dormitory = { ...initial };
  return mockTableFetch((url, init) => {
    if (url.endsWith('/api/me'))
      return {
        status: 200,
        body: {
          email: 'a@example.com',
          full_name: 'Пользователь',
          created_at: initial.created_at,
          role: options.role ?? 'owner',
          permissions: {
            overview: 'edit',
            dormitories: options.role === 'commandant' ? 'view' : 'edit',
            profile: 'edit',
          },
        },
      };
    if (url.endsWith('/api/dormitories/7/curator-candidates'))
      return { status: 200, body: options.candidates ?? [COMMANDANT] };
    if (url.endsWith('/api/dormitories/7/curator') && init?.method === 'PUT') {
      if (options.putStatus)
        return { status: options.putStatus, body: { detail: options.putDetail ?? '' } };
      const input = JSON.parse(String(init.body)) as { curator_id: number | null };
      dormitory = { ...dormitory, curator: input.curator_id === null ? null : COMMANDANT };
      return { status: 200, body: dormitory };
    }
    if (url.endsWith('/api/dormitories/7') && init?.method === 'PATCH') {
      dormitory = { ...dormitory, ...(JSON.parse(String(init.body)) as Partial<Dormitory>) };
      return { status: 200, body: dormitory };
    }
    if (url.endsWith('/api/dormitories')) return { status: 200, body: [dormitory] };
    if (url.endsWith('/api/dormitories/7')) return { status: 200, body: dormitory };
    if (url.endsWith('/api/report-templates')) return { status: 200, body: [] };
    return { status: 404, body: {} };
  });
}

it('показывает коменданта в карточке и «не назначен» без него', async () => {
  mockTableFetch((url) => {
    if (url.endsWith('/api/me'))
      return {
        status: 200,
        body: { email: 'a@example.com', full_name: 'Пользователь', created_at: initial.created_at },
      };
    if (url.endsWith('/api/dormitories'))
      return {
        status: 200,
        body: [
          { ...initial, id: 7, curator: COMMANDANT },
          { ...initial, id: 8, name: 'Южное', curator: null },
        ],
      };
    if (url.endsWith('/api/report-templates')) return { status: 200, body: [] };
    return { status: 404, body: {} };
  });
  renderApp('/cabinet/dormitories');
  expect(await screen.findByTestId('dormitory-curator-7')).toHaveTextContent(
    'Комендант: Соколова Марина Александровна',
  );
  expect(screen.getByTestId('dormitory-curator-8')).toHaveTextContent('Комендант не назначен');
});

it('грузит кандидатов, сохраняет коменданта и обновляет карточку', async () => {
  const fetchMock = curatorSetup();
  const user = userEvent.setup();
  renderApp('/cabinet/dormitories');
  const card = await screen.findByTestId('dormitory-card-7');
  expect(within(card).getByTestId('dormitory-curator-7')).toHaveTextContent(
    'Комендант не назначен',
  );

  await user.click(within(card).getByRole('button', { name: 'Редактировать' }));
  const dialog = screen.getByRole('dialog');
  await within(dialog).findByRole('option', { name: 'Соколова Марина Александровна' });
  await user.selectOptions(within(dialog).getByTestId('curator-select'), '42');
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }));

  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByTestId('dormitory-curator-7')).toHaveTextContent(
    'Комендант: Соколова Марина Александровна',
  );
  const puts = fetchMock.mock.calls.filter(([, init]) => init?.method === 'PUT');
  expect(puts).toHaveLength(1);
  expect(JSON.parse(String(puts[0][1]!.body))).toEqual({ curator_id: 42 });
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false);
});

it('показывает подсказку при пустом списке кандидатов', async () => {
  curatorSetup({ candidates: [] });
  const user = userEvent.setup();
  renderApp('/cabinet/dormitories');
  const card = await screen.findByTestId('dormitory-card-7');
  await user.click(within(card).getByRole('button', { name: 'Редактировать' }));
  expect(
    await screen.findByText('Активных сотрудников с ролью «Комендант» пока нет.'),
  ).toBeInTheDocument();
  const select = screen.getByTestId('curator-select');
  expect(within(select).getAllByRole('option')).toHaveLength(1);
  expect(within(select).getByRole('option', { name: 'Не назначен' })).toBeInTheDocument();
});

it('не показывает редактирование и селект роли без права dormitories edit', async () => {
  const fetchMock = curatorSetup({ role: 'commandant' });
  renderApp('/cabinet/dormitories');
  const card = await screen.findByTestId('dormitory-card-7');
  expect(within(card).queryByRole('button', { name: 'Редактировать' })).not.toBeInTheDocument();
  expect(within(card).getByTestId('dormitory-curator-7')).toHaveTextContent(
    'Комендант не назначен',
  );
  expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/curator-candidates'))).toBe(
    false,
  );
});

it.each([
  { status: 422, text: 'Выберите коменданта этой организации' },
  { status: 403, text: 'Недостаточно прав' },
])('показывает текст отказа сервера ($status)', async ({ status, text }) => {
  curatorSetup({ putStatus: status, putDetail: text });
  const user = userEvent.setup();
  renderApp('/cabinet/dormitories');
  const card = await screen.findByTestId('dormitory-card-7');
  await user.click(within(card).getByRole('button', { name: 'Редактировать' }));
  const dialog = screen.getByRole('dialog');
  await within(dialog).findByRole('option', { name: 'Соколова Марина Александровна' });
  await user.selectOptions(within(dialog).getByTestId('curator-select'), '42');
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }));
  expect(await screen.findByTestId('curator-error')).toHaveTextContent(text);
  expect(screen.getByRole('dialog')).toBeInTheDocument();
});

it('применяет сохранённое название, даже когда PUT коменданта отвечает ошибкой', async () => {
  const fetchMock = curatorSetup({
    putStatus: 422,
    putDetail: 'Выберите коменданта этой организации',
  });
  const user = userEvent.setup();
  renderApp('/cabinet/dormitories');
  const card = await screen.findByTestId('dormitory-card-7');
  await user.click(within(card).getByRole('button', { name: 'Редактировать' }));
  const dialog = screen.getByRole('dialog');
  await within(dialog).findByRole('option', { name: 'Соколова Марина Александровна' });
  await user.clear(within(dialog).getByLabelText('Название общежития'));
  await user.type(within(dialog).getByLabelText('Название общежития'), 'Новое');
  await user.selectOptions(within(dialog).getByTestId('curator-select'), '42');
  await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }));

  expect(await screen.findByTestId('curator-error')).toHaveTextContent(
    'Выберите коменданта этой организации',
  );
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  expect(card).toHaveTextContent('Новое');
  const patches = fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH');
  expect(patches).toHaveLength(1);
  expect(JSON.parse(String(patches[0][1]!.body))).toEqual({ name: 'Новое' });
  const puts = fetchMock.mock.calls.filter(([, init]) => init?.method === 'PUT');
  expect(puts).toHaveLength(1);
  expect(JSON.parse(String(puts[0][1]!.body))).toEqual({ curator_id: 42 });
});

it('гасит «Сохранить», пока нет изменений, и учитывает нормализацию названий', async () => {
  curatorSetup();
  const user = userEvent.setup();
  renderApp('/cabinet/dormitories');
  const card = await screen.findByTestId('dormitory-card-7');
  await user.click(within(card).getByRole('button', { name: 'Редактировать' }));
  const dialog = screen.getByRole('dialog');
  await within(dialog).findByRole('option', { name: 'Соколова Марина Александровна' });
  const save = within(dialog).getByRole('button', { name: 'Сохранить' });
  const name = within(dialog).getByLabelText('Название общежития');

  expect(save).toBeDisabled();

  await user.clear(name);
  await user.type(name, 'Новое');
  expect(save).toBeEnabled();

  await user.clear(name);
  await user.type(name, 'Северное');
  expect(save).toBeDisabled();

  await user.type(name, '   ');
  expect(save).toBeDisabled();

  await user.selectOptions(within(dialog).getByTestId('curator-select'), '42');
  expect(save).toBeEnabled();

  await user.selectOptions(within(dialog).getByTestId('curator-select'), '');
  expect(save).toBeDisabled();
});
