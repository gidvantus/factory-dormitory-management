import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';

import { api, ApiError, waitForDormitoryWrites } from '../../api/client';
import type { CustomTab, Dormitory } from '../../api/client';
import { canEdit, useExchangePermissions } from '../../auth/exchangePermissions';
import { WorkspaceIcon } from '../WorkspaceIcon';
import { currentMonth, formatDate, rangeError, todayDate } from '../dashboard/dates';
import type { DateRange } from '../dashboard/dates';
import styles from './Dormitories.module.css';
import { HostelPlaces } from './HostelPlaces';
import { InflowTable } from './InflowTable';
import { OutflowTable } from './OutflowTable';
import { PaymentsTable } from './PaymentsTable';
import { ReportTable } from './ReportTable';
import { ResidentsTable } from './ResidentsTable';
import { ResidentsHistoryTable } from './ResidentsHistoryTable';
import { ArchiveTable } from './ArchiveTable';
import { CustomTabTable } from './CustomTabTable';
import { DormitoryPeriod } from './DormitoryPeriod';
import { DormitorySettingsDialog } from './DormitorySettingsDialog';
import { SettingsContext } from './settingsContext';
import { ReportReadiness } from './ReportReadiness';
import { TableExchange } from './TableExchange';
import { DormitoryTableFrame } from './DormitoryTableFrame';
import { TableLayoutContext } from './tableLayoutContext';
import {
  standardTabs as sections,
  standardClearListDefaults,
  standardParents,
  standardChain,
  standardPath,
  customChain,
} from './tabStructure';

const defaultPeriodColumns: Record<string, string> = {
  inflow: 'Дата заселения',
  outflow: 'Дата выезда',
  settlement: 'Дата расчёта',
  archive: 'Дата создания записи',
};

export function DormitoryDetails(): JSX.Element {
  const permissions = useExchangePermissions();
  const canEditTableSettings = canEdit(permissions, 'table_settings');
  const navigate = useNavigate();
  const [sourceParams] = useSearchParams();
  const { dormitoryId = '', '*': sectionPath = '' } = useParams();
  const [primaryPath, secondaryPath, ...extraPath] = sectionPath.split('/');
  const [status, setStatus] = useState<'loading' | 'ready' | 'missing' | 'error'>('loading');
  const [dormitory, setDormitory] = useState<Dormitory | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [range, setRange] = useState<DateRange>(() => currentMonth());
  useEffect(() => {
    const from = sourceParams.get('from');
    const to = sourceParams.get('to');
    if (
      from &&
      to &&
      /^\d{4}-\d{2}-\d{2}$/.test(from) &&
      /^\d{4}-\d{2}-\d{2}$/.test(to) &&
      !rangeError({ from, to })
    ) {
      setRange({ from, to });
    }
  }, [sourceParams]);
  const [placesMonth, setPlacesMonth] = useState(() => currentMonth().from.slice(0, 7));
  const [customTabs, setCustomTabs] = useState<CustomTab[]>([]);
  const [tabsLoading, setTabsLoading] = useState(true);
  const [tabsError, setTabsError] = useState('');
  const [tabsAttempt, setTabsAttempt] = useState(0);
  const [settings, setSettings] = useState<{
    key?: string;
    page?: 'structure' | 'links' | 'templates';
    createHostel?: boolean;
  } | null>(null);
  const [settingsRevision, setSettingsRevision] = useState(0);
  const [dataRevision, setDataRevision] = useState(0);
  const [importNotice, setImportNotice] = useState<{ table: string; message: string } | null>(null);
  const waitForTabSaves = useRef<(() => Promise<void>) | null>(null);
  const tabScroller = useRef<HTMLElement>(null);

  const selectedCustomTab =
    primaryPath === 'custom' && extraPath.length <= 1
      ? customTabs.find(
          (tab) =>
            String(tab.id) === (extraPath[0] || secondaryPath) &&
            (!extraPath[0] || String(tab.parent_id) === secondaryPath),
        )
      : undefined;
  const customAncestors = selectedCustomTab ? customChain(selectedCustomTab, customTabs) : [];
  const selectedCustomRoot = customAncestors[0];
  const states = dormitory?.section_states ?? {};
  const parents = standardParents(dormitory);
  const active = (key: string): boolean => (states[key] ?? 'active') === 'active';
  const routeStandard =
    primaryPath === 'custom'
      ? selectedCustomRoot?.parent_section
      : secondaryPath || primaryPath || 'report';
  const standardKey =
    primaryPath !== 'custom' &&
    !secondaryPath &&
    ['movement', 'payments'].includes(routeStandard || '')
      ? sections.find((item) => parents[item.path] === routeStandard && active(item.path))?.path ||
        routeStandard
      : routeStandard;
  const section = sections.find((item) => item.path === standardKey);
  const sectionFound =
    !!section &&
    extraPath.length === 0 &&
    (!secondaryPath || parents[secondaryPath] === primaryPath);
  const selectedStandardKeys = standardKey ? standardChain(standardKey, parents) : [];
  const standardDeleted = selectedStandardKeys.some((key) => states[key] === 'deleted');
  const standardReadOnly = selectedStandardKeys.some((key) => states[key] === 'hidden');
  const clearList =
    primaryPath !== 'custom' && standardKey
      ? (dormitory?.standard_clear_list?.[standardKey] ?? standardClearListDefaults[standardKey])
      : undefined;
  const addRowEnabled = standardKey ? dormitory?.standard_add_row?.[standardKey] : undefined;
  const customReadOnly =
    standardReadOnly || standardDeleted || customAncestors.some((tab) => !tab.is_active);
  const rootSections = sections.filter(({ path }) => !parents[path]);
  const fallbackPath =
    rootSections.find(({ path }) => active(path))?.path ??
    (customTabs.find((tab) => !tab.parent_id && !tab.parent_section && tab.is_active)
      ? 'custom/' +
        customTabs.find((tab) => !tab.parent_id && !tab.parent_section && tab.is_active)?.id
      : '');
  const customPath = (tab: CustomTab): string => 'custom/' + tab.id;
  // A section can have every subtab hidden or removed. Keep its management reachable.

  useEffect(() => {
    const scroller = tabScroller.current;
    const active = scroller?.querySelector<HTMLElement>('[aria-current="page"]');
    if (primaryPath !== 'custom' || !scroller || !active) return;
    const bounds = scroller.getBoundingClientRect();
    const selected = active.getBoundingClientRect();
    if (selected.left < bounds.left || selected.right > bounds.right) {
      scroller.scrollLeft += selected.left - bounds.left;
    }
  }, [primaryPath, selectedCustomTab?.id, status]);

  useEffect(() => {
    const controller = new AbortController();
    setCustomTabs([]);
    setTabsLoading(true);
    setTabsError('');

    void api
      .customTabs(dormitoryId, controller.signal)
      .then((tabs) => {
        if (!controller.signal.aborted) {
          setCustomTabs(tabs);
          setTabsLoading(false);
        }
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) {
          setTabsError(
            caught instanceof ApiError ? caught.message : 'Не удалось загрузить вкладки.',
          );
          setTabsLoading(false);
        }
      });
    return () => controller.abort();
  }, [dormitoryId, tabsAttempt]);

  useEffect(() => {
    if (status === 'ready' && !primaryPath && fallbackPath && fallbackPath !== 'report')
      navigate('/cabinet/dormitories/' + dormitoryId + '/' + fallbackPath, { replace: true });
  }, [status, primaryPath, fallbackPath, dormitoryId, navigate]);

  const customPeriodMode = selectedCustomTab?.options?.period_mode ?? 'none';
  const exchangeKey =
    primaryPath === 'custom'
      ? selectedCustomTab?.table_key
      : sectionFound
        ? standardKey
        : undefined;
  const exchangeTable = `${dormitoryId}:${exchangeKey}`;
  useEffect(() => setImportNotice(null), [exchangeTable]);
  const placesRange = useMemo(() => {
    const [year, month] = placesMonth.split('-').map(Number);
    return {
      from: `${placesMonth}-01`,
      to: `${placesMonth}-${new Date(Date.UTC(year, month, 0)).getUTCDate()}`,
    };
  }, [placesMonth]);
  const standardPeriod = standardKey ? dormitory?.period_filters?.[standardKey] : undefined;
  const periodColumn = standardPeriod
    ? standardPeriod.source === 'created'
      ? 'Дата создания записи'
      : standardPeriod.column_name
    : defaultPeriodColumns[standardKey ?? ''];
  const standardPeriodEnabled = standardPeriod ? standardPeriod.source !== 'none' : !!periodColumn;
  const residentsSection = primaryPath !== 'custom' && section?.path === 'residents';
  const residentsDay = residentsSection && range.from === range.to ? range.from : undefined;
  const residentsHistoryDay =
    residentsDay && residentsDay !== todayDate() ? residentsDay : undefined;
  const periodMode =
    primaryPath === 'custom'
      ? customPeriodMode
      : section?.path === 'report' || residentsSection || standardPeriodEnabled
        ? 'range'
        : 'none';
  const periodFilterKey = standardPeriod
    ? `${standardPeriod.source}:${standardPeriod.column_id}:${standardPeriod.include_undated}`
    : '';
  const periodRange = useMemo(() => {
    if (periodMode !== 'month') return range;
    const prefix = range.from.slice(0, 7);
    const [year, month] = prefix.split('-').map(Number);
    return {
      from: `${prefix}-01`,
      to: `${prefix}-${new Date(Date.UTC(year, month, 0)).getUTCDate()}`,
    };
  }, [range, periodMode]);

  async function changePeriod(next: DateRange): Promise<void> {
    if (primaryPath === 'custom') await waitForTabSaves.current?.();
    if (residentsSection) await waitForDormitoryWrites(dormitoryId);
    setRange(next);
  }

  const period =
    (primaryPath === 'custom' ? selectedCustomTab : section?.path !== 'places') &&
    periodMode !== 'none' ? (
      <DormitoryPeriod
        key={`${dormitoryId}:${selectedCustomTab?.id ?? 'standard'}:${periodMode}`}
        mode={periodMode}
        range={periodRange}
        onChange={changePeriod}
        caption={
          primaryPath !== 'custom' && periodColumn && !residentsDay
            ? `Период по полю «${periodColumn}»`
            : undefined
        }
      />
    ) : null;
  const exchange =
    dormitory &&
    !standardDeleted &&
    !residentsHistoryDay &&
    exchangeKey &&
    !['movement', 'payments'].includes(exchangeKey) &&
    (!selectedCustomTab || selectedCustomTab.table_created) ? (
      <TableExchange
        key={exchangeTable}
        dormitoryId={dormitoryId}
        tableKey={exchangeKey}
        name={selectedCustomTab?.name ?? section?.label ?? ''}
        options={selectedCustomTab?.options ?? dormitory.exchange_options?.[exchangeKey] ?? {}}
        range={exchangeKey === 'places' ? placesRange : periodRange}
        readOnly={primaryPath === 'custom' ? customReadOnly : standardReadOnly}
        history={selectedCustomTab?.kind === 'archive'}
        calendar={['report', 'places'].includes(exchangeKey)}
        restoreImportFocus={importNotice?.table === exchangeTable}
        beforeAction={async () => {
          if (primaryPath === 'custom') await waitForTabSaves.current?.();
        }}
        onImported={(message) => {
          setImportNotice({ table: exchangeTable, message });
          setDataRevision((value) => value + 1);
        }}
      />
    ) : null;

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    void api
      .dormitory(dormitoryId, controller.signal)
      .then((item) => {
        if (!controller.signal.aborted) {
          setDormitory(item);
          setStatus('ready');
        }
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setDormitory(null);
          setStatus(
            error instanceof ApiError && [404, 422].includes(error.status) ? 'missing' : 'error',
          );
        }
      });
    return () => controller.abort();
  }, [dormitoryId, attempt]);

  return (
    <section className={styles.page} aria-label="Общежитие" data-testid="dormitory-details-page">
      <Link
        to="/cabinet/dormitories"
        className={styles.backLink}
        data-testid="dormitory-back"
        data-workspace-focus
      >
        <WorkspaceIcon name="chevron" />
        Назад
      </Link>
      {status === 'ready' && dormitory && (
        <>
          <div className={styles.detailsHeading} data-testid="dormitory-details-heading">
            <div className={styles.detailsHeadingCopy}>
              <p className={styles.detailsClient}>Клиент: {dormitory.client_name}</p>
              <h1 tabIndex={-1}>Общежитие «{dormitory.name}»</h1>
              {dormitory.is_archived && <span className={styles.archiveBadge}>Архив</span>}
            </div>
            {canEditTableSettings && (
              <button
                type="button"
                className="btn btn--primary btn--compact"
                data-testid="dormitory-settings-button"
                onClick={() =>
                  setSettings({ key: selectedCustomTab?.table_key ?? standardKey ?? 'residents' })
                }
              >
                Настроить
              </button>
            )}
          </div>
          <ReportReadiness key={dormitoryId} dormitoryId={dormitoryId} />
          <nav ref={tabScroller} className={styles.tabScroller} aria-label="Разделы общежития">
            <div className={styles.tabs}>
              {rootSections
                .filter(({ path }) => active(path))
                .map(({ path, label }) => (
                  <Link
                    key={path}
                    to={`/cabinet/dormitories/${dormitoryId}/${path}`}
                    className={styles.tab}
                    aria-current={selectedStandardKeys.includes(path) ? 'page' : undefined}
                    data-testid={`dormitory-tab-${path}`}
                  >
                    {label}
                  </Link>
                ))}
              {customTabs
                .filter((tab) => !tab.parent_id && !tab.parent_section && tab.is_active)
                .map((tab) => (
                  <Link
                    key={tab.id}
                    to={`/cabinet/dormitories/${dormitoryId}/custom/${tab.id}`}
                    className={styles.tab}
                    aria-current={selectedCustomRoot?.id === tab.id ? 'page' : undefined}
                    data-testid={`dormitory-custom-tab-${tab.id}`}
                  >
                    {tab.name}
                  </Link>
                ))}
            </div>
          </nav>
          {tabsError && (
            <p role="alert" className={styles.tabsError}>
              {tabsError}{' '}
              <button
                className="link-button"
                type="button"
                onClick={() => setTabsAttempt((n) => n + 1)}
              >
                Повторить загрузку вкладок
              </button>
            </p>
          )}

          {selectedStandardKeys.map((key) => {
            const label = sections.find((item) => item.path === key)?.label;
            const children = sections.filter(
              (item) => parents[item.path] === key && active(item.path),
            );
            const custom = customTabs.filter(
              (tab) => !tab.parent_id && tab.parent_section === key && tab.is_active,
            );
            return (
              <nav key={key} className={styles.subtabs} aria-label={'Разделы: ' + label}>
                {!['movement', 'payments'].includes(key) && custom.length > 0 && (
                  <Link
                    className={styles.subtab}
                    to={'/cabinet/dormitories/' + dormitoryId + '/' + standardPath(key, parents)}
                    aria-current={
                      primaryPath !== 'custom' && standardKey === key ? 'page' : undefined
                    }
                  >
                    Основная таблица
                  </Link>
                )}
                {children.map((item) => (
                  <Link
                    key={item.path}
                    className={styles.subtab}
                    to={
                      '/cabinet/dormitories/' + dormitoryId + '/' + standardPath(item.path, parents)
                    }
                    data-testid={'dormitory-subtab-' + item.path}
                    aria-current={selectedStandardKeys.includes(item.path) ? 'page' : undefined}
                  >
                    {item.label}
                  </Link>
                ))}
                {custom.map((tab) => (
                  <Link
                    key={tab.id}
                    className={styles.subtab}
                    to={'/cabinet/dormitories/' + dormitoryId + '/' + customPath(tab)}
                    aria-current={
                      customAncestors.some((item) => item.id === tab.id) ? 'page' : undefined
                    }
                  >
                    {tab.name}
                  </Link>
                ))}
              </nav>
            );
          })}
          {customAncestors.map((node) => {
            const children = customTabs.filter((tab) => tab.parent_id === node.id && tab.is_active);
            return (
              <nav key={node.id} className={styles.subtabs} aria-label={'Подвкладки: ' + node.name}>
                {children.length > 0 && (
                  <Link
                    className={styles.subtab}
                    to={'/cabinet/dormitories/' + dormitoryId + '/' + customPath(node)}
                    aria-current={selectedCustomTab?.id === node.id ? 'page' : undefined}
                  >
                    Основная таблица
                  </Link>
                )}
                {children.map((tab) => (
                  <Link
                    key={tab.id}
                    className={styles.subtab}
                    to={'/cabinet/dormitories/' + dormitoryId + '/' + customPath(tab)}
                    aria-current={
                      customAncestors.some((item) => item.id === tab.id) ? 'page' : undefined
                    }
                  >
                    {tab.name}
                  </Link>
                ))}
              </nav>
            );
          })}
          {primaryPath !== 'custom' && standardReadOnly && (
            <p role="status">
              Вкладка скрыта. Данные доступны только для просмотра и продолжают учитываться в
              отчётах.
            </p>
          )}
          {importNotice?.table === exchangeTable && !standardDeleted && (
            <p className={styles.success} role="status">
              {importNotice.message}
            </p>
          )}
          <SettingsContext.Provider
            value={{
              open: (key, page, createHostel) => setSettings({ key, page, createHostel }),
              revision: settingsRevision,
              readOnly: primaryPath === 'custom' ? customReadOnly : standardReadOnly,
            }}
          >
            {standardDeleted ? (
              <div className={styles.emptySection}>
                <h2>Вкладка удалена</h2>
                <p>Добавьте её обратно через «Настроить».</p>
              </div>
            ) : (
              <TableLayoutContext.Provider
                value={{
                  exchange,
                  period,
                  readOnly: standardReadOnly,
                  clearList,
                  addRowEnabled,
                }}
              >
                <div
                  key={`${dataRevision}:${primaryPath === 'custom' ? '' : periodFilterKey}`}
                  className={styles.sectionContent}
                >
                  {primaryPath === 'custom' ? (
                    tabsLoading ? (
                      <p role="status">Загружаем вкладку…</p>
                    ) : selectedCustomTab ? (
                      <CustomTabTable
                        key={`${dormitoryId}:${selectedCustomTab.id}`}
                        dormitoryId={dormitoryId}
                        range={periodRange}
                        tab={
                          customReadOnly ||
                          (dormitory.is_archived &&
                            selectedCustomTab.options?.data_source === 'arrival_plan')
                            ? { ...selectedCustomTab, is_active: false }
                            : selectedCustomTab
                        }
                        waitForSavesRef={waitForTabSaves}
                        onChanged={(updated) =>
                          setCustomTabs((tabs) =>
                            tabs.map((tab) => (tab.id === updated.id ? updated : tab)),
                          )
                        }
                      />
                    ) : selectedCustomRoot?.is_group ? (
                      <div className={styles.emptySection}>
                        <h2>{selectedCustomRoot.name}</h2>
                        <p>
                          {selectedCustomRoot.is_active
                            ? 'Нет активных подвкладок. Добавьте новую или восстановите существующую через «Настроить».'
                            : 'Раздел скрыт. Подвкладки доступны через «Настроить».'}
                        </p>
                      </div>
                    ) : !tabsError ? (
                      <div className={styles.emptySection}>
                        <h2>Вкладка не найдена</h2>
                        <p>Выберите другую вкладку общежития.</p>
                      </div>
                    ) : null
                  ) : sectionFound && section.path === 'report' ? (
                    <ReportTable dormitoryId={dormitoryId} range={range} />
                  ) : sectionFound && section.path === 'places' ? (
                    <HostelPlaces
                      legacyImport={false}
                      dormitoryId={dormitoryId}
                      month={placesMonth}
                      onMonthChange={setPlacesMonth}
                    />
                  ) : sectionFound && section.path === 'residents' ? (
                    residentsHistoryDay ? (
                      <ResidentsHistoryTable
                        key={`${dormitoryId}:${residentsHistoryDay}`}
                        dormitoryId={dormitoryId}
                        day={residentsHistoryDay}
                      />
                    ) : (
                      <ResidentsTable
                        dormitoryId={dormitoryId}
                        range={standardPeriodEnabled && !residentsDay ? range : undefined}
                      />
                    )
                  ) : sectionFound && standardKey === 'inflow' ? (
                    <InflowTable dormitoryId={dormitoryId} range={range} />
                  ) : sectionFound && standardKey === 'outflow' ? (
                    <OutflowTable dormitoryId={dormitoryId} range={range} />
                  ) : sectionFound &&
                    (standardKey === 'advance' || standardKey === 'settlement') ? (
                    <PaymentsTable
                      dormitoryId={dormitoryId}
                      kind={standardKey as 'advance' | 'settlement'}
                      range={
                        standardKey === 'settlement' || standardPeriodEnabled ? range : undefined
                      }
                    />
                  ) : sectionFound && section.path === 'archive' ? (
                    <ArchiveTable dormitoryId={dormitoryId} range={range} />
                  ) : sectionFound ? (
                    <DormitoryTableFrame
                      className={styles.emptySection}
                      data-testid="dormitory-section"
                      heading={<h2>{section.label}</h2>}
                    >
                      <p data-testid="dormitory-period-applied">
                        Период: {formatDate(range.from)} — {formatDate(range.to)}
                      </p>
                      <p>
                        Нет активных подвкладок. Восстановите или добавьте их обратно через
                        «Настроить».
                      </p>
                    </DormitoryTableFrame>
                  ) : (
                    <p className={styles.error} role="alert">
                      Раздел не найден.
                    </p>
                  )}
                </div>
              </TableLayoutContext.Provider>
            )}
          </SettingsContext.Provider>
          {settings && canEditTableSettings && (
            <DormitorySettingsDialog
              dormitoryId={dormitoryId}
              initialKey={settings.key}
              initialPage={settings.page}
              placesMonth={placesMonth}
              createHostel={settings.createHostel}
              onHostelsChanged={() => setSettingsRevision((value) => value + 1)}
              onClose={() => setSettings(null)}
              onChanged={(data) => {
                setCustomTabs(data.tabs);
                setDormitory((current) =>
                  current
                    ? {
                        ...current,
                        exchange_options: data.exchange_options,
                        standard_clear_list: data.standard_clear_list,
                        standard_add_row: data.standard_add_row,
                        period_filters: data.standard_period_filters,
                        section_states: Object.fromEntries(
                          data.sections.map((item) => [item.key, item.status]),
                        ),
                      }
                    : current,
                );
                setSettingsRevision((value) => value + 1);
              }}
              onOpen={(key) => {
                setSettings(null);
                if (key === 'arrival_plan') {
                  navigate(`/cabinet/personnel?view=planning&dormitory=${dormitoryId}`);
                  return;
                }
                navigate(
                  '/cabinet/dormitories/' +
                    dormitoryId +
                    '/' +
                    (key.startsWith('custom_')
                      ? 'custom/' + key.slice(7)
                      : standardPath(key, parents)),
                );
              }}
            />
          )}
        </>
      )}
      {status === 'loading' && (
        <p className={styles.status} role="status">
          Загружаем общежитие…
        </p>
      )}
      {status === 'missing' && (
        <p className={styles.error} role="alert" data-testid="dormitory-missing">
          Общежитие не найдено.
        </p>
      )}
      {status === 'error' && (
        <div className={styles.error} role="alert">
          <p>Не удалось загрузить общежитие.</p>
          <button
            type="button"
            className={styles.retryButton}
            onClick={() => setAttempt((current) => current + 1)}
          >
            Повторить
          </button>
        </div>
      )}
    </section>
  );
}
