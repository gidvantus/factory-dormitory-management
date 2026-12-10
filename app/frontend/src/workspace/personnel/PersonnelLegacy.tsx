/** Legacy-строки без карточки: отчёт и привязка по однозначному номеру (#348). */

import { useCallback, useEffect, useState } from 'react';

import { ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type { LegacyBackfillResult, LegacyReport, LegacyStatus } from '../../api/personnel';
import s from './Personnel.module.css';

const STATUS_LABELS: Record<LegacyStatus, string> = {
  ready: 'Можно связать',
  missing_number: 'Нет номера',
  unknown_number: 'Номер не найден',
  ambiguous_number: 'Номер неоднозначен',
};

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Не удалось загрузить старые строки';
}

export function PersonnelLegacy(): JSX.Element {
  const [report, setReport] = useState<LegacyReport | null>(null);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<LegacyBackfillResult | null>(null);
  const [attempt, setAttempt] = useState(0);

  const load = useCallback((nextPage: number) => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    personnelApi
      .legacy(nextPage, 100, controller.signal)
      .then((data) => {
        setReport(data);
        setPage(data.page);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(errorText(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, []);

  useEffect(() => load(page), [attempt, load, page]);

  const run = (dryRun: boolean): void => {
    setBusy(true);
    setError('');
    personnelApi
      .backfillLegacy(dryRun)
      .then((data) => {
        setResult(data);
        if (!dryRun) {
          // После привязки строк на странице может не остаться: начинаем с первой.
          if (page === 1) setAttempt((value) => value + 1);
          else setPage(1);
        }
      })
      .catch((failure: unknown) => setError(errorText(failure)))
      .finally(() => setBusy(false));
  };

  const summary = report?.summary;
  return (
    <section className={s.board} data-testid="personnel-legacy">
      <div className={s.toolbar}>
        <div>
          <h2>Старые строки без карточки</h2>
          <p className={s.hint}>
            Таблицы, которые ещё не связаны с сотрудником. Привязка идёт по табельному номеру в
            пределах организации; строки без номера и с неоднозначным номером остаются для ручного
            разбора.
          </p>
        </div>
        <div className={s.actions}>
          <button
            type="button"
            className="btn btn--outline btn--compact"
            disabled={busy || !report}
            onClick={() => run(true)}
            data-testid="legacy-dry-run"
          >
            Проверить привязку
          </button>
          <button
            type="button"
            className="btn btn--primary btn--compact"
            disabled={busy}
            onClick={() => run(false)}
            data-testid="legacy-apply"
          >
            Связать строки
          </button>
        </div>
      </div>

      {summary && (
        <div className={s.chips} data-testid="legacy-summary">
          <span className={s.badge}>Всего: {summary.total}</span>
          <span className={s.badge}>С номером: {summary.with_number}</span>
          <span className={s.badge}>Без номера: {summary.without_number}</span>
          <span className={s.badge}>Готово к привязке: {summary.ready}</span>
          <span className={s.badge}>Неоднозначных: {summary.ambiguous_number}</span>
        </div>
      )}

      {error && (
        <p role="alert" className={s.error} data-testid="legacy-error">
          {error}{' '}
          <button type="button" onClick={() => setAttempt((value) => value + 1)}>
            Обновить
          </button>
        </p>
      )}

      {result && (
        <p className={s.notice} data-testid="legacy-result">
          {result.dry_run ? 'Проверка' : 'Привязка'}: связано {result.linked}. Без номера —{' '}
          {result.skipped_missing}, номер не найден — {result.skipped_unknown}, номер неоднозначен —{' '}
          {result.skipped_ambiguous}.
        </p>
      )}

      {loading && !report && <p className={s.hint}>Загрузка…</p>}

      {report && report.items.length === 0 && !loading && (
        <p className={s.empty} data-testid="legacy-empty">
          Старых строк без карточки нет.
        </p>
      )}

      {report && report.items.length > 0 && (
        <div className={s.tableScroll}>
          <table className={s.table} data-testid="legacy-table">
            <thead>
              <tr>
                <th>Общежитие</th>
                <th>Таблица</th>
                <th>ФИО</th>
                <th>Табельный номер</th>
                <th>Статус</th>
                <th>Карточка</th>
              </tr>
            </thead>
            <tbody>
              {report.items.map((item) => (
                <tr
                  key={`${item.table_key}:${item.row_id}`}
                  data-testid={`legacy-row-${item.table_key}-${item.row_id}`}
                >
                  <td>{item.dormitory_name}</td>
                  <td>{item.source_name}</td>
                  <td>{item.full_name || '—'}</td>
                  <td>{item.personnel_number || '—'}</td>
                  <td data-testid={`legacy-status-${item.table_key}-${item.row_id}`}>
                    {STATUS_LABELS[item.status]}
                  </td>
                  <td>
                    {item.candidates.length === 0
                      ? '—'
                      : item.candidates
                          .map((candidate) => candidate.full_name || candidate.id)
                          .join(', ')}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {report && report.pages > 1 && (
        <div className={s.pagination}>
          <button
            type="button"
            disabled={page <= 1 || loading}
            onClick={() => setPage((value) => Math.max(1, value - 1))}
            data-testid="legacy-prev"
          >
            Назад
          </button>
          <span>
            Страница {report.page} из {report.pages}
          </span>
          <button
            type="button"
            disabled={page >= report.pages || loading}
            onClick={() => setPage((value) => value + 1)}
            data-testid="legacy-next"
          >
            Вперёд
          </button>
        </div>
      )}
    </section>
  );
}
