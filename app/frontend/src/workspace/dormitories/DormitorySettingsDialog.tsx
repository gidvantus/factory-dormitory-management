import { useEffect, useRef, useState } from 'react';
import { ColumnArchiveTabs } from '../../components/ColumnArchiveTabs';
import { useEditorPreview } from '../../components/EditorSurface';
import { EditorSection } from '../../components/EditorSection';
import { api, ApiError, waitForDormitoryWrites } from '../../api/client';
import type {
  ColumnKind,
  CustomTabOptions,
  ExchangeOptions,
  DormitorySettings,
  ReportRow,
  SettingsColumn,
  SettingsInput,
  StandardPeriodFilterView,
  StructureTemplate,
} from '../../api/client';
import { CustomTabOptionsEditor } from './CustomTabOptionsEditor';
import { defaultTabOptions } from './customTabOptions';
import { standardAddRowTables, standardClearListDefaults } from './tabStructure';
import { Modal } from '../../components/Modal';
import { columnKinds } from './columnKinds';
import { RowDialog } from './ReportTable';
import { HostelSettings } from './HostelSettings';
import { CreateCustomTabDialog } from './CreateCustomTabDialog';
import { RuleSummary } from './RuleSummary';
import { TransferColumnSettings } from './TransferColumnSettings';
import { BindingDialog } from '../personnel/BindingDialog';
import type { SourceTable } from '../../api/personnel';
import styles from './DormitorySettingsDialog.module.css';
import optionStyles from './CustomTabOptionsEditor.module.css';
import { CellFillEditor } from './CellFillEditor';
import { ExchangeOptionsEditor } from './ExchangeOptionsEditor';
import { TableSettingsMatrix } from './TableSettingsMatrix';
import type { TableSettingsGroup } from './TableSettingsMatrix';
import { cellFillError, personnelFillSource, sourceFields, supportsCellFill } from './cellFill';
import type { CellFillSource } from '../../api/client';
import { isSystemIdentityRole } from './systemFields';

type Page = 'structure' | 'links' | 'transfers' | 'templates';
type DraftColumn = Omit<SettingsColumn, 'id' | 'table_key'> & { id?: number; local: number };
interface Node {
  key: string;
  name: string;
  parent: string | null;
  status: 'active' | 'hidden' | 'deleted';
  custom: boolean;
  kind?: 'table' | 'archive';
  reason: string | null;
  options?: CustomTabOptions;
  exchange?: ExchangeOptions;
  clearList?: boolean;
  addRow?: boolean;
  periodFilter?: StandardPeriodFilterView;
  dateColumnName?: string | null;
}
const errorText = (error: unknown): string =>
  error instanceof ApiError ? error.message : 'Не удалось выполнить действие. Попробуйте ещё раз.';
const noPeriodFilter: StandardPeriodFilterView = {
  source: 'none',
  column_id: null,
  include_undated: false,
};

/** Пометка для системных полей карточки: ФИО, табельный номер, телефон (#350). */
function systemColumnNote(column: DraftColumn, tableKey: string): string | null {
  // Связь с карточкой есть только у этих таблиц. У выплат full_name/personnel_number —
  // обычные ручные поля ввода, карточкой не управляются (это релиз 5).
  if (tableKey !== 'residents' && tableKey !== 'inflow' && tableKey !== 'outflow') return null;
  if (!isSystemIdentityRole(column.builtin_key) && column.system_named !== true) return null;
  return 'Системное поле: значение берётся из карточки сотрудника и не редактируется в строке';
}

function selectableDates(columns: DraftColumn[]): DraftColumn[] {
  return columns.filter((column) => column.kind === 'date' && !column.archived);
}

function availablePeriodFilter(
  filter: StandardPeriodFilterView,
  columns: DraftColumn[],
): StandardPeriodFilterView {
  return filter.source === 'column' &&
    filter.column_id !== null &&
    !selectableDates(columns).some((column) => (column.id ?? -column.local) === filter.column_id)
    ? noPeriodFilter
    : filter;
}

function standardSettingsGroups(
  node: Node,
  periodFilter: StandardPeriodFilterView | undefined,
  updateNode: (patch: Partial<Node>) => void,
  deleteAction?: TableSettingsGroup['rows'][number],
): TableSettingsGroup[] {
  const groups: TableSettingsGroup[] = [];
  if (periodFilter?.source === 'column' && periodFilter.column_id !== null) {
    groups.push({
      title: 'Фильтр по периоду',
      rows: [
        {
          label: 'Показывать записи без даты',
          description: 'Оставляет в таблице строки без даты, когда выбран период.',
          checked: periodFilter.include_undated,
          onChange: (include_undated) =>
            updateNode({ periodFilter: { ...periodFilter, include_undated } }),
        },
      ],
    });
  }

  const actions: TableSettingsGroup['rows'] = [];
  if (node.addRow !== undefined) {
    actions.push({
      label: 'Добавить строку',
      description: 'Показывает кнопку для ручного добавления строки.',
      checked: node.addRow,
      onChange: (addRow) => updateNode({ addRow }),
    });
  }
  if (deleteAction) actions.push(deleteAction);
  if (node.clearList !== undefined) {
    actions.push({
      label: 'Очистить список',
      description: 'Показывает кнопку очистки списка. Очистка требует подтверждения.',
      checked: node.clearList,
      onChange: (clearList) => updateNode({ clearList }),
    });
  }
  if (actions.length) groups.push({ title: 'Действия с таблицей', rows: actions });

  const exchange = node.exchange ?? {};
  groups.push({
    title: 'Работа с Excel',
    rows: [
      {
        label: 'Импорт данных по шаблону',
        description:
          node.key === 'report' || node.key === 'places'
            ? 'Заполняет пустые ячейки из Excel по шаблону таблицы.'
            : 'Добавляет строки из Excel по шаблону с текущими столбцами таблицы.',
        checked: exchange.import_enabled ?? true,
        onChange: (import_enabled) => updateNode({ exchange: { ...exchange, import_enabled } }),
      },
      {
        label: 'Экспорт данных в Excel',
        description: 'Позволяет скачать данные таблицы в файле Excel.',
        checked: exchange.export_enabled ?? true,
        onChange: (export_enabled) => updateNode({ exchange: { ...exchange, export_enabled } }),
      },
    ],
  });
  return groups;
}

export function DormitorySettingsDialog({
  dormitoryId,
  initialKey,
  initialPage = 'structure',
  placesMonth,
  createHostel = false,
  onHostelsChanged,
  onClose,
  onChanged,
  onOpen,
}: {
  dormitoryId: string;
  initialKey?: string;
  initialPage?: Page;
  placesMonth?: string;
  createHostel?: boolean;
  onHostelsChanged?: () => void;
  onClose: () => void;
  onChanged: (settings: DormitorySettings) => void;
  onOpen: (key: string) => void;
}): JSX.Element {
  const [snapshot, setSnapshot] = useState<DormitorySettings | null>(null);
  const [nodes, setNodes] = useState<Node[]>([]);
  const [tables, setTables] = useState<Record<string, DraftColumn[]>>({});
  const [changedTables, setChangedTables] = useState<string[]>([]);
  const [dirty, setDirty] = useState(false);
  const [selected, setSelected] = useState(initialKey || 'residents');
  const [page, setPage] = useState<Page>(initialPage);
  const [archivedColumns, setArchivedColumns] = useState(false);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [hostelDirty, setHostelDirty] = useState(false);
  const [hostelBusy, setHostelBusy] = useState(false);
  const [mappingBusy, setMappingBusy] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [confirmReload, setConfirmReload] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [creating, setCreating] = useState<{ parent: string | null } | null>(null);
  const [editingRule, setEditingRule] = useState<ReportRow | 'new' | null>(null);
  const [binding, setBinding] = useState<SourceTable | null>(null);
  const [templates, setTemplates] = useState<StructureTemplate[]>([]);
  const [templateName, setTemplateName] = useState('');
  const [templateError, setTemplateError] = useState('');
  const [deleteTemplate, setDeleteTemplate] = useState<number | null>(null);
  const sequence = useRef(0);

  useEffect(() => setArchivedColumns(false), [selected]);

  function hydrate(data: DormitorySettings): void {
    setSnapshot(data);
    setNodes([
      ...data.sections.map((item) => ({
        key: item.key,
        name: item.name,
        parent: item.parent_key,
        status: item.status,
        custom: false,
        exchange: data.exchange_options?.[item.key] ?? {},
        clearList: data.standard_clear_list?.[item.key] ?? standardClearListDefaults[item.key],
        addRow: standardAddRowTables.has(item.key)
          ? (data.standard_add_row?.[item.key] ?? true)
          : undefined,
        periodFilter: data.standard_period_filters?.[item.key],
        reason: item.delete_block_reason,
      })),
      ...data.tabs.map((item) => ({
        key: item.table_key,
        name: item.name,
        parent: item.parent_id ? `custom_${item.parent_id}` : (item.parent_section ?? null),
        status: item.is_active ? ('active' as const) : ('hidden' as const),
        custom: true,
        kind: item.kind,
        options: { ...defaultTabOptions, ...item.options },
        reason: item.delete_block_reason,
      })),
    ]);
    setTables(
      Object.fromEntries(
        Object.entries(data.tables).map(([key, columns]) => [
          key,
          columns.map((column) => ({
            ...column,
            name:
              column.builtin_key === 'action_delete' && column.name === 'Удалить'
                ? 'Удалить строку'
                : column.name,
            local: ++sequence.current,
          })),
        ]),
      ),
    );
    setChangedTables([]);
    setDirty(false);
  }

  useEffect(() => {
    const controller = new AbortController();
    setError('');
    void waitForDormitoryWrites(dormitoryId)
      .then(() => api.dormitorySettings(dormitoryId, controller.signal))
      .then((data) => {
        if (!controller.signal.aborted) hydrate(data);
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) setError(errorText(caught));
      });
    return () => controller.abort();
  }, [dormitoryId, attempt]);

  useEffect(() => {
    if (page !== 'templates') return;
    const controller = new AbortController();
    setTemplateError('');
    void api
      .structureTemplates(controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) setTemplates(items);
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) setTemplateError(errorText(caught));
      });
    return () => controller.abort();
  }, [page]);

  const node = nodes.find((item) => item.key === selected);
  function ancestors(item: Node): Node[] {
    const chain: Node[] = [];
    let current: Node | undefined = item;
    while (current && !chain.some((entry) => entry.key === current?.key)) {
      chain.unshift(current);
      current = nodes.find((entry) => entry.key === current?.parent);
    }
    return chain;
  }
  const blocked = !!node && ancestors(node).some((item) => item.status !== 'active');
  const isArrival = node?.options?.data_source === 'arrival_plan';
  const arrivalTab = snapshot?.tabs.find((tab) => {
    if (!tab.table_created || tab.options?.data_source !== 'arrival_plan') return false;
    const item = nodes.find((entry) => entry.key === tab.table_key);
    return item && ancestors(item).every((entry) => entry.status === 'active');
  });
  const periodColumns = tables[selected] ?? [];
  const periodFilter =
    node?.periodFilter && availablePeriodFilter(node.periodFilter, periodColumns);
  const columns = (tables[selected] ?? []).map((column) => {
    const id = column.id ?? -column.local;
    const linked = Object.entries(tables).flatMap(([key, list]) =>
      list
        .filter(
          (item) =>
            !item.archived &&
            item.fill &&
            ((item.fill.source === selected && item.fill.field === String(id)) ||
              (key === selected && item.fill.match_column_id === id)),
        )
        .map((item) => `Ячейки «${item.name}»`),
    );
    return {
      ...column,
      used_by: [...column.used_by.filter((name) => !name.startsWith('Ячейки «')), ...linked],
    };
  });
  const fillColumns = columns.map((column) => ({ ...column, id: column.id ?? -column.local }));
  const rowDelete = columns.find((column) => column.builtin_key === 'action_delete');
  const fillSources: CellFillSource[] = [
    personnelFillSource,
    ...Object.entries(tables)
      .filter(([key]) => nodes.some((item) => item.key === key && item.status !== 'deleted'))
      .map(([key, list]) => ({
        key: key as CellFillSource['key'],
        name: nodes.find((item) => item.key === key)?.name ?? key,
        fields: sourceFields(list.map((column) => ({ ...column, id: column.id ?? -column.local }))),
      })),
  ];
  useEditorPreview('structure', { selected, nodes, columns, page });
  const rules: ReportRow[] =
    snapshot?.rules.map((item, position) => ({ ...item, position, values: {}, errors: {} })) ?? [];
  function updateColumns(next: DraftColumn[]): void {
    setTables((current) => ({ ...current, [selected]: next }));
    setChangedTables((current) => (current.includes(selected) ? current : [...current, selected]));
    setDirty(true);
    setMessage('');
  }
  function changeColumn(local: number, patch: Partial<DraftColumn>): void {
    updateColumns(
      columns.map((column) => (column.local === local ? { ...column, ...patch } : column)),
    );
  }
  function moveColumn(local: number, direction: number): void {
    const visible = columns.filter((column) => column.archived === archivedColumns);
    const index = visible.findIndex((column) => column.local === local);
    const target = visible[index + direction];
    if (!target) return;
    const next = [...columns];
    const from = next.findIndex((column) => column.local === local);
    const to = next.findIndex((column) => column.local === target.local);
    next.splice(to, 0, next.splice(from, 1)[0]);
    updateColumns(next);
  }
  function leaveHostel(): boolean {
    return (
      !hostelBusy && (!hostelDirty || window.confirm('Закрыть настройки хостела без сохранения?'))
    );
  }
  function updateNode(patch: Partial<Node>): void {
    if (!leaveHostel()) return;
    setNodes((current) =>
      current.map((item) => (item.key === selected ? { ...item, ...patch } : item)),
    );
    setDirty(true);
    setMessage('');
    setConfirmDelete(false);
  }
  function close(): void {
    if (mappingBusy || !leaveHostel()) return;
    if (dirty) setConfirmClose(true);
    else onClose();
  }
  async function save(): Promise<void> {
    if (!snapshot || busy) return;
    const manualTables = changedTables.filter(
      (key) => nodes.find((item) => item.key === key)?.options?.data_source !== 'arrival_plan',
    );
    for (const key of manualTables) {
      const active = tables[key].filter((column) => !column.archived);
      const invalid = active.find(
        (column) =>
          !column.name.trim() ||
          (column.kind === 'select' &&
            (!column.options.some((option) => !option.archived) ||
              column.options.some((option) => !option.label.trim()))),
      );
      if (invalid) {
        setError(
          `Заполните название и варианты списка в таблице «${nodes.find((item) => item.key === key)?.name}».`,
        );
        return;
      }
      for (const column of active) {
        const message = cellFillError(
          column.fill,
          column.kind,
          tables[key].map((item) => ({ ...item, id: item.id ?? -item.local })),
          fillSources,
        );
        if (message) {
          setError(`«${column.name}»: ${message}`);
          return;
        }
      }
    }
    setBusy(true);
    setError('');
    setMessage('');
    try {
      await waitForDormitoryWrites(dormitoryId);
      const deleted = nodes
        .filter(
          (item) =>
            item.status === 'deleted' &&
            (item.custom ||
              snapshot.sections.find((entry) => entry.key === item.key)?.status !== 'deleted'),
        )
        .filter(
          (item) =>
            !ancestors(item)
              .slice(0, -1)
              .some((ancestor) => ancestor.status === 'deleted'),
        )
        .map((item) => item.key);
      const input: SettingsInput = {
        standard_period_filters: Object.fromEntries(
          nodes.flatMap((item) => {
            if (!item.periodFilter || ancestors(item).some((entry) => entry.status === 'deleted'))
              return [];
            const filter = availablePeriodFilter(item.periodFilter, tables[item.key] ?? []);
            if (filter === snapshot.standard_period_filters?.[item.key]) return [];
            const { source, column_id, include_undated } = filter;
            return [[item.key, { source, column_id, include_undated }]];
          }),
        ),
        standard_clear_list: Object.fromEntries(
          nodes.flatMap((item) =>
            item.clearList !== undefined &&
            item.clearList !==
              (snapshot.standard_clear_list?.[item.key] ?? standardClearListDefaults[item.key])
              ? [[item.key, item.clearList]]
              : [],
          ),
        ),
        standard_add_row: Object.fromEntries(
          nodes.flatMap((item) =>
            item.addRow !== undefined &&
            item.addRow !== (snapshot.standard_add_row?.[item.key] ?? true)
              ? [[item.key, item.addRow]]
              : [],
          ),
        ),
        exchange_options: Object.fromEntries(
          nodes
            .filter((item) => !item.custom && !['movement', 'payments'].includes(item.key))
            .map((item) => [item.key, item.exchange ?? {}]),
        ),
        revision: snapshot.revision,
        tables: manualTables
          .filter((key) => {
            const item = nodes.find((entry) => entry.key === key);
            return item && !ancestors(item).some((entry) => entry.status === 'deleted');
          })
          .map((key) => ({
            key,
            columns: tables[key]
              .filter(
                (column) =>
                  column.id ||
                  !column.archived ||
                  (column.name.trim() &&
                    (column.kind !== 'select' ||
                      (column.options.some((option) => !option.archived && option.label.trim()) &&
                        column.options.every((option) => option.label.trim())))),
              )
              .map((column) => ({
                ...(column.id ? { id: column.id } : {}),
                name: column.name.trim() || 'Новый столбец',
                kind: column.kind,
                options: column.options,
                archived: column.archived,
                ...(!column.id &&
                (Object.values(tables).some((list) => list.some((item) => item.fill)) ||
                  nodes.some((item) => item.periodFilter?.column_id === -column.local))
                  ? { client_id: -column.local }
                  : {}),
                ...(column.fill ||
                snapshot.tables[key]?.some((item) => item.id === column.id && item.fill)
                  ? { fill: column.fill ?? null }
                  : {}),
              })),
          })),
        tabs: nodes
          .filter((item) => item.custom && item.status !== 'deleted')
          .map((item) => ({
            key: item.key,
            name: item.name.trim(),
            parent_key: item.parent,
            is_active: item.status === 'active',
            options: item.options,
            date_column_name:
              item.options?.data_source === 'arrival_plan' ? null : item.dateColumnName,
          })),
        sections: Object.fromEntries(
          nodes
            .filter(
              (item) =>
                !item.custom &&
                item.status !== 'deleted' &&
                snapshot.sections.find((entry) => entry.key === item.key)?.status !== item.status,
            )
            .map((item) => [item.key, item.status as 'active' | 'hidden']),
        ),
        deleted,
      };
      const data = await api.saveDormitorySettings(dormitoryId, input);
      hydrate(data);
      onChanged(data);
      setMessage('Изменения сохранены');
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }
  function addColumn(): void {
    setArchivedColumns(false);
    const next = {
      local: ++sequence.current,
      name: '',
      kind: 'text' as const,
      builtin_key: null,
      position: columns.length,
      options: [],
      archived: false,
      used_by: [],
    };
    updateColumns([...columns, next]);
  }
  async function saveTemplate(): Promise<void> {
    if (!templateName.trim() || busy || dirty) return;
    setBusy(true);
    setTemplateError('');
    try {
      await waitForDormitoryWrites(dormitoryId);
      const saved = await api.saveStructureTemplate(dormitoryId, templateName.trim());
      setTemplates((current) => [...current, saved]);
      setTemplateName('');
      setMessage('Независимый шаблон сохранён');
    } catch (caught) {
      setTemplateError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }
  async function removeTemplate(id: number): Promise<void> {
    setBusy(true);
    setTemplateError('');
    try {
      await api.deleteStructureTemplate(id);
      setTemplates((current) => current.filter((item) => item.id !== id));
      setDeleteTemplate(null);
    } catch (caught) {
      setTemplateError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }
  function tree(parent: string | null): JSX.Element[] {
    return nodes
      .filter((item) => item.parent === parent)
      .flatMap((item) => {
        const path = ancestors(item);
        const matches =
          !query ||
          path.some((entry) =>
            entry.name.toLocaleLowerCase().includes(query.toLocaleLowerCase()),
          ) ||
          nodes.some(
            (entry) =>
              ancestors(entry).some((ancestor) => ancestor.key === item.key) &&
              entry.name.toLocaleLowerCase().includes(query.toLocaleLowerCase()),
          );
        return [
          ...(matches
            ? [
                <button
                  key={item.key}
                  type="button"
                  className={`btn btn--quiet btn--compact ${styles.treeItem}`}
                  style={{ paddingLeft: 12 + (path.length - 1) * 18 }}
                  aria-pressed={selected === item.key}
                  onClick={() => {
                    if (selected !== item.key && !leaveHostel()) return;
                    setSelected(item.key);
                    setConfirmDelete(false);
                  }}
                >
                  <span>{item.name}</span>
                  <small>
                    {item.status === 'hidden'
                      ? 'Скрыта'
                      : item.status === 'deleted'
                        ? 'Удалена'
                        : item.options?.data_source === 'arrival_plan'
                          ? 'Из плана'
                          : `${(tables[item.key] ?? []).filter((column) => !column.archived && column.kind !== 'action').length || '—'}`}
                  </small>
                </button>,
              ]
            : []),
          ...tree(item.key),
        ];
      });
  }

  return (
    <Modal
      title="Настройки общежития"
      onClose={close}
      dirty={dirty}
      guardClose={false}
      closeDisabled={busy || hostelBusy || mappingBusy}
      panelClassName={styles.panel}
      containerClassName={styles.overlay}
      testId="dormitory-settings-modal"
    >
      {binding ? (
        <BindingDialog
          inline
          dormitoryId={dormitoryId}
          tableKey={binding}
          onBusyChange={setBusy}
          onClose={() => setBinding(null)}
          onSaved={() => {
            setBinding(null);
            if (snapshot) onChanged(snapshot);
            setMessage('Связь с персоналом сохранена');
          }}
        />
      ) : creating ? (
        <CreateCustomTabDialog
          inline
          onBusyChange={setBusy}
          dormitoryId={dormitoryId}
          parentId={
            creating.parent?.startsWith('custom_') ? Number(creating.parent.slice(7)) : null
          }
          parentSection={
            creating.parent && !creating.parent.startsWith('custom_') ? creating.parent : null
          }
          onClose={() => setCreating(null)}
          onCreated={(tab) => {
            setCreating(null);
            setSelected(tab.table_key);
            setAttempt((value) => value + 1);
            void api
              .dormitorySettings(dormitoryId)
              .then(onChanged)
              .catch((caught: unknown) => setError(errorText(caught)));
          }}
        />
      ) : (
        <div className={styles.shell}>
          <div className={styles.pages} role="tablist" aria-label="Настройки общежития">
            {(
              [
                ['structure', 'Вкладки и таблицы'],
                ['links', 'Связи отчёта'],
                ['transfers', 'Перенос столбцов'],
                ['templates', 'Шаблоны'],
              ] as const
            ).map(([key, label]) => (
              <button
                className="btn btn--tab btn--compact"
                role="tab"
                aria-selected={page === key}
                key={key}
                type="button"
                onClick={() => {
                  if (page !== key && !leaveHostel()) return;
                  setPage(key);
                  setEditingRule(null);
                }}
                disabled={busy || mappingBusy}
              >
                {label}
              </button>
            ))}
          </div>
          {!snapshot && !error && <p role="status">Загружаем структуру…</p>}
          {snapshot && page === 'structure' && (
            <div className={styles.workspace}>
              <aside className={styles.sidebar}>
                <input
                  aria-label="Найти вкладку"
                  placeholder="Найти вкладку…"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
                <div className={styles.tree}>{tree(null)}</div>
                <button
                  className={`btn btn--ghost btn--compact ${styles.add}`}
                  type="button"
                  disabled={busy || dirty || hostelBusy || hostelDirty}
                  onClick={() => setCreating({ parent: null })}
                >
                  + Добавить вкладку
                </button>
                {dirty && <small>Сохраните изменения, чтобы добавлять вкладки по образцу.</small>}
              </aside>
              <main className={styles.editor}>
                {node ? (
                  <>
                    <p className={styles.breadcrumb}>
                      {ancestors(node)
                        .map((item) => item.name)
                        .join(' / ')}
                    </p>
                    <div className={styles.editorHeading}>
                      <div>
                        <h3>{node.name}</h3>
                        {isArrival ? (
                          <p>План заездов этого общежития</p>
                        ) : (
                          selected !== 'places' && (
                            <p>
                              {
                                columns.filter(
                                  (column) => !column.archived && column.kind !== 'action',
                                ).length
                              }{' '}
                              столбцов данных ·{' '}
                              {node.custom ? 'Своя вкладка' : 'Стандартная вкладка'}
                            </p>
                          )
                        )}
                      </div>
                      <button
                        className="btn btn--ghost btn--compact"
                        type="button"
                        disabled={dirty || busy || node.status === 'deleted'}
                        onClick={() => {
                          if (leaveHostel()) onOpen(selected);
                        }}
                      >
                        Открыть таблицу ↗
                      </button>
                    </div>
                    <EditorSection
                      title="Вкладка и доступность"
                      description="Название, видимость и создание подвкладок. Причины недоступных действий указаны рядом."
                    >
                      <fieldset disabled={busy} className={styles.nodeSettings}>
                        {node.custom && (
                          <label>
                            Название вкладки
                            <input
                              value={node.name}
                              maxLength={120}
                              onChange={(event) => updateNode({ name: event.target.value })}
                            />
                          </label>
                        )}
                        <div className={styles.toolbar}>
                          <button
                            className="btn btn--ghost btn--compact"
                            type="button"
                            onClick={() =>
                              updateNode({ status: node.status === 'active' ? 'hidden' : 'active' })
                            }
                          >
                            {node.status === 'deleted'
                              ? 'Добавить обратно'
                              : node.status === 'hidden'
                                ? 'Восстановить вкладку'
                                : 'Скрыть вкладку'}
                          </button>
                          {node.status !== 'deleted' && (
                            <button
                              className="btn btn--danger btn--compact"
                              type="button"
                              disabled={!!node.reason}
                              title={node.reason ?? undefined}
                              onClick={() =>
                                confirmDelete
                                  ? updateNode({ status: 'deleted' })
                                  : setConfirmDelete(true)
                              }
                            >
                              {confirmDelete
                                ? 'Подтвердить удаление вкладки'
                                : 'Удалить пустую вкладку'}
                            </button>
                          )}
                          <button
                            className="btn btn--ghost btn--compact"
                            type="button"
                            disabled={blocked || dirty || node.kind === 'archive'}
                            title={
                              node.kind === 'archive'
                                ? 'Архив действий не содержит подвкладок'
                                : undefined
                            }
                            onClick={() => setCreating({ parent: selected })}
                          >
                            + Подвкладка
                          </button>
                        </div>
                        {node.reason && (
                          <p className={styles.hint}>
                            {node.reason} Можно скрыть вкладку: данные продолжат учитываться в
                            отчёте.
                          </p>
                        )}
                        {confirmDelete && (
                          <p className={styles.warning}>
                            Вкладка и её подвкладки будут удалены. Подтвердите действие кнопкой
                            выше.
                          </p>
                        )}
                      </fieldset>
                    </EditorSection>
                    {blocked && (
                      <p className={styles.warning}>
                        Вкладка или её родитель скрыты либо удалены. Восстановите их перед
                        изменением таблицы.
                      </p>
                    )}
                    {node.custom && node.kind !== 'archive' && (
                      <CustomTabOptionsEditor
                        dormitoryId={dormitoryId}
                        value={node.options ?? defaultTabOptions}
                        onChange={(options) => updateNode({ options })}
                        columns={columns}
                        dateColumnName={node.dateColumnName}
                        onDateColumnName={(dateColumnName) => updateNode({ dateColumnName })}
                        onOpenTransfer={
                          arrivalTab && !dirty ? () => setPage('transfers') : undefined
                        }
                        disabled={blocked || busy}
                      />
                    )}
                    {periodFilter && (
                      <EditorSection title="Фильтр по периоду">
                        <div className={optionStyles.selects}>
                          <label>
                            Столбец для фильтра по периоду
                            <select
                              value={
                                periodFilter.source === 'column'
                                  ? (periodFilter.column_id ?? 'default')
                                  : periodFilter.source
                              }
                              disabled={blocked || busy}
                              onChange={(event) => {
                                const value = event.target.value;
                                updateNode({
                                  periodFilter:
                                    value === 'none'
                                      ? noPeriodFilter
                                      : value === 'created'
                                        ? { ...noPeriodFilter, source: 'created' }
                                        : {
                                            ...periodFilter,
                                            source: 'column',
                                            column_id: Number(value),
                                          },
                                });
                              }}
                            >
                              <option value="none">Без фильтра</option>
                              {node.key === 'archive' && (
                                <option value="created">Дата создания записи</option>
                              )}
                              {periodFilter.source === 'column' &&
                                periodFilter.column_id === null && (
                                  <option value="default">{periodFilter.column_name}</option>
                                )}
                              {selectableDates(periodColumns).map((column) => (
                                <option key={column.local} value={column.id ?? -column.local}>
                                  {column.name.trim() || 'Новый столбец'}
                                </option>
                              ))}
                            </select>
                          </label>
                        </div>
                      </EditorSection>
                    )}
                    {!node.custom && !['movement', 'payments'].includes(node.key) && (
                      <EditorSection title="Фильтр и действия">
                        <div className={styles.tableOptions}>
                          <TableSettingsMatrix
                            resizeKey="dormitories/settings/actions"
                            groups={standardSettingsGroups(
                              node,
                              periodFilter,
                              updateNode,
                              rowDelete && {
                                label: 'Удалить строку',
                                description:
                                  'Добавляет пункт в меню «Действия» с проверкой связанных записей.',
                                checked: !rowDelete.archived,
                                onChange: (enabled) =>
                                  changeColumn(rowDelete.local, { archived: !enabled }),
                              },
                            )}
                            disabled={blocked || busy}
                          />
                        </div>
                      </EditorSection>
                    )}
                    {node.kind === 'archive' && (
                      <ExchangeOptionsEditor
                        value={node.options ?? defaultTabOptions}
                        history
                        disabled={blocked || busy}
                        onChange={(exchange) =>
                          updateNode({
                            options: {
                              ...(node.options ?? defaultTabOptions),
                              ...exchange,
                              import_enabled: false,
                            },
                          })
                        }
                      />
                    )}
                    {selected === 'places' && placesMonth && !blocked && !dirty && (
                      <HostelSettings
                        dormitoryId={dormitoryId}
                        month={placesMonth + '-01'}
                        creating={createHostel}
                        onChanged={onHostelsChanged ?? (() => undefined)}
                        onDirty={setHostelDirty}
                        onBusy={setHostelBusy}
                      />
                    )}
                    {node.kind === 'archive' ? (
                      <EditorSection
                        title="Архив действий"
                        description="История изменений данных текущего общежития заполняется автоматически."
                      >
                        <p>
                          Постоянные столбцы: Дата, Действие, Автор. Записи и столбцы доступны
                          только для чтения. В описании сохраняются вкладка, запись, поле и значения
                          до и после изменения.
                        </p>
                      </EditorSection>
                    ) : isArrival ? null : selected !== 'places' && selected in tables ? (
                      <EditorSection
                        title="Столбцы и порядок"
                        description="Настройте данные таблицы. Убранные столбцы можно восстановить вместе со значениями."
                      >
                        <fieldset disabled={busy || blocked} className={styles.columnEditor}>
                          <div className={styles.columnHeading}>
                            <h4>Столбцы таблицы</h4>
                            <span>Название · формат · порядок</span>
                          </div>
                          {(selected === 'archive' || node.custom) && (
                            <div className={styles.toolbar} style={{ marginBottom: 14 }}>
                              <button
                                className="btn btn--ghost btn--compact"
                                type="button"
                                disabled={dirty}
                                onClick={() => setBinding(selected as SourceTable)}
                              >
                                Связь с персоналом
                              </button>
                              {dirty && (
                                <small>
                                  Сохраните изменения, чтобы настроить связь с персоналом.
                                </small>
                              )}
                            </div>
                          )}
                          {!columns.length && (
                            <p className={styles.empty}>
                              Таблица ещё не создана. Добавьте столбцы и сохраните изменения.
                            </p>
                          )}
                          <ColumnArchiveTabs
                            archived={archivedColumns}
                            onChange={setArchivedColumns}
                            currentCount={columns.filter((column) => !column.archived).length}
                            archivedCount={columns.filter((column) => column.archived).length}
                          />
                          {columns
                            .filter((column) => column.archived === archivedColumns)
                            .map((column, index) => (
                              <div
                                className={`${styles.column} ${column.archived ? styles.archived : ''} ${
                                  systemColumnNote(column, selected) ? styles.systemColumn : ''
                                }`}
                                key={column.local}
                              >
                                <div className={styles.columnLine}>
                                  <span className={styles.index}>{index + 1}</span>
                                  <input
                                    aria-label={`Название столбца ${index + 1}`}
                                    value={column.name}
                                    maxLength={120}
                                    placeholder="Название столбца"
                                    disabled={column.archived}
                                    onChange={(event) =>
                                      changeColumn(column.local, { name: event.target.value })
                                    }
                                  />
                                  <select
                                    aria-label={`Формат столбца ${index + 1}`}
                                    value={column.kind}
                                    disabled={
                                      !!column.builtin_key ||
                                      !!column.type_change_reason ||
                                      column.archived
                                    }
                                    title={column.type_change_reason ?? undefined}
                                    onChange={(event) =>
                                      changeColumn(column.local, {
                                        kind: event.target.value as ColumnKind,
                                        options:
                                          event.target.value === 'select'
                                            ? [{ id: null, label: '', archived: false }]
                                            : [],
                                        fill: null,
                                      })
                                    }
                                  >
                                    {Object.entries(columnKinds)
                                      .filter(
                                        ([kind]) =>
                                          !!column.builtin_key ||
                                          !['action', 'hostel'].includes(kind),
                                      )
                                      .map(([kind, label]) => (
                                        <option key={kind} value={kind}>
                                          {label}
                                        </option>
                                      ))}
                                  </select>
                                  <div className={styles.columnActions}>
                                    <button
                                      className="btn btn--ghost btn--compact btn--icon"
                                      type="button"
                                      aria-label={`Выше: ${column.name}`}
                                      disabled={!index}
                                      onClick={() => moveColumn(column.local, -1)}
                                    >
                                      ↑
                                    </button>
                                    <button
                                      className="btn btn--ghost btn--compact btn--icon"
                                      type="button"
                                      aria-label={`Ниже: ${column.name}`}
                                      disabled={
                                        index ===
                                        columns.filter((item) => item.archived === archivedColumns)
                                          .length -
                                          1
                                      }
                                      onClick={() => moveColumn(column.local, 1)}
                                    >
                                      ↓
                                    </button>
                                    <button
                                      className="btn btn--ghost btn--compact"
                                      type="button"
                                      disabled={!column.archived && column.used_by.length > 0}
                                      title={
                                        column.used_by.length
                                          ? `Используется в связях: ${column.used_by.join(', ')}`
                                          : undefined
                                      }
                                      onClick={() =>
                                        changeColumn(column.local, { archived: !column.archived })
                                      }
                                    >
                                      {column.archived ? 'Показать' : 'Скрыть'}
                                    </button>
                                  </div>
                                </div>
                                {systemColumnNote(column, selected) && (
                                  <small
                                    className={styles.systemBadge}
                                    data-testid={`system-column-${column.local}`}
                                  >
                                    {systemColumnNote(column, selected)}
                                  </small>
                                )}
                                {node.custom &&
                                  !column.archived &&
                                  !column.builtin_key &&
                                  supportsCellFill(column.kind) && (
                                    <CellFillEditor
                                      value={column.fill}
                                      kind={column.kind}
                                      columnId={column.id ?? -column.local}
                                      columns={fillColumns}
                                      sources={fillSources}
                                      table={selected}
                                      onChange={(fill) => changeColumn(column.local, { fill })}
                                    />
                                  )}
                                {!!column.used_by.length && (
                                  <small className={styles.dependency}>
                                    ↗{' '}
                                    {column.used_by.some((name) => name.startsWith('Ячейки «'))
                                      ? 'Используется в связях'
                                      : 'Используется в отчёте'}
                                    : {column.used_by.join(', ')}
                                  </small>
                                )}
                                {column.kind === 'action' &&
                                  column.builtin_key?.startsWith('action_') && (
                                    <small className={styles.hint}>
                                      Действие с записью. В таблице находится в меню «Действия».
                                    </small>
                                  )}
                                {column.kind === 'select' && !column.archived && (
                                  <fieldset
                                    disabled={
                                      !!column.builtin_key && column.builtin_key !== 'gender'
                                    }
                                    className={styles.options}
                                  >
                                    <legend>Варианты списка</legend>
                                    {column.options.map((option, optionIndex) => (
                                      <div key={option.id ?? optionIndex}>
                                        <input
                                          aria-label={`Вариант ${optionIndex + 1} столбца ${index + 1}`}
                                          value={option.label}
                                          maxLength={120}
                                          onChange={(event) =>
                                            changeColumn(column.local, {
                                              options: column.options.map((item, i) =>
                                                i === optionIndex
                                                  ? { ...item, label: event.target.value }
                                                  : item,
                                              ),
                                            })
                                          }
                                        />
                                        <button
                                          className="btn btn--ghost btn--compact"
                                          type="button"
                                          onClick={() =>
                                            changeColumn(column.local, {
                                              options: option.id
                                                ? column.options.map((item, i) =>
                                                    i === optionIndex
                                                      ? { ...item, archived: !item.archived }
                                                      : item,
                                                  )
                                                : column.options.filter(
                                                    (_, i) => i !== optionIndex,
                                                  ),
                                            })
                                          }
                                        >
                                          {option.archived
                                            ? 'Вернуть вариант'
                                            : option.id
                                              ? 'В архив'
                                              : 'Убрать вариант'}
                                        </button>
                                        {option.archived && <small>В архиве</small>}
                                      </div>
                                    ))}
                                    <button
                                      className="btn btn--ghost btn--compact"
                                      type="button"
                                      disabled={column.options.length >= 200}
                                      onClick={() =>
                                        changeColumn(column.local, {
                                          options: [
                                            ...column.options,
                                            { id: null, label: '', archived: false },
                                          ],
                                        })
                                      }
                                    >
                                      + Вариант
                                    </button>
                                  </fieldset>
                                )}
                              </div>
                            ))}
                          <button
                            className={`btn btn--ghost btn--compact ${styles.add}`}
                            type="button"
                            onClick={addColumn}
                          >
                            + Добавить столбец
                          </button>
                          <p className={styles.hint}>
                            Тип существующего столбца сохраняется вместе с данными. Убранные столбцы
                            можно вернуть; значения останутся на месте.
                          </p>
                        </fieldset>
                      </EditorSection>
                    ) : selected !== 'places' ? (
                      <p className={styles.empty}>
                        В этом разделе таблица настраивается в самом разделе. Подвкладки можно
                        добавлять здесь.
                      </p>
                    ) : null}
                  </>
                ) : (
                  <p>Выберите вкладку слева.</p>
                )}
              </main>
            </div>
          )}
          {snapshot && page === 'links' && (
            <main className={styles.fullPage}>
              <div className={styles.editorHeading}>
                <div>
                  <h3>Как заполняется общий отчёт</h3>
                  <p>Каждое правило считает значения отдельно за каждую дату.</p>
                </div>
                <button
                  className="btn btn--ghost btn--compact"
                  type="button"
                  disabled={dirty || busy}
                  onClick={() => setEditingRule('new')}
                >
                  + Строка отчёта
                </button>
              </div>
              {dirty && (
                <p className={styles.warning}>
                  Сохраните изменения структуры перед настройкой связей.
                </p>
              )}
              {editingRule ? (
                <RowDialog
                  inline
                  onBusyChange={setBusy}
                  dormitoryId={dormitoryId}
                  row={editingRule === 'new' ? null : editingRule}
                  rows={rules}
                  onClose={() => setEditingRule(null)}
                  onChanged={() => {
                    setAttempt((value) => value + 1);
                    void api
                      .dormitorySettings(dormitoryId)
                      .then(onChanged)
                      .catch((caught: unknown) => setError(errorText(caught)));
                  }}
                />
              ) : (
                rules.map((row) => (
                  <article className={styles.rule} key={row.id}>
                    <div>
                      <h4>{row.name}</h4>
                      <RuleSummary row={row} settings={snapshot} />
                    </div>
                    <div className={styles.toolbar}>
                      {row.link && (
                        <button
                          className="btn btn--ghost btn--compact"
                          type="button"
                          disabled={dirty}
                          onClick={() => onOpen(row.link!.table_key)}
                        >
                          К источнику ↗
                        </button>
                      )}
                      <button
                        className="btn btn--ghost btn--compact"
                        type="button"
                        disabled={dirty}
                        onClick={() => setEditingRule(row)}
                      >
                        Настроить
                      </button>
                    </div>
                  </article>
                ))
              )}
            </main>
          )}
          {snapshot && page === 'transfers' && (
            <main className={styles.fullPage}>
              {dirty ? (
                <p>Сохраните изменения столбцов, прежде чем настраивать соответствия.</p>
              ) : (
                <TransferColumnSettings
                  dormitoryId={dormitoryId}
                  arrivalTabId={arrivalTab?.id}
                  initialArrival={isArrival && !blocked}
                  disabled={busy}
                  onBusy={setMappingBusy}
                />
              )}
            </main>
          )}
          {snapshot && page === 'templates' && (
            <main className={styles.fullPage}>
              <h3>Библиотека структур</h3>
              <p className={styles.hint}>
                Шаблон хранит структуру вкладок, формулы, связи и цвета на момент сохранения. Записи
                и дневные значения не копируются. Исходное общежитие и копии меняются независимо.
              </p>
              <div className={styles.templateSave}>
                <label>
                  Название нового шаблона
                  <input
                    value={templateName}
                    maxLength={120}
                    placeholder="Например, Рабочее общежитие"
                    onChange={(event) => setTemplateName(event.target.value)}
                  />
                </label>
                <button
                  className="btn btn--primary btn--compact"
                  type="button"
                  disabled={!templateName.trim() || dirty || busy}
                  onClick={() => void saveTemplate()}
                >
                  Сохранить структуру
                </button>
              </div>
              {dirty && <p className={styles.warning}>Сначала сохраните изменения структуры.</p>}
              {templateError && <p role="alert">{templateError}</p>}
              {!templates.length && <p className={styles.empty}>Сохранённых структур пока нет.</p>}
              {templates.map((template) => (
                <article className={styles.rule} key={template.id}>
                  <div>
                    <h4>{template.name}</h4>
                    <p>
                      {template.tab_count} вкладок ·{' '}
                      {new Date(template.created_at).toLocaleDateString('ru')}
                    </p>
                  </div>
                  <button
                    className="btn btn--danger btn--compact"
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      deleteTemplate === template.id
                        ? void removeTemplate(template.id)
                        : setDeleteTemplate(template.id)
                    }
                  >
                    {deleteTemplate === template.id
                      ? 'Подтвердить удаление шаблона'
                      : 'Удалить шаблон'}
                  </button>
                </article>
              ))}
              <p className={styles.hint}>
                При создании общежития выберите «По образцу» и сохранённый шаблон. Структуру
                отдельной вкладки можно взять из другого общежития через «Добавить вкладку».
              </p>
            </main>
          )}
          <footer className={styles.footer}>
            <div>
              {error && (
                <p role="alert" className={styles.error}>
                  {error}
                  {
                    <button
                      className="btn btn--ghost btn--compact"
                      type="button"
                      onClick={() =>
                        dirty ? setConfirmReload(true) : setAttempt((value) => value + 1)
                      }
                    >
                      {!snapshot ? 'Повторить' : 'Обновить настройки'}
                    </button>
                  }
                </p>
              )}
              {message && <p role="status">{message}</p>}
              {dirty && <span className={styles.unsaved}>Есть несохранённые изменения</span>}
            </div>
            <div className={styles.toolbar}>
              <button
                className="btn btn--ghost btn--compact"
                type="button"
                disabled={busy}
                onClick={close}
              >
                Закрыть
              </button>
              <button
                className="btn btn--primary btn--compact"
                type="button"
                disabled={!dirty || busy}
                onClick={() => void save()}
              >
                {busy ? 'Сохраняем…' : 'Сохранить изменения'}
              </button>
            </div>
          </footer>
          {confirmClose && (
            <div className={styles.leave} role="alert">
              <span>Изменения ещё не сохранены.</span>
              <button
                className="btn btn--ghost btn--compact"
                type="button"
                onClick={() => setConfirmClose(false)}
              >
                Продолжить настройку
              </button>
              <button className="btn btn--ghost btn--compact" onClick={onClose} type="button">
                Закрыть без сохранения
              </button>
            </div>
          )}
          {confirmReload && (
            <div className={styles.leave} role="alert">
              <span>При обновлении несохранённые изменения будут отменены.</span>
              <button
                className="btn btn--ghost btn--compact"
                type="button"
                onClick={() => setConfirmReload(false)}
              >
                Продолжить настройку
              </button>
              <button
                className="btn btn--ghost btn--compact"
                type="button"
                onClick={() => {
                  setConfirmReload(false);
                  setAttempt((value) => value + 1);
                }}
              >
                Отменить изменения и обновить
              </button>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
