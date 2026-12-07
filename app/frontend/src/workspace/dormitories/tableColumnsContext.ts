import { createContext, useContext, useLayoutEffect } from 'react';
import type {
  CellFillRow,
  CellValue,
  OutflowFields,
  TableColumn,
  TableKey,
} from '../../api/client';

export type ColumnsDialog = null | 'manage' | 'new' | TableColumn;

export interface TableColumnsContext {
  dormitoryId: string;
  table: TableKey;
  columns: TableColumn[];
  loading: boolean;
  error: string;
  deleteEmptyRowEnabled?: boolean;
  dirtyCells?: ReadonlySet<string>;
  markCellDirty?: (key: string, dirty: boolean) => void;
  reload: () => void;
  edit: (dialog: ColumnsDialog) => void;
  values: Record<string, CellValue>;
  fillRows?: Record<number, CellFillRow>;
  fillSaved?: (row: CellFillRow) => void;
  setVisibleRowIds?: (ids: string) => void;
  personnelFields?: Record<string, number>;
  outflowFields?: OutflowFields | null;
  saved: (key: string, value: CellValue) => void;
  trackSave: <T>(key: string, promise: Promise<T>) => Promise<T>;
  waitForRowSaves: (rowId: number, exceptKey?: string) => Promise<void>;
}

export const ColumnsContext = createContext<TableColumnsContext | null>(null);

export function useColumns(): TableColumnsContext {
  const value = useContext(ColumnsContext);
  if (!value) throw new Error('TableColumnsProvider is required');
  return value;
}

export function useTableSaves(): Pick<TableColumnsContext, 'trackSave' | 'waitForRowSaves'> {
  return useColumns();
}

export function useTableCellDraft(key: string, dirty: boolean): void {
  const { markCellDirty } = useColumns();
  useLayoutEffect(() => {
    if (!dirty || !markCellDirty) return;
    markCellDirty(key, true);
    return () => markCellDirty(key, false);
  }, [dirty, key, markCellDirty]);
}
