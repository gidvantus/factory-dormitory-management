import { useLayoutEffect } from 'react';
import type { RefObject } from 'react';

interface StickyTable {
  table: HTMLTableElement;
  header: HTMLTableSectionElement;
  scrollport: HTMLElement | null;
  offset: number;
  height: number;
}

const tables = new Set<StickyTable>();
let frame = 0;
let stopListening: (() => void) | undefined;

function findScrollport(table: HTMLTableElement): HTMLElement | null {
  for (
    let parent = table.parentElement;
    parent && parent !== document.body;
    parent = parent.parentElement
  ) {
    if (['auto', 'scroll', 'hidden', 'overlay'].includes(getComputedStyle(parent).overflowY))
      return parent;
  }
  return null;
}

function cssZoom(element: HTMLElement): number {
  return element.currentCSSZoom || Number(getComputedStyle(element).zoom) || 1;
}

function update(): void {
  frame = 0;
  const viewportTop = window.visualViewport?.offsetTop ?? 0;
  // Сначала измеряем все таблицы, затем применяем смещения. В «Размещении
  // персонала» одновременно может быть несколько таблиц хостелов.
  const positions = Array.from(tables, (entry) => {
    const { table, header, scrollport } = entry;
    const bounds = header.getBoundingClientRect();
    const zoom = cssZoom(table);
    let offset = 0;
    if (scrollport && bounds.top < viewportTop) {
      // Перед таблицей в прокручиваемой области могут быть сообщения об ошибке.
      // Липкая ячейка отсчитывает top от края этой области, а не от шапки.
      const scrollportTop =
        scrollport.getBoundingClientRect().top + scrollport.clientTop * cssZoom(scrollport);
      const target = Math.min(viewportTop, table.getBoundingClientRect().bottom - bounds.height);
      offset = Math.max(0, target - scrollportTop) / zoom;
    }
    return { entry, offset, height: bounds.height / zoom };
  });
  for (const { entry, offset, height } of positions) {
    if (offset !== entry.offset) {
      entry.offset = offset;
      entry.header.style.setProperty('--table-header-offset', `${offset}px`);
    }
    if (height !== entry.height) {
      entry.height = height;
      entry.table.style.setProperty('--table-header-height', `${height}px`);
    }
  }
}

function schedule(): void {
  if (!frame) frame = requestAnimationFrame(update);
}

function listen(): () => void {
  const viewport = window.visualViewport;
  window.addEventListener('scroll', schedule, { capture: true, passive: true });
  window.addEventListener('resize', schedule);
  viewport?.addEventListener('scroll', schedule);
  viewport?.addEventListener('resize', schedule);
  return () => {
    window.removeEventListener('scroll', schedule, true);
    window.removeEventListener('resize', schedule);
    viewport?.removeEventListener('scroll', schedule);
    viewport?.removeEventListener('resize', schedule);
    cancelAnimationFrame(frame);
    frame = 0;
  };
}

/** Учитывает прокрутку страницы, оставляя шапку в родной горизонтальной области. */
export function useStickyTableHeader(ref: RefObject<HTMLTableElement>, enabled: boolean): void {
  useLayoutEffect(() => {
    const table = ref.current;
    const header = table?.tHead;
    if (!enabled || !table || !header) return;

    const entry = { table, header, scrollport: findScrollport(table), offset: 0, height: 0 };
    tables.add(entry);
    stopListening ??= listen();

    const sizes = typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(schedule);
    sizes?.observe(entry.scrollport ?? table.parentElement ?? table);
    schedule();
    return () => {
      sizes?.disconnect();
      tables.delete(entry);
      header.style.removeProperty('--table-header-offset');
      table.style.removeProperty('--table-header-height');
      if (!tables.size) {
        stopListening?.();
        stopListening = undefined;
      }
    };
  }, [ref, enabled]);
}
