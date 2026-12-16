import { useRef } from 'react';
import type { ChangeEvent } from 'react';
import type { PersonnelImportJob } from '../../api/personnel';
import { Modal, ModalCancelButton } from '../../components/Modal';
import s from './Personnel.module.css';
import styles from './PersonnelExchange.module.css';

/** Лимит сжатого файла — тот же, что у импорта таблиц общежитий. */
export const IMPORT_MAX_BYTES = 20 * 1024 * 1024;
const MAX_MB = Math.round(IMPORT_MAX_BYTES / (1024 * 1024));
/** Сколько пропущенных строк рисуем в окне: полный отчёт сервера — до 10 000 строк. */
export const REPORT_PREVIEW_LIMIT = 200;

function percent(job: PersonnelImportJob): number {
  const total = job.progress?.rows_total ?? 0;
  if (!total) return 0;
  return Math.min(100, Math.round(((job.progress?.rows_processed ?? 0) / total) * 100));
}

function counters(job: PersonnelImportJob): [string, number][] {
  return [
    ['Всего строк', job.total_rows],
    ['Создано', job.created],
    ['Дубль в базе', job.skipped_existing],
    ['Дубль в файле', job.skipped_duplicate],
    ['Ошибки', job.errors],
    ['Конфликты', job.conflicts],
  ];
}

const STATUS_TEXT: Record<PersonnelImportJob['status'], string> = {
  pending: 'Проверяем файл…',
  completed: 'Импорт завершён',
  failed: 'Импорт не выполнен',
  cancelled: 'Импорт отменён',
};

/**
 * Окно импорта персонала (#339): шаблон, файл, прогресс, отчёт.
 *
 * Задание живёт на сервере, поэтому «Свернуть» только прячет окно: полоса
 * прогресса под вкладками возвращает в него, не заставляя загружать файл заново.
 */
export function PersonnelImportDialog({
  job,
  busy,
  error,
  onUpload,
  onCancel,
  onClose,
  onDownloadTemplate,
  onDownloadSkipped,
  onOpenCard,
}: {
  job: PersonnelImportJob | null;
  busy: boolean;
  error: string;
  onUpload: (file: File) => void;
  onCancel: () => void;
  onClose: () => void;
  onDownloadTemplate: () => void;
  onDownloadSkipped: () => void;
  onOpenCard: (id: string) => void;
}): JSX.Element {
  const fileInput = useRef<HTMLInputElement>(null);
  const running = job?.status === 'pending';
  const finished = job !== null && !running;

  function choose(event: ChangeEvent<HTMLInputElement>): void {
    const file = event.target.files?.[0];
    if (!file) return;
    onUpload(file);
    if (fileInput.current) fileInput.current.value = '';
  }

  return (
    <Modal
      title="Импорт сотрудников"
      testId="personnel-import-modal"
      panelClassName={s.modal}
      onClose={onClose}
      closeDisabled={busy}
    >
      <p className={styles.hint}>
        Скачайте шаблон, заполните ФИО, табельный номер и телефон. Импорт частичный: строки с новыми
        номерами создаются, проблемные попадают в отчёт и не мешают остальным.
      </p>
      <div className={styles.templateRow}>
        <button
          type="button"
          className="btn btn--ghost btn--compact"
          data-testid="personnel-import-download-template"
          onClick={onDownloadTemplate}
        >
          Скачать шаблон
        </button>
        <span className={styles.hint}>Лимиты: {MAX_MB} МБ, 10 000 строк.</span>
      </div>

      {running && job && (
        <section className={styles.progressBlock} aria-live="polite">
          <p role="status" data-testid="personnel-import-progress">
            {job.progress?.rows_total
              ? `${job.progress.rows_processed} из ${job.progress.rows_total} · ${percent(job)}%`
              : 'Проверяем файл…'}
          </p>
          <progress
            className={styles.progressBar}
            aria-label="Прогресс импорта"
            value={percent(job)}
            max={100}
          />
          <p className={styles.hint}>
            Закрытие окна импорт не останавливает: полоса под вкладками вернёт вас сюда.
          </p>
          <div className="dialog-actions">
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              data-testid="personnel-import-collapse"
              onClick={onClose}
            >
              Свернуть
            </button>
            <button
              type="button"
              className="btn btn--outline btn--compact"
              data-testid="personnel-import-cancel"
              onClick={onCancel}
              disabled={busy}
            >
              Отменить импорт
            </button>
          </div>
        </section>
      )}

      {finished && job && (
        <section className={styles.lastImport} data-testid="personnel-import-last">
          <strong>{STATUS_TEXT[job.status]}</strong>
          <p className={styles.hint}>
            {job.filename || 'Файл'} {job.detail ? `· ${job.detail}` : ''}
          </p>
          <ul className={styles.counters} data-testid="personnel-import-counters">
            {counters(job).map(([label, value]) => (
              <li key={label}>
                <b>{value}</b> {label}
              </li>
            ))}
          </ul>
          {job.status === 'completed' && (
            <div className={styles.report} data-testid="personnel-import-report">
              {job.report.length > 0 ? (
                <div className={styles.tableScroll}>
                  <table
                    aria-label="Пропущенные строки импорта"
                    data-testid="personnel-import-skipped"
                  >
                    <thead>
                      <tr>
                        <th>Строка</th>
                        <th>ФИО</th>
                        <th>Номер</th>
                        <th>Телефон</th>
                        <th>Причина</th>
                        <th>Карточка</th>
                      </tr>
                    </thead>
                    <tbody>
                      {job.report.slice(0, REPORT_PREVIEW_LIMIT).map((row) => (
                        <tr key={row.row}>
                          <td>{row.row}</td>
                          <td>{row.full_name || '—'}</td>
                          <td>{row.personnel_number || '—'}</td>
                          <td>{row.phone || '—'}</td>
                          <td>{row.reason}</td>
                          <td>
                            {row.employee_id ? (
                              <button
                                type="button"
                                className={styles.linkButton}
                                onClick={() => onOpenCard(row.employee_id!)}
                              >
                                Открыть карточку
                              </button>
                            ) : (
                              '—'
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className={styles.hint}>Пропущенных строк нет — все строки файла созданы.</p>
              )}
              {job.report.length > REPORT_PREVIEW_LIMIT && (
                <p className={styles.hint} data-testid="personnel-import-report-limit">
                  Показаны первые {REPORT_PREVIEW_LIMIT} из {job.report.length}. Полный список
                  пропущенных строк — в файле XLSX.
                </p>
              )}
              <button
                type="button"
                className="btn btn--ghost btn--compact"
                data-testid="personnel-import-download-skipped"
                onClick={onDownloadSkipped}
                disabled={job.report.length === 0}
              >
                Скачать пропущенные (XLSX)
              </button>
            </div>
          )}
          <div className="dialog-actions">
            <button
              type="button"
              className="btn btn--primary btn--compact"
              data-testid="personnel-import-done"
              onClick={onClose}
            >
              Готово
            </button>
          </div>
        </section>
      )}

      {!running && (
        <label className={styles.fileField}>
          Файл шаблона (.xlsx), не больше {MAX_MB} МБ
          <input
            ref={fileInput}
            type="file"
            className="file-input"
            accept=".xlsx"
            data-testid="personnel-import-file"
            onChange={choose}
            disabled={busy}
          />
        </label>
      )}

      {error && (
        <p className={styles.error} role="alert" data-testid="personnel-import-error">
          {error}
        </p>
      )}

      {!running && (
        <div className="dialog-actions">
          <ModalCancelButton className="btn btn--ghost btn--compact">Закрыть</ModalCancelButton>
        </div>
      )}
    </Modal>
  );
}
