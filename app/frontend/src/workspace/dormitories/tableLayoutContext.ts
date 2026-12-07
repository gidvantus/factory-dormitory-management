import { createContext } from 'react';
import type { ReactNode } from 'react';

export const TableLayoutContext = createContext<{
  exchange: ReactNode;
  period: ReactNode;
  readOnly: boolean;
  clearList?: boolean;
  addRowEnabled?: boolean;
  deleteEmptyRowEnabled?: boolean;
}>({ exchange: null, period: null, readOnly: false });
