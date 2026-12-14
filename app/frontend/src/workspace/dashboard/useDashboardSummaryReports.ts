import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import type {
  DashboardSummaryReportMetrics,
  DashboardSummaryReportSource,
  DashboardSummarySettings,
} from '../../api/dashboardBlocks';
import type { DateRange } from './dates';
import { selectedSummaryReportSources, summarySourceKey } from './summaryModel';

type Catalog =
  { status: 'loading' | 'error' } | { status: 'ready'; rows: DashboardSummaryReportSource[] };

export function useDashboardSummaryReports(
  draft: DashboardSummarySettings | null,
  { from, to }: DateRange,
  stored: DashboardSummaryReportMetrics | undefined,
): {
  rows: DashboardSummaryReportSource[];
  metrics: DashboardSummaryReportMetrics;
  status?: { text: string; error?: boolean };
  retry: () => void;
} {
  const [catalog, setCatalog] = useState<Catalog>({ status: 'loading' });
  const [catalogAttempt, setCatalogAttempt] = useState(0);
  const [previewAttempt, setPreviewAttempt] = useState(0);
  const [preview, setPreview] = useState<{
    range: string;
    metrics: DashboardSummaryReportMetrics;
  }>();
  const [failedRequest, setFailedRequest] = useState('');
  const editing = draft !== null;
  const range = `${from}/${to}`;

  useEffect(() => {
    if (!editing) return;
    const controller = new AbortController();
    setCatalog({ status: 'loading' });
    void api.dashboardSummaryRows(controller.signal).then(
      (rows) => {
        if (!controller.signal.aborted) setCatalog({ status: 'ready', rows });
      },
      () => {
        if (!controller.signal.aborted) setCatalog({ status: 'error' });
      },
    );
    return () => controller.abort();
  }, [editing, catalogAttempt]);

  const metrics = { ...(preview?.range === range ? preview.metrics : undefined), ...stored };
  const pending = draft
    ? selectedSummaryReportSources(draft)
        .filter((source) => !Object.hasOwn(metrics, summarySourceKey(source)))
        .sort((a, b) => summarySourceKey(a).localeCompare(summarySourceKey(b), 'ru'))
    : [];
  // Перестановка показателей и правки других полей не запускают новый запрос.
  const request = pending.length ? JSON.stringify(pending) : '';
  const requestKey = `${range}/${previewAttempt}/${request}`;
  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    setFailedRequest('');
    const sources = JSON.parse(request) as DashboardSummaryReportSource[];
    void api.previewDashboardSummary(sources, from, to, controller.signal).then(
      (response) => {
        if (controller.signal.aborted) return;
        setPreview((current) => ({
          range,
          metrics: { ...(current?.range === range ? current.metrics : undefined), ...response },
        }));
        if (sources.some((source) => !Object.hasOwn(response, summarySourceKey(source)))) {
          setFailedRequest(requestKey);
        }
      },
      () => {
        if (!controller.signal.aborted) setFailedRequest(requestKey);
      },
    );
    return () => controller.abort();
  }, [from, to, range, request, requestKey]);

  let status: { text: string; error?: boolean } | undefined;
  if (catalog.status === 'error') {
    status = { text: 'Не удалось загрузить список строк Общего отчёта.', error: true };
  } else if (catalog.status === 'loading') {
    status = { text: 'Загружаем строки Общего отчёта…' };
  } else if (request) {
    status =
      failedRequest === requestKey
        ? { text: 'Не удалось рассчитать выбранные строки для предпросмотра.', error: true }
        : { text: 'Рассчитываем выбранные строки…' };
  }

  return {
    rows: catalog.status === 'ready' ? catalog.rows : [],
    metrics,
    status,
    retry: () => {
      if (catalog.status === 'error') setCatalogAttempt((attempt) => attempt + 1);
      else setPreviewAttempt((attempt) => attempt + 1);
    },
  };
}
