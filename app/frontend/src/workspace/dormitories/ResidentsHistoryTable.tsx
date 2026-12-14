import { useEffect, useState } from 'react';
import { api, ApiError } from '../../api/client';
import type { ResidentHistoryPage } from '../../api/client';
import { ResizableTable } from '../../components/ResizableTable';
import { formatDate } from '../dashboard/dates';
import { DormitoryTableFrame } from './DormitoryTableFrame';
import { useDormitoryPages } from './useDormitoryPages';
import styles from './ResidentsTable.module.css';

export function ResidentsHistoryTable({
  dormitoryId,
  day,
}: {
  dormitoryId: string;
  day: string;
}): JSX.Element {
  const [data, setData] = useState<ResidentHistoryPage>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const retry = () => setAttempt((value) => value + 1);
  const pager = useDormitoryPages(dormitoryId, day, retry, setError);
  const { options, setInfo } = pager;

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    void api.residentsOnDay(dormitoryId, day, options, controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        setData(result);
        setInfo({ page: result.page, total: result.total });
        setLoading(false);
      },
      (caught: unknown) => {
        if (controller.signal.aborted) return;
        setError(
          caught instanceof ApiError ? caught.message : 'Не удалось загрузить состав на дату.',
        );
        setLoading(false);
      },
    );
    return () => controller.abort();
  }, [dormitoryId, day, options, attempt, setInfo]);

  return (
    <DormitoryTableFrame
      className={styles.page}
      heading={
        <div className={styles.heading}>
          <h2>Состав на {formatDate(day)}</h2>
          {data?.availability === 'available' && <p>{data.total} чел. · Только просмотр</p>}
        </div>
      }
      paging={data?.availability === 'available' && { pager, loading, label: 'Поиск проживающих' }}
    >
      {loading && <p role="status">Загружаем состав…</p>}
      {error && (
        <p role="alert">
          {error}{' '}
          <button type="button" className="btn btn--ghost btn--compact" onClick={retry}>
            Повторить
          </button>
        </p>
      )}
      {!loading && !error && data?.availability === 'before_history' && (
        <p>Поимённая история ведётся с {formatDate(data.since)}.</p>
      )}
      {!loading && !error && data?.availability === 'future' && (
        <p>Состав за будущий день недоступен.</p>
      )}
      {!error && data?.availability === 'available' && (
        <div className={styles.tableScroll}>
          <ResizableTable
            className={styles.table}
            stickyHeader
            aria-label="Проживающие на дату"
            resizeKey={`dormitories/${dormitoryId}/residents/history`}
            columnKeys={['name', 'personnel-number', 'hostel']}
          >
            <thead>
              <tr>
                <th scope="col">ФИО</th>
                <th scope="col">Таб. №</th>
                <th scope="col">Место проживания</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={row.id}>
                  <td>{row.full_name || '—'}</td>
                  <td>{row.personnel_number || '—'}</td>
                  <td>{row.hostel_name || '—'}</td>
                </tr>
              ))}
            </tbody>
          </ResizableTable>
          {!loading && data.rows.length === 0 && (
            <p className={styles.empty}>
              {pager.search
                ? 'По вашему запросу проживающие не найдены.'
                : 'На эту дату проживающих нет.'}
            </p>
          )}
        </div>
      )}
    </DormitoryTableFrame>
  );
}
