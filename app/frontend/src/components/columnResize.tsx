import { useCallback, useEffect, useRef, useState } from 'react';
import type { KeyboardEvent, PointerEvent } from 'react';

import { request } from '../api/client';
import styles from './columnResize.module.css';

type Widths = Record<string, number>;
type WidthChanges = Map<string, number | null>;
const EMPTY_WIDTHS: Widths = {};
const MIN_WIDTH = 40;
const MAX_WIDTH = 1200;

function limited(width: number): number {
  return Math.round(Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, width)));
}

function changeWidth(widths: Widths, column: string, width: number | null): Widths {
  const next = { ...widths };
  if (width === null) delete next[column];
  else next[column] = width;
  return next;
}

function path(tableKey: string): string {
  return `/table-column-widths?${new URLSearchParams({ table_key: tableKey })}`;
}

// Одна очередь на экземпляр таблицы сохраняет порядок нескольких быстрых правок.
// eslint-disable-next-line react-refresh/only-export-components
export function useColumnWidths(tableKey?: string): {
  widths: Widths;
  setWidth: (column: string, width: number | null) => void;
  error: string;
} {
  const [state, setState] = useState({ tableKey, widths: EMPTY_WIDTHS, error: '' });
  const changes = useRef<WidthChanges>(new Map());
  const requests = useRef(new Map<string, Promise<void>>());

  useEffect(() => {
    const controller = new AbortController();
    const localChanges: WidthChanges = new Map();
    changes.current = localChanges;
    setState({ tableKey, widths: EMPTY_WIDTHS, error: '' });
    if (tableKey) {
      void (requests.current.get(tableKey) ?? Promise.resolve())
        .catch(() => undefined)
        .then(() => {
          if (!controller.signal.aborted)
            return request<{ widths: Widths }>(path(tableKey), { signal: controller.signal });
        })
        .then((response) => {
          if (!response || controller.signal.aborted) return;
          const next = { ...response.widths };
          for (const [column, width] of localChanges) {
            if (width === null) delete next[column];
            else next[column] = width;
          }
          setState((current) => ({ ...current, widths: next }));
        })
        .catch(() => undefined);
    }
    return () => controller.abort();
  }, [tableKey]);

  const setWidth = useCallback(
    (column: string, value: number | null) => {
      const width = value === null ? null : limited(value);
      const localChanges = changes.current;
      localChanges.set(column, width);
      setState((current) => ({
        tableKey,
        widths: changeWidth(
          current.tableKey === tableKey ? current.widths : EMPTY_WIDTHS,
          column,
          width,
        ),
        error: '',
      }));
      if (!tableKey) return;

      const queue = requests.current;
      const operation = (queue.get(tableKey) ?? Promise.resolve())
        .catch(() => undefined)
        .then(() =>
          request<void>(path(tableKey), {
            method: 'PATCH',
            body: JSON.stringify({ column_key: column, width }),
          }),
        );
      queue.set(tableKey, operation);
      void operation
        .catch(() => {
          if (changes.current === localChanges)
            setState((current) => ({ ...current, error: 'Не удалось сохранить ширину столбца.' }));
        })
        .finally(() => {
          if (queue.get(tableKey) === operation) queue.delete(tableKey);
        });
    },
    [tableKey],
  );

  return {
    widths: state.tableKey === tableKey ? state.widths : EMPTY_WIDTHS,
    error: state.tableKey === tableKey ? state.error : '',
    setWidth,
  };
}

function measure(handle: HTMLElement, currentWidth?: number): { width: number; scale: number } {
  const header = handle.closest('th');
  const rendered = header?.getBoundingClientRect().width || 0;
  const layout = header?.offsetWidth || 0;
  return {
    width: currentWidth || layout || rendered || MIN_WIDTH,
    scale: rendered && layout ? rendered / layout : 1,
  };
}

export function ColumnResizeHandle({
  label,
  currentWidth,
  onPreview,
  onResize,
}: {
  label: string;
  currentWidth?: number;
  onPreview?: (width: number | null) => void;
  onResize: (width: number | null) => void;
}): JSX.Element {
  const drag = useRef<{
    id: number;
    x: number;
    width: number;
    scale: number;
    direction: number;
    next?: number;
  } | null>(null);
  const [active, setActive] = useState(false);

  function start(event: PointerEvent<HTMLSpanElement>): void {
    if (event.button !== 0 || drag.current) return;
    event.stopPropagation();
    const target = event.currentTarget;
    drag.current = {
      id: event.pointerId,
      x: event.clientX,
      direction: getComputedStyle(target).direction === 'rtl' ? -1 : 1,
      ...measure(target, currentWidth),
    };
    target.setPointerCapture?.(event.pointerId);
    setActive(true);
  }

  function move(event: PointerEvent<HTMLSpanElement>): void {
    const state = drag.current;
    if (!state || state.id !== event.pointerId) return;
    const delta = event.clientX - state.x;
    if (state.next === undefined && Math.abs(delta) < 2) return;
    state.next = limited(state.width + (state.direction * delta) / state.scale);
    onPreview?.(state.next);
  }

  function finish(event: PointerEvent<HTMLSpanElement>, commit: boolean): void {
    const state = drag.current;
    if (!state || state.id !== event.pointerId) return;
    event.stopPropagation();
    drag.current = null;
    setActive(false);
    if (commit && state.next !== undefined && state.next !== Math.round(state.width))
      onResize(state.next);
    onPreview?.(null);
  }

  function keyDown(event: KeyboardEvent<HTMLSpanElement>): void {
    if (!['ArrowLeft', 'ArrowRight', 'Home'].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.repeat) return;
    if (event.key === 'Home') {
      onResize(null);
      return;
    }
    const direction = getComputedStyle(event.currentTarget).direction === 'rtl' ? -1 : 1;
    const step = (event.shiftKey ? 32 : 12) * direction;
    const { width } = measure(event.currentTarget, currentWidth);
    onResize(limited(width + (event.key === 'ArrowRight' ? step : -step)));
  }

  return (
    <span
      role="separator"
      tabIndex={0}
      aria-label={`Ширина столбца ${label}`}
      aria-orientation="vertical"
      aria-valuemin={MIN_WIDTH}
      aria-valuemax={MAX_WIDTH}
      aria-valuenow={currentWidth === undefined ? undefined : limited(currentWidth)}
      className={styles.handle}
      data-table-tool="true"
      data-resizing={active}
      title="Потяните, чтобы изменить ширину. Двойной щелчок возвращает автоширину."
      onPointerDown={start}
      onPointerMove={move}
      onPointerUp={(event) => finish(event, true)}
      onPointerCancel={(event) => finish(event, false)}
      onLostPointerCapture={(event) => finish(event, false)}
      onClick={(event) => event.stopPropagation()}
      onDoubleClick={(event) => {
        event.stopPropagation();
        onResize(null);
      }}
      onKeyDown={keyDown}
    />
  );
}
