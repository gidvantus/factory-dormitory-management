import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { mockFetch } from '../test/mockFetch';
import { ResizableTable } from './ResizableTable';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Table(): JSX.Element {
  return (
    <ResizableTable resizeKey="dashboard/report/42" columnKeys={['name', '2026-12-08']}>
      <colgroup className="existing-columns">
        <col className="name-column" />
        <col className="date-column" />
      </colgroup>
      <thead>
        <tr>
          <th>Сотрудник</th>
          <th>08.12</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Алексей</td>
          <td>102 %</td>
        </tr>
      </tbody>
    </ResizableTable>
  );
}

it('показывает ширину во время перетаскивания, сохраняет итог и возвращает автоширину', async () => {
  vi.spyOn(HTMLTableCellElement.prototype, 'offsetWidth', 'get').mockReturnValue(120);
  vi.stubGlobal('PointerEvent', MouseEvent);
  const saved: Record<string, number> = {};
  const changes = vi.fn();
  mockFetch((url, init) => {
    expect(new URL(url, 'http://localhost').searchParams.get('table_key')).toBe(
      'dashboard/report/42',
    );
    if (init?.method !== 'PATCH') return { status: 200, body: { widths: { ...saved } } };
    const change = JSON.parse(String(init.body)) as { column_key: string; width: number | null };
    changes(change);
    if (change.width === null) delete saved[change.column_key];
    else saved[change.column_key] = change.width;
    return { status: 204 };
  });
  const page = render(<Table />);
  const handle = await screen.findByRole('separator', { name: 'Ширина столбца 08.12' });
  expect(screen.getByRole('columnheader', { name: '08.12' })).toBeVisible();
  expect(screen.getByRole('table')).not.toHaveAttribute('data-manual-widths');
  fireEvent.pointerDown(handle, { clientX: 120, button: 0 });
  fireEvent.pointerMove(handle, { clientX: 170 });
  expect(screen.getByRole('table')).toHaveStyle({ width: '290px' });
  expect(changes).not.toHaveBeenCalled();
  fireEvent.pointerUp(handle, { clientX: 170 });
  await waitFor(() =>
    expect(changes).toHaveBeenCalledExactlyOnceWith({ column_key: '2026-12-08', width: 170 }),
  );

  page.unmount();
  render(<Table />);
  await waitFor(() =>
    expect(screen.getByRole('table').querySelector('.existing-columns .date-column')).toHaveStyle({
      width: '170px',
    }),
  );
  fireEvent.doubleClick(screen.getByRole('separator', { name: 'Ширина столбца 08.12' }));
  await waitFor(() =>
    expect(changes).toHaveBeenLastCalledWith({ column_key: '2026-12-08', width: null }),
  );
  expect(screen.getByRole('table')).not.toHaveAttribute('data-manual-widths');
  expect(
    screen.getByRole('table').querySelector('.existing-columns .date-column'),
  ).not.toHaveAttribute('style');
});
