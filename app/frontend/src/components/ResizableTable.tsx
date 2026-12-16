import {
  Children,
  cloneElement,
  isValidElement,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import type { ComponentPropsWithoutRef, ReactNode } from 'react';
import { createPortal } from 'react-dom';

import { ColumnResizeHandle, useColumnWidths } from './columnResize';
import { EditorSurfaceContext } from './EditorSurface';
import { useStickyTableHeader } from './useStickyTableHeader';
import styles from './columnResize.module.css';
import headerStyles from './StickyTableHeader.module.css';

type Header = {
  cell: HTMLTableCellElement;
  host: HTMLSpanElement;
  index: number;
  key: string;
  width: number;
  hidden: boolean;
};

function leafHeaders(table: HTMLTableElement): Map<number, HTMLTableCellElement> {
  const cells = new Map<number, HTMLTableCellElement>();
  const occupiedUntil: number[] = [];
  const rows = Array.from(table.tHead?.rows ?? []);
  rows.forEach((row, rowIndex) => {
    let column = 0;
    for (const cell of row.cells) {
      while ((occupiedUntil[column] ?? 0) > rowIndex) column++;
      const endRow = cell.rowSpan === 0 ? rows.length : rowIndex + cell.rowSpan;
      for (let index = column; index < column + cell.colSpan; index++) {
        occupiedUntil[index] = endRow;
      }
      if (cell.colSpan === 1 && cell.tagName === 'TH') cells.set(column, cell);
      column += cell.colSpan;
    }
  });
  return cells;
}

function sameHeaders(a: Header[], b: Header[]): boolean {
  return (
    a.length === b.length &&
    a.every((item, index) => {
      const other = b[index];
      return (
        item.cell === other.cell &&
        item.host === other.host &&
        item.index === other.index &&
        item.key === other.key &&
        item.width === other.width &&
        item.hidden === other.hidden
      );
    })
  );
}

/** Подключает ручную ширину к таблицам со своей разметкой и стилями. */
export function ResizableTable({
  resizeKey,
  columnKeys,
  stickyHeader = false,
  children,
  className,
  style,
  ...props
}: ComponentPropsWithoutRef<'table'> & {
  resizeKey?: string;
  columnKeys?: readonly string[];
  stickyHeader?: boolean;
}): JSX.Element {
  const tableRef = useRef<HTMLTableElement>(null);
  useStickyTableHeader(tableRef, stickyHeader);
  const portalHosts = useRef(new WeakMap<HTMLTableCellElement, HTMLSpanElement>());
  const [headers, setHeaders] = useState<Header[]>([]);
  const [drag, setDrag] = useState<{ table?: string; key: string; width: number } | null>(null);
  const preview = drag?.table === resizeKey ? drag : null;
  const surface = useContext(EditorSurfaceContext);
  const { widths, setWidth, error } = useColumnWidths(surface ? undefined : resizeKey);

  useLayoutEffect(() => {
    const table = tableRef.current;
    if (!table) return;
    const positioned = new Set<HTMLTableCellElement>();
    const labelled = new Map<HTMLTableCellElement, string>();
    const attached = new Set<HTMLSpanElement>();

    function syncHeaders(target: HTMLTableElement): void {
      const leaves = [...leafHeaders(target)];
      for (const [, cell] of leaves) {
        if (['', 'static'].includes(getComputedStyle(cell).position)) {
          cell.dataset.resizePosition = 'true';
          positioned.add(cell);
        }
        const label = cell.textContent?.trim();
        if (label && !cell.hasAttribute('aria-label') && !cell.hasAttribute('aria-labelledby')) {
          cell.setAttribute('aria-label', label);
          labelled.set(cell, label);
        }
      }
      const measured = leaves.map(([index, cell]) => {
        let host = portalHosts.current.get(cell);
        if (!host) {
          host = cell.ownerDocument.createElement('span');
          host.className = styles.host;
          portalHosts.current.set(cell, host);
        }
        if (host.parentNode !== cell) cell.append(host);
        attached.add(host);
        return {
          cell,
          host,
          index,
          key: columnKeys?.[index] ?? `column-${index + 1}`,
          width: cell.offsetWidth || cell.getBoundingClientRect().width,
          hidden: getComputedStyle(cell).display === 'none',
        };
      });
      setHeaders((previous) => {
        const keepBaseline = target.dataset.manualWidths === 'true';
        const previousWidths = new Map(previous.map((header) => [header.key, header.width]));
        const next = measured.map((header) => ({
          ...header,
          width:
            keepBaseline || !header.width
              ? (previousWidths.get(header.key) ?? header.width)
              : header.width,
        }));
        return sameHeaders(previous, next) ? previous : next;
      });
    }

    syncHeaders(table);
    const observer =
      typeof ResizeObserver === 'undefined'
        ? undefined
        : new ResizeObserver((entries) => {
            if (
              table.dataset.manualWidths !== 'true' ||
              entries.some((entry) => entry.target !== table)
            )
              syncHeaders(table);
          });
    observer?.observe(table);
    if (table.parentElement) observer?.observe(table.parentElement);
    return () => {
      observer?.disconnect();
      attached.forEach((host) => host.remove());
      positioned.forEach((cell) => delete cell.dataset.resizePosition);
      labelled.forEach((label, cell) => {
        if (cell.getAttribute('aria-label') === label) cell.removeAttribute('aria-label');
      });
    };
  }, [children, columnKeys]);

  const manual = headers.some(
    (header) => !header.hidden && (widths[header.key] !== undefined || preview?.key === header.key),
  );
  const measured = headers.some((header) => header.width > 0);
  const sized = manual && measured;
  const content = Children.toArray(children);
  let totalWidth = 0;
  if (sized) {
    const groupIndex = content.findIndex(
      (child) => isValidElement(child) && child.type === 'colgroup',
    );
    const group = content[groupIndex];
    const original = isValidElement<{ children?: ReactNode }>(group)
      ? Children.toArray(group.props.children)
      : [];
    const byIndex = new Map(headers.map((header) => [header.index, header]));
    const count = Math.max(original.length, (headers.at(-1)?.index ?? -1) + 1);
    const columns = Array.from({ length: count }, (_, index) => {
      const header = byIndex.get(index);
      if (header?.hidden) return null;
      const width = header
        ? (preview?.key === header.key ? preview.width : (widths[header.key] ?? header.width)) || 96
        : 96;
      totalWidth += width;
      const col = original[index];
      return isValidElement<ComponentPropsWithoutRef<'col'>>(col) && col.type === 'col' ? (
        cloneElement(col, { style: { ...col.props.style, width } })
      ) : (
        <col key={header?.key ?? index} style={{ width }} />
      );
    });
    if (groupIndex >= 0 && isValidElement(group))
      content[groupIndex] = cloneElement(group, {}, columns);
    else {
      const caption = content.findIndex(
        (child) => isValidElement(child) && child.type === 'caption',
      );
      content.splice(caption + 1, 0, <colgroup key="column-widths">{columns}</colgroup>);
    }
  }

  return (
    <>
      <table
        {...props}
        ref={tableRef}
        className={[className, styles.table, stickyHeader && headerStyles.withStickyHeader]
          .filter(Boolean)
          .join(' ')}
        data-manual-widths={sized ? 'true' : undefined}
        style={
          sized
            ? { ...style, width: totalWidth, minWidth: totalWidth, tableLayout: 'fixed' }
            : style
        }
      >
        {content}
      </table>
      {headers.map(({ cell, host, key, index, width }) =>
        createPortal(
          <ColumnResizeHandle
            label={cell.getAttribute('aria-label') || cell.textContent?.trim() || String(index + 1)}
            currentWidth={widths[key] ?? (width || undefined)}
            onPreview={(width) => setDrag(width === null ? null : { table: resizeKey, key, width })}
            onResize={(width) => setWidth(key, width)}
          />,
          host,
          `${resizeKey ?? ''}:${key}`,
        ),
      )}
      {error && <small role="status">{error}</small>}
    </>
  );
}
