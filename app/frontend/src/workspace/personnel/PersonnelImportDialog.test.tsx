import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ComponentProps } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { ApiError } from '../../api/client';
import * as session from '../../auth/SessionProvider';
import { personnelApi } from '../../api/personnel';
import type {
  Employee,
  EmployeeProfileData,
  PersonnelData,
  PersonnelImportJob,
} from '../../api/personnel';
import {
  IMPORT_MAX_BYTES,
  PersonnelImportDialog,
  REPORT_PREVIEW_LIMIT,
} from './PersonnelImportDialog';
import { EmployeeEditForm } from './Forms';
import { Personnel } from '../Personnel';
import { renderWithExchangePermissions as render } from '../../test/renderWithExchangePermissions';
import { mockPersonnelServer } from '../../test/personnelServer';

const job = (overrides: Partial<PersonnelImportJob> = {}): PersonnelImportJob => ({
  id: 'job-1',
  status: 'pending',
  detail: null,
  filename: 'Сотрудники.xlsx',
  total_rows: 3,
  created: 0,
  skipped_existing: 0,
  skipped_duplicate: 0,
  errors: 0,
  conflicts: 0,
  report: [],
  progress: { rows_processed: 0, rows_total: 3 },
  cancel_requested: false,
  ...overrides,
});

const empty = (): PersonnelImportDialogProps => ({
  job: null,
  busy: false,
  error: '',
  onUpload: vi.fn(),
  onCancel: vi.fn(),
  onClose: vi.fn(),
  onDownloadTemplate: vi.fn(),
  onDownloadSkipped: vi.fn(),
  onOpenCard: vi.fn(),
});

type PersonnelImportDialogProps = ComponentProps<typeof PersonnelImportDialog>;

afterEach(() => vi.restoreAllMocks());

describe('PersonnelImportDialog', () => {
  it('скачивает шаблон и передаёт выбранный файл на загрузку', async () => {
    const user = userEvent.setup();
    const props = empty();
    render(<PersonnelImportDialog {...props} />);

    await user.click(screen.getByTestId('personnel-import-download-template'));
    expect(props.onDownloadTemplate).toHaveBeenCalledTimes(1);

    const file = new File(['xlsx'], 'Сотрудники.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    });
    await user.upload(screen.getByTestId('personnel-import-file'), file);
    expect(props.onUpload).toHaveBeenCalledWith(file);
  });

  it('показывает прогресс, отмену и «свернуть» во время выполнения', async () => {
    const user = userEvent.setup();
    const props = empty();
    RenderImport(props, job({ progress: { rows_processed: 1, rows_total: 3 } }));

    expect(screen.getByTestId('personnel-import-progress')).toHaveTextContent('1 из 3 · 33%');
    await user.click(screen.getByTestId('personnel-import-cancel'));
    expect(props.onCancel).toHaveBeenCalledTimes(1);
    await user.click(screen.getByTestId('personnel-import-collapse'));
    expect(props.onClose).toHaveBeenCalledTimes(1);
  });

  it('показывает отчёт завершённого импорта и скачивает пропущенные', async () => {
    const user = userEvent.setup();
    const props = empty();
    RenderImport(
      props,
      job({
        status: 'completed',
        total_rows: 3,
        created: 1,
        errors: 1,
        skipped_existing: 1,
        report: [
          {
            row: 4,
            full_name: 'Петров Пётр',
            personnel_number: '00417',
            phone: '+7 900',
            kind: 'existing',
            reason: 'Номер уже есть в базе',
            employee_id: 'existing',
          },
        ],
      }),
    );

    expect(screen.getByTestId('personnel-import-last')).toBeInTheDocument();
    const counters = screen.getByTestId('personnel-import-counters');
    expect(counters).toHaveTextContent('Всего строк');
    expect(counters).toHaveTextContent('3');
    expect(counters).toHaveTextContent('Создано');
    expect(counters).toHaveTextContent('1');
    const skipped = within(screen.getByTestId('personnel-import-skipped'));
    expect(skipped.getByText('Номер уже есть в базе')).toBeInTheDocument();
    await user.click(skipped.getByRole('button', { name: 'Открыть карточку' }));
    expect(props.onOpenCard).toHaveBeenCalledWith('existing');
    await user.click(screen.getByTestId('personnel-import-download-skipped'));
    expect(props.onDownloadSkipped).toHaveBeenCalledTimes(1);
    // Повторное открытие окна показывает тот же «последний импорт».
    expect(screen.getByTestId('personnel-import-last')).toHaveTextContent('Импорт завершён');
  });

  it('рисует первые 200 пропущенных строк и говорит, где остальные', () => {
    const report = Array.from({ length: REPORT_PREVIEW_LIMIT + 50 }, (_, index) => ({
      row: index + 2,
      full_name: `Строка ${index + 2}`,
      personnel_number: '',
      phone: '',
      kind: 'error' as const,
      reason: 'Не заполнен табельный номер',
      employee_id: null,
    }));
    RenderImport(
      empty(),
      job({ status: 'completed', total_rows: report.length, errors: report.length, report }),
    );

    const table = screen.getByTestId('personnel-import-skipped');
    // Строки таблицы плюс шапка.
    expect(within(table).getAllByRole('row')).toHaveLength(REPORT_PREVIEW_LIMIT + 1);
    const limit = screen.getByTestId('personnel-import-report-limit');
    expect(limit).toHaveTextContent(`Показаны первые ${REPORT_PREVIEW_LIMIT} из 250`);
    expect(limit).toHaveTextContent('в файле XLSX');
  });
});

function RenderImport(props: PersonnelImportDialogProps, state: PersonnelImportJob | null): void {
  render(<PersonnelImportDialog {...props} job={state} />);
}

const sourceEmployee = (id: string, away = false): Employee => ({
  id,
  member_ids: [id],
  full_name: id === 'away' ? 'Кузнецов Алексей' : 'Иванов Иван',
  personnel_number: away ? null : '007',
  phone: null,
  identity_status: 'confirmed',
  current: away
    ? []
    : [
        {
          table_key: 'residents',
          row_id: 1,
          dormitory_id: 1,
          source_name: 'Проживающие',
          values: { shift_start: '2026-10-01', shift_end: '2026-10-20' },
        },
      ],
  sources: [],
  history_dormitory_ids: away ? [] : [1],
  variants: {},
});

const pageData = (): PersonnelData => ({
  today: '2026-10-10',
  dormitories: [{ id: 1, name: 'Северное', client_name: 'Клиент', is_archived: false }],
  employees: [sourceEmployee('current'), sourceEmployee('away', true)],
  plans: [],
  arrival_plans: [],
  preferences: { revision: 0, blocks: null, lists: [] },
});

describe('страница персонала: импорт и реестр', () => {
  it('показывает чип «Все сотрудники» со счётчиком и карточку вне общежитий', async () => {
    const user = userEvent.setup();
    vi.spyOn(session, 'useSession').mockReturnValue({
      status: 'authenticated',
      user: null,
      setUser: vi.fn(),
      refresh: vi.fn(),
      logout: vi.fn(),
    });
    mockPersonnelServer(pageData());
    render(
      <MemoryRouter initialEntries={['/cabinet/personnel?view=list']}>
        <Personnel />
      </MemoryRouter>,
    );

    const chip = await screen.findByRole('button', { name: /^Все сотрудники/ });
    await waitFor(() => expect(chip).toHaveTextContent('Все сотрудники · 2'));
    await user.click(chip);
    expect(await screen.findByRole('button', { name: /^Кузнецов Алексей/ })).toBeInTheDocument();
    expect(screen.getAllByText('номер не указан').length).toBeGreaterThan(0);
  });

  it('проводит импорт файлом: прогресс, опрос статуса и отчёт', async () => {
    const user = userEvent.setup();
    vi.spyOn(session, 'useSession').mockReturnValue({
      status: 'authenticated',
      user: null,
      setUser: vi.fn(),
      refresh: vi.fn(),
      logout: vi.fn(),
    });
    mockPersonnelServer(pageData());
    vi.spyOn(personnelApi, 'startImport').mockResolvedValue(
      job({ progress: { rows_processed: 0, rows_total: 2 } }),
    );
    const status = vi
      .spyOn(personnelApi, 'importJob')
      .mockResolvedValueOnce(job({ progress: { rows_processed: 1, rows_total: 2 } }))
      .mockResolvedValueOnce(
        job({
          status: 'completed',
          total_rows: 2,
          created: 1,
          errors: 1,
          progress: { rows_processed: 2, rows_total: 2 },
          report: [
            {
              row: 3,
              full_name: '',
              personnel_number: '',
              phone: '',
              kind: 'error',
              reason: 'Не заполнен табельный номер',
              employee_id: null,
            },
          ],
        }),
      );
    render(
      <MemoryRouter initialEntries={['/cabinet/personnel?view=list']}>
        <Personnel />
      </MemoryRouter>,
    );

    await user.click(await screen.findByTestId('personnel-import-open'));
    const file = new File(['xlsx'], 'Сотрудники.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    });
    await user.upload(screen.getByTestId('personnel-import-file'), file);

    expect(await screen.findByTestId('personnel-import-progress')).toHaveTextContent('0 из 2');
    await waitFor(() => expect(status).toHaveBeenCalledTimes(1), { timeout: 3000 });
    await waitFor(
      () => expect(screen.getByTestId('personnel-import-progress')).toHaveTextContent('1 из 2'),
      {
        timeout: 3000,
      },
    );
    const report = await screen.findByTestId('personnel-import-report', {}, { timeout: 4000 });
    expect(within(report).getByText('Не заполнен табельный номер')).toBeInTheDocument();
    expect(screen.getByTestId('personnel-import-counters')).toHaveTextContent('Создано');
    expect(status).toHaveBeenCalledTimes(2);
  });

  it('разрешает менять табельный номер в обычной форме карточки', async () => {
    const user = userEvent.setup();
    const update = vi.spyOn(personnelApi, 'updateEmployee').mockResolvedValue({ ok: true });
    const mutate = vi.fn(async (action: () => Promise<unknown>) => {
      await action();
    });
    render(
      <EmployeeEditForm employee={sourceEmployee('current')} mutate={mutate} onDone={vi.fn()} />,
    );
    const number = screen.getByRole('textbox', { name: /Табельный номер/ });
    expect(number).not.toHaveAttribute('readonly');
    await user.clear(number);
    await user.type(number, 'T-42');
    await user.click(screen.getByRole('button', { name: 'Сохранить данные карточки' }));
    await waitFor(() =>
      expect(update).toHaveBeenCalledWith(
        'current',
        expect.objectContaining({ personnel_number: 'T-42' }),
      ),
    );
  });

  it('отменяет идущий импорт и больше не опрашивает задание', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    vi.spyOn(personnelApi, 'startImport').mockResolvedValue(job());
    const poll = vi.spyOn(personnelApi, 'importJob').mockResolvedValue(job());
    const cancel = vi
      .spyOn(personnelApi, 'cancelImport')
      .mockResolvedValue(job({ status: 'cancelled', detail: 'Импорт отменён пользователем' }));

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), xlsxFile());
    expect(await screen.findByTestId('personnel-import-progress')).toBeInTheDocument();

    await user.click(screen.getByTestId('personnel-import-cancel'));

    expect(cancel).toHaveBeenCalledWith('job-1');
    const last = await screen.findByTestId('personnel-import-last');
    expect(last).toHaveTextContent('Импорт отменён');
    expect(last).toHaveTextContent('Импорт отменён пользователем');
    expect(screen.queryByTestId('personnel-import-progress')).not.toBeInTheDocument();
    // Отменённое задание опросом не возвращается и таймер не продолжает работу.
    const afterCancel = poll.mock.calls.length;
    await new Promise((resolve) => setTimeout(resolve, 700));
    expect(poll.mock.calls.length).toBe(afterCancel);
  });

  it('не возвращает отменённое задание в работу запоздавшим ответом опроса', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    vi.spyOn(personnelApi, 'startImport').mockResolvedValue(job());
    let answer: ((next: PersonnelImportJob) => void) | null = null;
    const poll = vi.spyOn(personnelApi, 'importJob').mockImplementation(
      () =>
        new Promise<PersonnelImportJob>((resolve) => {
          answer = resolve;
        }),
    );
    vi.spyOn(personnelApi, 'cancelImport').mockResolvedValue(
      job({ status: 'cancelled', detail: 'Импорт отменён пользователем' }),
    );

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), xlsxFile());
    await waitFor(() => expect(poll).toHaveBeenCalledTimes(1), { timeout: 3000 });

    await user.click(screen.getByTestId('personnel-import-cancel'));
    expect(await screen.findByTestId('personnel-import-last')).toHaveTextContent('Импорт отменён');

    // Ответ опроса на старый `pending` приходит уже после отмены.
    await act(async () => {
      answer?.(job({ progress: { rows_processed: 1, rows_total: 2 } }));
    });

    expect(screen.getByTestId('personnel-import-last')).toHaveTextContent('Импорт отменён');
    expect(screen.queryByTestId('personnel-import-progress')).not.toBeInTheDocument();
  });

  it('полоса под вкладками переживает сворачивание окна и тоже умеет отменять', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    vi.spyOn(personnelApi, 'startImport').mockResolvedValue(job());
    vi.spyOn(personnelApi, 'importJob').mockResolvedValue(job());
    vi.spyOn(personnelApi, 'cancelImport').mockResolvedValue(job({ status: 'cancelled' }));

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), xlsxFile());
    await user.click(await screen.findByTestId('personnel-import-collapse'));

    const bar = await screen.findByTestId('personnel-import-running');
    expect(bar).toHaveTextContent('Сотрудники.xlsx');
    expect(screen.queryByTestId('personnel-import-modal')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('personnel-import-running-cancel'));
    await waitFor(() => expect(screen.queryByTestId('personnel-import-running')).toBeNull());

    await user.click(screen.getByTestId('personnel-import-open'));
    expect(await screen.findByTestId('personnel-import-last')).toHaveTextContent('Импорт отменён');
  });

  it('не отправляет на сервер не-xlsx и файл больше 20 МБ', async () => {
    const user = userEvent.setup({ applyAccept: false });
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    const start = vi.spyOn(personnelApi, 'startImport');

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));

    await user.upload(
      screen.getByTestId('personnel-import-file'),
      new File(['rows'], 'Сотрудники.csv', { type: 'text/csv' }),
    );
    expect(await screen.findByTestId('personnel-import-error')).toHaveTextContent(
      'Выберите файл .xlsx',
    );

    await user.upload(
      screen.getByTestId('personnel-import-file'),
      new File([new Uint8Array(IMPORT_MAX_BYTES + 1)], 'Большой.xlsx'),
    );
    expect(await screen.findByTestId('personnel-import-error')).toHaveTextContent(
      'Файл больше 20 МБ',
    );
    expect(start).not.toHaveBeenCalled();
  });

  it('показывает текст серверного отказа 422 при загрузке файла', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    vi.spyOn(personnelApi, 'startImport').mockRejectedValue(
      new ApiError(422, 'Файл содержит 12000 строк — предел 10 000 строк.', false, {
        message: 'Файл содержит 12000 строк — предел 10 000 строк.',
      }),
    );

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), xlsxFile());

    expect(await screen.findByTestId('personnel-import-error')).toHaveTextContent(
      'Файл содержит 12000 строк — предел 10 000 строк.',
    );
  });

  it('объясняет обрыв сети при загрузке файла', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    vi.spyOn(personnelApi, 'startImport').mockRejectedValue(new TypeError('Failed to fetch'));

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), xlsxFile());

    expect(await screen.findByTestId('personnel-import-error')).toHaveTextContent(
      'Не удалось выполнить действие. Проверьте соединение и повторите попытку.',
    );
  });

  it('возобновляет опрос после сетевой ошибки и снимает её с экрана', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    vi.spyOn(personnelApi, 'startImport').mockResolvedValue(job());
    const poll = vi
      .spyOn(personnelApi, 'importJob')
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce(job({ progress: { rows_processed: 1, rows_total: 2 } }));

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), xlsxFile());

    expect(await screen.findByTestId('personnel-import-error')).toHaveTextContent(
      'Не удалось выполнить действие',
    );
    // Следующий тик приходит после паузы и обновляет прогресс.
    await waitFor(
      () => expect(screen.getByTestId('personnel-import-progress')).toHaveTextContent('1 из 2'),
      { timeout: 8000 },
    );
    expect(screen.queryByTestId('personnel-import-error')).not.toBeInTheDocument();
    expect(poll.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('повторяет загрузку того же файла с тем же Idempotency-Key', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    const start = vi
      .spyOn(personnelApi, 'startImport')
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce(job());
    const file = xlsxFile();

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), file);
    await screen.findByTestId('personnel-import-error');
    await user.upload(screen.getByTestId('personnel-import-file'), file);

    await waitFor(() => expect(start).toHaveBeenCalledTimes(2));
    expect(start.mock.calls[0][1]).toBe(start.mock.calls[1][1]);
  });

  it('после отмены повторный выбор того же файла получает новый Idempotency-Key', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    const start = vi
      .spyOn(personnelApi, 'startImport')
      .mockResolvedValueOnce(job())
      .mockResolvedValueOnce(job({ id: 'job-2' }));
    vi.spyOn(personnelApi, 'importJob').mockResolvedValue(job());
    vi.spyOn(personnelApi, 'cancelImport').mockResolvedValue(job({ status: 'cancelled' }));
    const file = xlsxFile();

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), file);
    await user.click(await screen.findByTestId('personnel-import-cancel'));
    await screen.findByTestId('personnel-import-last');

    await user.upload(screen.getByTestId('personnel-import-file'), file);

    await waitFor(() => expect(start).toHaveBeenCalledTimes(2));
    expect(start.mock.calls[0][1]).not.toBe(start.mock.calls[1][1]);
  });

  it('открывает карточку из отчёта импорта по id, а не ищет её в списке', async () => {
    const user = userEvent.setup();
    mockAuthenticatedSession();
    mockPersonnelServer(pageData());
    vi.spyOn(personnelApi, 'startImport').mockResolvedValue(
      job({
        status: 'completed',
        total_rows: 1,
        skipped_existing: 1,
        report: [
          {
            row: 2,
            full_name: 'Сидоров Сидор',
            personnel_number: '00999',
            phone: '',
            kind: 'existing',
            reason: 'Номер уже есть в базе',
            employee_id: 'off-page',
          },
        ],
      }),
    );
    const profile = vi
      .spyOn(personnelApi, 'profile')
      .mockResolvedValue(profileData('off-page', 'Сидоров Сидор', '00999'));

    renderPersonnelPage();
    await user.click(await screen.findByTestId('personnel-import-open'));
    await user.upload(screen.getByTestId('personnel-import-file'), xlsxFile());
    const report = await screen.findByTestId('personnel-import-skipped');
    await user.click(within(report).getByRole('button', { name: 'Открыть карточку' }));

    const card = within(await screen.findByTestId('personnel-profile'));
    expect(card.getByRole('heading', { name: 'Сидоров Сидор' })).toBeInTheDocument();
    expect(profile).toHaveBeenCalledWith({ employeeId: 'off-page' }, expect.anything());
  });
});

function profileData(id: string, name: string, number: string): EmployeeProfileData {
  return {
    employee: {
      ...sourceEmployee(id),
      full_name: name,
      personnel_number: number,
      current: [],
      history_dormitory_ids: [],
    },
    dormitories: [],
    detail: { employee_id: id, events: [], notes: [], merges: [] },
  };
}

function mockAuthenticatedSession(): void {
  vi.spyOn(session, 'useSession').mockReturnValue({
    status: 'authenticated',
    user: null,
    setUser: vi.fn(),
    refresh: vi.fn(),
    logout: vi.fn(),
  });
}

function xlsxFile(name = 'Сотрудники.xlsx'): File {
  return new File(['xlsx'], name, {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  });
}

function renderPersonnelPage(): void {
  render(
    <MemoryRouter initialEntries={['/cabinet/personnel?view=list']}>
      <Personnel />
    </MemoryRouter>,
  );
}
