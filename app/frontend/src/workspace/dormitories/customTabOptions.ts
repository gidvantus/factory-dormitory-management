import type { CustomTabOptions } from '../../api/client';

export const defaultTabOptions: CustomTabOptions = {
  table_format: 'list',
  period_mode: 'none',
  date_column_id: null,
  add_row: true,
  delete_empty_row: false,
  clear_list: false,
  row_actions: true,
  show_dates: true,
  import_enabled: true,
  export_enabled: true,
};
