import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ComponentProps } from 'react';
import { MemoryRouter } from 'react-router-dom';
import * as session from '../../auth/SessionProvider';
import { personnelApi } from '../../api/personnel';
import type { Employee, PersonnelData, PersonnelImportJob } from '../../api/personnel';
import { PersonnelImportDialog } from './PersonnelImportDialog';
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

    const chip = await screen.findByRole('button', { name: 'Все сотрудники' });
    await waitFor(() => expect(chip).toHaveTextContent('Все сотрудники · 2'));
    await user.click(chip);
    expect(await screen.findByRole('button', { name: /^Кузнецов Алексей/ })).toBeInTheDocument();
    expect(screen.getAllByTestId('personnel-missing-number').length).toBeGreaterThan(0);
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

  it('не даёт редактировать табельный номер в обычной форме карточки', () => {
    render(
      <EmployeeEditForm employee={sourceEmployee('current')} mutate={vi.fn()} onDone={vi.fn()} />,
    );
    expect(screen.getByRole('textbox', { name: /Табельный номер/ })).toHaveAttribute('readonly');
  });
});
