import { requestBlob, waitForDormitoryWrites } from './client';
import type { DateRange } from '../workspace/dashboard/dates';

function path(id: string, key: string, action: string, range?: DateRange): string {
  const query = range ? `?${new URLSearchParams({ from: range.from, to: range.to })}` : '';
  return `/dormitories/${encodeURIComponent(id)}/data-transfer/${encodeURIComponent(key)}/${action}${query}`;
}

export async function downloadTableFile(
  id: string,
  key: string,
  action: 'export',
  range?: DateRange,
  name = 'Таблица',
): Promise<void> {
  await waitForDormitoryWrites(id);
  const blob = await requestBlob(path(id, key, action, range));
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  const filename = name.replace(/[<>:"/\\|?*]/g, '-');
  link.download = `Экспорт-${filename}.xlsx`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
