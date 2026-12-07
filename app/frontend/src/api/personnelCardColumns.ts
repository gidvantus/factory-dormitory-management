import { request } from './client';
import type { IdentityFields } from './personnel';

export type CardField = keyof IdentityFields;
export type CardColumnFields = Partial<Record<CardField, number>>;

export interface CardColumn {
  id: number;
  name: string;
  kind: 'text' | 'number';
}

export interface CardSourceTable {
  key: string;
  name: string;
  columns: CardColumn[];
  fields: CardColumnFields;
}

export interface CardSourceDormitory {
  id: number;
  name: string;
  client_name: string | null;
  tables: CardSourceTable[];
}

export interface CardColumnMapping {
  dormitory_id: number;
  table_key: string;
  fields: CardColumnFields;
}

export const personnelCardColumnsApi = {
  load: (signal?: AbortSignal): Promise<{ dormitories: CardSourceDormitory[] }> =>
    request('/personnel/card-columns', { signal }),
  save: (mappings: CardColumnMapping[]): Promise<{ updated_cards: number }> =>
    request('/personnel/card-columns', {
      method: 'PUT',
      body: JSON.stringify({ mappings }),
    }),
};
