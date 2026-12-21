import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ApiError } from '../api/client';
import { downloadBlob } from '../api/download';
import { personnelApi } from '../api/personnel';
import type {
  Block,
  Employee,
  EmployeeColumnFilter,
  Filter,
  PersonnelData,
  PersonnelImportJob,
  Preferences,
  SavedList,
} from '../api/personnel';
import { useSession } from '../auth/SessionProvider';
import { canEdit as canEditSection, useExchangePermissions } from '../auth/exchangePermissions';
import { currentMonth, dateNumber } from './dashboard/dates';
import type { DateRange } from './dashboard/dates';
import { DormitoryPeriod } from './dormitories/DormitoryPeriod';
import { useFrameRefresh, usePageRefresh } from './usePageRefresh';
import { lockBodyScroll } from '../components/bodyScrollLock';
import { ArrivalPlanningBoard } from './personnel/ArrivalPlanningBoard';
import { ArrivalPlanningPage } from './personnel/ArrivalPlanningPage';
import { PersonnelEmployeeFocus } from './personnel/PersonnelEmployeeFocus';
import { FinishedShifts } from './personnel/FinishedShifts';
import { BlockDialog, SaveListDialog } from './personnel/Dialogs';
import type { Mutate } from './personnel/Forms';
import { PersonnelCreateDialog } from './personnel/PersonnelCreateDialog';
import { EmployeeProfileDialog } from './personnel/EmployeeProfileDialog';
import { PersonnelImportDialog, IMPORT_MAX_BYTES } from './personnel/PersonnelImportDialog';
import { PersonnelProfile } from './personnel/PersonnelProfile';
import type { ProfileTab } from './personnel/PersonnelProfile';
import {
  PersonnelSettingsButton,
  PersonnelSettingsDialog,
} from './personnel/PersonnelSettingsDialog';
import { PersonnelWorkspaceBlock } from './personnel/PersonnelWorkspaceBlock';
import { PersonnelBlockIcon } from './personnel/PersonnelBlockIcon';
import { EmployeeListFilters } from './personnel/EmployeeListFilterPanel';
import { SelectedEmployeesDialog } from './personnel/SelectedEmployeesDialog';
import { useEmployeeList, useDebounced, PAGE_SIZE } from './personnel/serverList';
import {
  employeeDisplayColumns,
  employeeListFields,
  sourceInScope,
} from './personnel/employeeListFilters';
import plant from '../assets/plant.svg';
import resident from '../assets/avatar-rezident.svg';
import personnel from '../assets/avatar-kadrovik.svg';
import manager from '../assets/avatar-komendant.svg';
import {
  dateLabel,
  dayDiff,
  defaultBlocks,
  dormName,
  endingRange,
  message,
  names,
} from './personnel/helpers';
import s from './personnel/Personnel.module.css';
import w from './personnel/PersonnelWorkspace.module.css';
import x from './personnel/PersonnelExchange.module.css';
import listStyles from './personnel/EmployeeList.module.css';
import f from './personnel/PersonnelFocus.module.css';
import type { PersonnelPageExtension } from './personnel/PersonnelPageExtension';

type View = 'workspace' | 'list' | 'planning';
type OpenPerson = (id: string, tab?: ProfileTab) => void;
type Criteria = Omit<SavedList, 'id' | 'name'>;

function directoryCard(person: Employee, archived: ReadonlySet<number>): Employee | null {
  if (!archived.size) return person;
  const current = person.current.filter((item) => !archived.has(item.dormitory_id));
  const sources = person.sources.filter((item) => !archived.has(item.dormitory_id));
  const history = person.history_dormitory_ids.filter((id) => !archived.has(id));
  if (
    current.length === person.current.length &&
    sources.length === person.sources.length &&
    history.length === person.history_dormitory_ids.length
  )
    return person;
  return current.length || sources.length || history.length
    ? { ...person, current, sources, history_dormitory_ids: history }
    : null;
}

export function Personnel({ extension }: { extension?: PersonnelPageExtension } = {}): JSX.Element {
  const [params] = useSearchParams();
  const permissions = useExchangePermissions();
  const canEdit = canEditSection(permissions, 'personnel');
  return params.get('view') === 'planning' && !extension?.active && canEdit ? (
    <ArrivalPlanningPage extension={extension} />
  ) : (
    <PersonnelDirectory extension={extension} />
  );
}

function PersonnelDirectory({ extension }: { extension?: PersonnelPageExtension }): JSX.Element {
  const { user } = useSession();
  const permissions = useExchangePermissions();
  const canImport = permissions.import_enabled !== false;
  const canEdit = canEditSection(permissions, 'personnel');
  const [params, setParams] = useSearchParams();
  const selectedId = params.get('employee');
  const [profileTab, setProfileTab] = useState<ProfileTab>('overview');
  const [data, setData] = useState<PersonnelData | null>(null);
  const onData = extension?.onData;
  useEffect(() => {
    if (data) onData?.(data);
  }, [data, onData]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const [view, setViewState] = useState<View>(
    params.get('view') === 'planning' && canEdit
      ? 'planning'
      : params.get('view') === 'list'
        ? 'list'
        : 'workspace',
  );
  const extended = !!extension,
    customActive = !!extension?.active;
  useEffect(() => {
    if (extended && !customActive)
      setViewState(params.get('view') === 'list' ? 'list' : 'workspace');
  }, [extended, customActive, params]);
  function setView(next: View): void {
    setViewState(next);
    setParams((previous) => {
      const result = new URLSearchParams(previous);
      result.set('view', next);
      if (extension) result.delete('tab');
      if (next === 'planning') {
        if (dormitory && !data?.dormitories.find((item) => item.id === dormitory)?.is_archived)
          result.set('dormitory', String(dormitory));
        else result.delete('dormitory');
      }
      return result;
    });
  }
  const [dormitory, setDormitory] = useState<number | null>(() => {
    const id = Number(params.get('dormitory'));
    return Number.isSafeInteger(id) && id > 0 ? id : null;
  });
  const directoryView = view === 'list' && !customActive;
  const archivedSelection =
    directoryView && data?.dormitories.some((item) => item.id === dormitory && item.is_archived);
  const dormitoryFilter = archivedSelection ? null : dormitory;
  useEffect(() => {
    if (!archivedSelection) return;
    setDormitory(null);
    if (params.get('dormitory') !== String(dormitory)) return;
    const next = new URLSearchParams(params);
    next.delete('dormitory');
    setParams(next, { replace: true });
  }, [archivedSelection, dormitory, params, setParams]);
  const [selectedPeriod, setSelectedPeriod] = useState<DateRange | null>(null);
  const today = data?.today;
  const monthPeriod = useMemo(
    () => (today ? currentMonth(new Date(dateNumber(today))) : currentMonth()),
    [today],
  );
  /**
   * Тот же диапазон, но с устойчивой ссылкой: `monthPeriod` пересчитывается,
   * когда из рамки приходит `today`, и новый объект с теми же датами дёргал
   * эффект рамки вторым запросом на одно открытие (#261).
   */
  const fallbackPeriod = useMemo(
    () => ({ from: monthPeriod.from, to: monthPeriod.to }),
    [monthPeriod.from, monthPeriod.to],
  );
  const period = selectedPeriod ?? fallbackPeriod;
  /**
   * Сервер списка и сводки работает в днях (`days`), а панель показывает диапазон
   * дат. Дни считаются из выбранного диапазона, как и раньше при фильтрации в
   * браузере: одна и та же граница у «завершают вахту» и у блоков.
   */
  const days = Math.min(365, Math.max(1, dayDiff(period.from, period.to)));
  /**
   * Условия рамки — даты, а не объект периода: смена только фильтра списка не
   * меняет `days`/период и не должна перезапрашивать рамку на 164 КБ (#375).
   */
  const periodFrom = period.from;
  const periodTo = period.to;
  const [listMode, setFilter] = useState<Filter | 'finished'>('current');
  const finished = listMode === 'finished';
  const filter = listMode === 'finished' ? 'current' : listMode;
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState<number[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [columnFilters, setColumnFilters] = useState<EmployeeColumnFilter[]>([]);
  const [selectedList, setSelectedList] = useState<string[] | null>(null);
  const [page, setPage] = useState(0);
  const [configuring, setConfiguring] = useState(false);
  const [blockEditor, setBlockEditor] = useState<Block | 'new' | null>(null);
  const [savingList, setSavingList] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const mutating = useRef(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [importJob, setImportJob] = useState<PersonnelImportJob | null>(null);
  const [importBusy, setImportBusy] = useState(false);
  const [importError, setImportError] = useState('');
  /**
   * Номер последнего действия с импортом: загрузка или отмена. Ответы опроса,
   * отправленные до действия человека, устарели — иначе запоздавший `pending`
   * перезаписал бы отмену и опрос пошёл бы заново.
   */
  const importRequest = useRef(0);
  /** Пауза опроса задания: растёт при сетевых ошибках, сбрасывается успешным ответом. */
  const importPollDelay = useRef(500);
  const [importPollTick, setImportPollTick] = useState(0);
  /**
   * Ключ идемпотентности привязан к файлу, а не к клику: если ответ на старт
   * импорта потерялся, повтор того же файла вернёт то же задание, а не второе.
   */
  const importKey = useRef<{ file: string; key: string } | null>(null);
  /**
   * Две ревизии вместо одной (#251): рамка обновляется ещё и по таймеру, а страница
   * сотрудников и её счётчики — только по фокусу и после сохранений. Иначе открытая
   * вкладка раз в минуту тянула карточки списка. Поэтому общий таймер `usePageRefresh`
   * здесь выключен, а его роль играет `useFrameRefresh`.
   */
  const refresh = usePageRefresh({ timer: false });
  const frameRefresh = useFrameRefresh();
  // Список перечитывается после архивации или восстановления общежитий.
  const archivedDormitoryKey = useRef<string | null>(null);
  const [directoryRevision, setDirectoryRevision] = useState(0);
  /**
   * Условия, по которым реально идёт запрос: поиск и условия столбцов применяются
   * после паузы в наборе (#247). Каждый запрос сервер собирает карточки всей
   * организации заново, поэтому буква в поиске не должна стоить отдельной сборки.
   */
  const debouncedQuery = useDebounced(query);
  const debouncedColumnFilters = useDebounced(columnFilters);
  useEffect(() => {
    if (user?.is_active === false || mutating.current) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    void personnelApi
      .workspace(controller.signal, {
        employees: 'none',
        dormitory: dormitoryFilter,
        days,
        period: { from: periodFrom, to: periodTo },
      })
      .then((result) => {
        if (!controller.signal.aborted) {
          const nextArchived = result.dormitories
            .filter((item) => item.is_archived)
            .map((item) => item.id)
            .sort((left, right) => left - right)
            .join(',');
          if (
            archivedDormitoryKey.current !== null &&
            archivedDormitoryKey.current !== nextArchived
          )
            setDirectoryRevision((value) => value + 1);
          archivedDormitoryKey.current = nextArchived;
          setData(result);
          setLoading(false);
          setError('');
        }
      })
      .catch((caught) => {
        if (!controller.signal.aborted) {
          setError(message(caught));
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, [
    attempt,
    refresh,
    frameRefresh,
    user?.is_active,
    dormitoryFilter,
    days,
    periodFrom,
    periodTo,
  ]);
  const criteria: Criteria = {
    filter,
    dormitory: dormitoryFilter,
    days,
    period,
    query: debouncedQuery,
    scope,
    column_filters: debouncedColumnFilters,
  };
  const revision = attempt + refresh + directoryRevision;
  /**
   * Условия для полей ввода и сохранения списка: показывают набранное сразу, тогда
   * как запросы идут по условиям после паузы. Иначе строка фильтра появлялась бы
   * в самой панели с задержкой.
   */
  const shownCriteria: Criteria = { ...criteria, query, column_filters: columnFilters };
  /**
   * Страница сотрудников приходит с сервера (#247): условия, сортировка и
   * разбиение на страницы считаются там, браузер рисует только полученные карточки.
   */
  const list = useEmployeeList(criteria, page, view === 'list' && !finished, revision);
  /**
   * Сводка поверхности приходит в рамке полем `counts` (#247): раньше три числа
   * считались в браузере по всему массиву, а без массива стоили бы трёх запросов
   * страницы, каждый из которых пересобирает карточки заново.
   */
  const summary = (id: Filter): number | null => data?.counts?.[id] ?? null;
  /** Счётчики списка при пустых поиске и фильтрах совпадают со сводкой — второй раз их не считаем. */
  const sameAsSummary = !debouncedQuery.trim() && !scope.length && !debouncedColumnFilters.length;
  /**
   * Числа остальных фильтров приходят с показанной страницей полем `totals`
   * (#375): сервер считает их из того же отбора, поэтому отдельных запросов
   * `per_page=1` на каждый фильтр больше нет.
   */
  /**
   * Ответ за пределами последнего листа: условия сузили список, пока человек стоял
   * на третьей странице. Показываем последнюю существующую, а не пустой экран (#247).
   */
  useEffect(() => {
    if (!list.result) return;
    if (page > 0 && page >= list.result.pages) setPage(Math.max(0, list.result.pages - 1));
  }, [list.result, page]);
  /**
   * Карточки, которые уже показывались. Полного списка на странице больше нет,
   * поэтому профиль и «Список выбранных» берут карточку отсюда.
   */
  const cards = useRef(new Map<string, Employee>());
  useEffect(() => {
    for (const person of list.result?.items ?? []) cards.current.set(person.id, person);
  }, [list.result]);
  useEffect(() => {
    for (const preview of data?.block_previews ?? [])
      for (const person of preview.items) cards.current.set(person.id, person);
  }, [data]);
  useEffect(() => {
    setPage(0);
  }, [listMode, debouncedQuery, dormitoryFilter, period, scope, debouncedColumnFilters]);
  const modalOpen =
    !!selectedId ||
    !!blockEditor ||
    savingList ||
    selectedList !== null ||
    createOpen ||
    importOpen;
  useEffect(() => {
    if (!modalOpen) return;
    // Прокрутку держит общий счётчик: карточка сотрудника поверх страницы
    // отпускает блокировку, не возвращая прокрутку раньше времени (Д1 приёмки).
    return lockBodyScroll();
  }, [modalOpen]);
  const mutate: Mutate = async (action) => {
    if (mutating.current) throw new ApiError(409, 'Дождитесь завершения предыдущего сохранения.');
    mutating.current = true;
    setBusy(true);
    setError('');
    try {
      await action();
      // Второй раз рамку не запрашиваем: тем же тиком её перезапрашивают эффекты
      // (рамка, страница, счётчики) — раньше сохранение тянуло всю выборку (#247).
      setAttempt((value) => value + 1);
    } catch (caught) {
      setError(message(caught));
      throw caught;
    } finally {
      mutating.current = false;
      setBusy(false);
    }
  };
  /**
   * Задание импорта живёт на сервере (#339): опрос продолжается и после закрытия
   * окна, а по завершении список перечитывается — новые карточки уже в реестре.
   * Ответ применяется только пока он не устарел: загрузка нового файла и отмена
   * поднимают `importRequest`, и запоздавший опрос прошлого задания молчит.
   * Успешный ответ сбрасывает паузу, а сетевая ошибка не «замораживает»
   * прогресс: следующий тик планируется с удвоенной паузой (до 8 с).
   */
  const applyImportJob = useCallback((request: number, next: PersonnelImportJob): void => {
    if (request !== importRequest.current) return;
    importPollDelay.current = 500;
    // Терминальный статус закрывает попытку: тот же файл в следующий раз — новое
    // задание, а не возврат старого по тому же `Idempotency-Key` (Ф4 ревью #362).
    if (next.status !== 'pending') importKey.current = null;
    setImportError('');
    setImportJob(next);
    if (next.status !== 'pending') setAttempt((value) => value + 1);
  }, []);
  useEffect(() => {
    if (!importJob || importJob.status !== 'pending') return;
    const request = importRequest.current;
    let cancelled = false;
    const timer = setTimeout(() => {
      void personnelApi
        .importJob(importJob.id)
        .then((next) => {
          if (!cancelled) applyImportJob(request, next);
        })
        .catch((caught) => {
          if (cancelled || request !== importRequest.current) return;
          setImportError(message(caught));
          importPollDelay.current = Math.min(importPollDelay.current * 2, 8000);
          setImportPollTick((value) => value + 1);
        });
    }, importPollDelay.current);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [importJob, importPollTick, applyImportJob]);
  const uploadImport = (file: File): void => {
    setImportError('');
    if (!file.name.toLowerCase().endsWith('.xlsx')) {
      setImportError('Выберите файл .xlsx — шаблон импорта сотрудников.');
      return;
    }
    if (file.size > IMPORT_MAX_BYTES) {
      setImportError('Файл больше 20 МБ — уменьшите его и попробуйте снова.');
      return;
    }
    const request = (importRequest.current += 1);
    const fileId = `${file.name}:${file.size}:${file.lastModified}`;
    if (importKey.current?.file !== fileId)
      importKey.current = { file: fileId, key: crypto.randomUUID() };
    setImportBusy(true);
    void personnelApi
      .startImport(file, importKey.current.key)
      .then((job) => applyImportJob(request, job))
      .catch((caught) => {
        if (request === importRequest.current) setImportError(message(caught));
      })
      .finally(() => setImportBusy(false));
  };
  const cancelImport = (): void => {
    if (!importJob || importBusy) return;
    const request = (importRequest.current += 1);
    setImportBusy(true);
    setImportError('');
    void personnelApi
      .cancelImport(importJob.id)
      .then((job) => applyImportJob(request, job))
      .catch((caught) => {
        if (request === importRequest.current) setImportError(message(caught));
      })
      .finally(() => setImportBusy(false));
  };
  const downloadTemplate = (): void => {
    setImportError('');
    void personnelApi
      .importTemplate()
      .then((blob) => downloadBlob(blob, 'Шаблон-сотрудники.xlsx'))
      .catch((caught) => setImportError(message(caught)));
  };
  const downloadSkipped = (): void => {
    if (!importJob) return;
    setImportError('');
    void personnelApi
      .importSkipped(importJob.id)
      .then((blob) => downloadBlob(blob, 'Пропущенные-строки.xlsx'))
      .catch((caught) => setImportError(message(caught)));
  };
  if (user?.is_active === false)
    return (
      <section className={s.page}>
        <h1>Персонал</h1>
        <p>Активируйте кабинет, чтобы работать с сотрудниками.</p>
      </section>
    );
  if (!data)
    return (
      <section className={s.page}>
        <h1>Персонал</h1>
        {loading ? (
          <p role="status">Загружаем персонал…</p>
        ) : (
          <p role="alert" className={s.error}>
            {error}
            <button
              onClick={() => {
                setLoading(true);
                setAttempt((n) => n + 1);
              }}
            >
              Повторить
            </button>
          </p>
        )}
      </section>
    );
  const blocks = data.preferences.blocks ?? defaultBlocks;
  /**
   * Карточка человека: из уже показанных страниц, затем из рамки (если карточки в ней
   * есть) и по объединённым id.
   *
   * На самой поверхности рамка приходит с `employees=none`: массива сотрудников в ней
   * нет, и сервер больше не собирает карточки всех сотрудников на каждый запрос (#251).
   * Непустой `employees` бывает только у конструктора вкладок — он грузит полный список
   * для своих таблиц и расчётов.
   */
  const cardOf = (id: string): Employee | undefined =>
    cards.current.get(id) ??
    data.employees.find((person) => person.id === id || person.member_ids.includes(id)) ??
    [...cards.current.values()].find((person) => person.member_ids.includes(id));
  const archived = new Set(
    data.dormitories.filter((item) => item.is_archived).map((item) => item.id),
  );
  const rows = (list.result?.items ?? []).flatMap((person) => {
    const card = directoryCard(person, archived);
    if (!card || (filter !== 'all' && person.current.length && !card.current.length)) return [];
    return [card];
  });
  const total = list.result?.total ?? 0;
  const pages = Math.max(1, list.result?.pages ?? 1);
  /**
   * Номер страницы, к которой относятся показанные строки. Берётся из ответа, а не
   * из состояния: иначе подвал и стрелки уходят вперёд таблицы (#247).
   */
  const shownPage = list.result ? list.result.page - 1 : page;
  const visible = rows.map((person) => ({
    ...person,
    current: person.current.filter((source) => sourceInScope(source, criteria)),
  }));
  const directorySelection = (ids: string[]): Employee[] =>
    ids.flatMap((id) => {
      const person = cardOf(id);
      return person ? (directoryCard(person, archived) ?? []) : [];
    });
  const selectedRows = directorySelection(selected);
  const selectedInRows = rows.filter((person) => selected.includes(person.id));
  const listData = archived.size
    ? {
        ...data,
        source_columns: data.source_columns?.filter((item) => !archived.has(item.dormitory_id)),
      }
    : data;
  const listFields = employeeListFields(listData, criteria);
  const extraFields = listFields.filter(
    (field) => field.table && columnFilters.some((rule) => rule.field === field.id),
  );
  const fullCriteria = { ...criteria, dormitory: null, scope: [] };
  const availableFields = employeeListFields(listData, fullCriteria);
  const previewFields = availableFields.filter((field) =>
    extraFields.some((item) => item.id === field.id),
  );
  const columnIds = data.preferences.employee_list_columns;
  const employee = selectedId ? cardOf(selectedId) : undefined;
  const savePreferences = async (changes: Partial<Preferences>): Promise<void> => {
    await mutate(async () => {
      const preferences = await personnelApi.preferences({
        ...data.preferences,
        blocks,
        ...changes,
      });
      setData((current) => (current ? { ...current, preferences } : current));
    });
  };
  const onPerson: OpenPerson = (id, tab = 'overview') => {
    setProfileTab(tab);
    const next = new URLSearchParams(params);
    next.set('employee', id);
    setParams(next);
  };
  const closeProfile = (): void => {
    const next = new URLSearchParams(params);
    next.delete('employee');
    setParams(next, { replace: true });
  };
  const changePeriod = (next: DateRange): void => {
    setSelectedPeriod(next.from === monthPeriod.from && next.to === monthPeriod.to ? null : next);
  };
  const onList = (list: Criteria): void => {
    setFilter(list.filter);
    setDormitory(list.dormitory);
    if (list.period) changePeriod(list.period);
    else if (list.filter === 'ending') changePeriod(endingRange(data.today, list.days));
    setQuery(list.query);
    setScope(list.scope);
    setColumnFilters(list.column_filters ?? []);
    setView('list');
  };
  /**
   * Число под фильтром: при пустых условиях — сводка поверхности, у активного
   * фильтра — `total` показанной страницы, у второго статуса — его счётчик (#247).
   */
  const listSummary = (id: Filter): number | null => {
    if (sameAsSummary) return data.directory_counts?.[id] ?? summary(id);
    if (id === filter && list.result) return list.result.total;
    return list.result?.totals?.[id] ?? null;
  };
  const importRunning = importJob?.status === 'pending';
  return (
    <section
      className={view === 'workspace' ? w.surface : `${s.page} ${w.surface} ${f.surface}`}
      data-testid="personnel-workspace"
      aria-busy={busy}
    >
      <div className={`${s.heading} ${w.heading}`}>
        <div>
          <span className={`${s.eyebrow} ${w.eyebrow}`}>ЛЮДИ И ИХ ИСТОРИЯ</span>
          <h1>Персонал</h1>
          <p>Проживание, вахты и контакты — в одном месте.</p>
        </div>
        <div className={s.actions}>
          {canEdit && (
            <PersonnelSettingsButton disabled={busy} onClick={() => setSettingsOpen(true)} />
          )}
          {canImport && (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              data-testid="personnel-import-open"
              onClick={() => setImportOpen(true)}
            >
              Импорт из Excel
            </button>
          )}
          {canEdit && (
            <>
              <button
                type="button"
                className="btn btn--primary btn--compact"
                data-testid="personnel-add-employee"
                onClick={() => setCreateOpen(true)}
              >
                Добавить сотрудника
              </button>
              {view === 'workspace' && !extension?.active && (
                <button
                  type="button"
                  className="btn btn--primary btn--compact"
                  disabled={busy || blocks.length >= 20}
                  onClick={() => setBlockEditor('new')}
                >
                  <PersonnelBlockIcon name="plus" /> Добавить блок
                </button>
              )}
            </>
          )}
        </div>
      </div>
      {!canEdit && (
        <p className="state" data-testid="personnel-readonly">
          Только просмотр: изменять списки, блоки и планирование может должность с правом изменения
          раздела. Карточка сотрудника правится отдельно.
        </p>
      )}
      <div className={`${s.tabs} ${w.tabs}`} role="tablist" aria-label="Раздел персонала">
        {(
          [
            ['workspace', 'Рабочая поверхность'],
            ['list', 'Сотрудники'],
            ['planning', 'План заездов'],
          ] as const
        )
          .filter(([id]) => canEdit || id !== 'planning')
          .map(([id, label]) => (
            <button
              key={id}
              role="tab"
              aria-selected={!extension?.active && view === id}
              onClick={() => {
                if (
                  id === 'planning' &&
                  data.dormitories.some((item) => item.id === dormitory && item.is_archived)
                )
                  setDormitory(null);
                setView(id);
              }}
            >
              {label}
            </button>
          ))}
        {extension?.tabs}
      </div>
      {!extension?.active && view === 'list' && importRunning && !importOpen && (
        <div className={x.runningBar} data-testid="personnel-import-running" role="status">
          <strong>{importJob?.filename || 'Файл импорта'}</strong>
          <span>
            {importJob?.progress?.rows_total
              ? `${importJob.progress.rows_processed} из ${importJob.progress.rows_total} · ${Math.min(
                  100,
                  Math.round(
                    (importJob.progress.rows_processed / importJob.progress.rows_total) * 100,
                  ),
                )}%`
              : 'Проверяем файл…'}
          </span>
          <progress
            aria-label="Прогресс импорта"
            value={
              importJob?.progress?.rows_total
                ? Math.round(
                    (importJob.progress.rows_processed / importJob.progress.rows_total) * 100,
                  )
                : 0
            }
            max={100}
          />
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            data-testid="personnel-import-running-open"
            onClick={() => setImportOpen(true)}
          >
            Открыть окно
          </button>
          <button
            type="button"
            className="btn btn--outline btn--compact"
            data-testid="personnel-import-running-cancel"
            onClick={cancelImport}
            disabled={importBusy}
          >
            Отменить
          </button>
        </div>
      )}
      {extension?.active ? (
        extension.content({ onPerson, onList })
      ) : (
        <>
          {view === 'list' && (
            <div className={f.hero}>
              <div>
                <h2>Сотрудники</h2>
                <p>Люди, проживание и вахты — всё под рукой.</p>
                <div className={f.stats}>
                  {!finished && (
                    <span>
                      <b>{total}</b> В списке
                    </span>
                  )}
                  <span>
                    <i aria-hidden="true" />
                    <b>{listSummary('current')}</b> Проживает
                  </span>
                  <span>
                    <PersonnelBlockIcon name="ending" />
                    <b>{listSummary('ending')}</b> Завершают вахту
                  </span>
                </div>
              </div>
              <div className={f.heroArt} aria-hidden="true">
                <img src={resident} alt="" />
                <img src={personnel} alt="" />
                <img src={manager} alt="" />
              </div>
            </div>
          )}
          <div className={`${s.toolbar} ${w.toolbar}`}>
            <div className={s.actions}>
              <label>
                Общежитие
                <select
                  aria-label="Общежитие на странице"
                  value={dormitoryFilter ?? 'all'}
                  onChange={(event) => {
                    setDormitory(event.target.value === 'all' ? null : Number(event.target.value));
                    setScope([]);
                  }}
                >
                  <option value="all">Все общежития</option>
                  {data.dormitories
                    .filter((dorm) => view === 'workspace' || !dorm.is_archived)
                    .map((dorm) => (
                      <option key={dorm.id} value={dorm.id}>
                        {dorm.name}
                        {dorm.is_archived ? ' · архив' : ''}
                      </option>
                    ))}
                </select>
              </label>
              {view !== 'planning' && (
                <DormitoryPeriod
                  mode="range"
                  label="Период персонала"
                  range={period}
                  resetRange={monthPeriod}
                  limitToYear={false}
                  onChange={changePeriod}
                />
              )}
            </div>
            {view === 'workspace' ? (
              canEdit ? (
                <button
                  type="button"
                  className={`btn btn--compact ${configuring ? 'btn--primary' : 'btn--outline'}`}
                  aria-pressed={configuring}
                  onClick={() => setConfiguring((value) => !value)}
                >
                  <PersonnelBlockIcon name="settings" />
                  {configuring ? 'Завершить настройку' : 'Настроить поверхность'}
                </button>
              ) : null
            ) : view !== 'planning' ? (
              <span className={s.hint}>Нажмите на имя, чтобы открыть карточку</span>
            ) : null}
          </div>
          {error && (
            <p role="alert" className={s.error}>
              {error} <button onClick={() => setAttempt((n) => n + 1)}>Обновить данные</button>
            </p>
          )}
          {!data.dormitories.length && view !== 'planning' && (
            <p className={s.notice}>
              Сначала <Link to="/cabinet/dormitories">создайте общежитие</Link>, затем добавьте
              сотрудника в его таблицу.
            </p>
          )}
          {view === 'workspace' && (
            <div className={view === 'workspace' ? w.metrics : s.metrics}>
              {(
                [
                  ['current', 'Проживают сейчас'],
                  ['ending', 'Окончания вахт за период'],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  className={view === 'workspace' ? `link-button ${w.summaryLink}` : undefined}
                  onClick={() =>
                    onList({ ...criteria, filter: id, query: '', scope: [], column_filters: [] })
                  }
                >
                  {view === 'workspace' &&
                    (id === 'current' ? (
                      <i aria-hidden="true" />
                    ) : (
                      <PersonnelBlockIcon name="ending" />
                    ))}
                  <strong>{summary(id)}</strong>
                  <span>{label}</span>
                </button>
              ))}
              {view === 'workspace' && (
                <span className={w.blockCount}>{blocks.length} / 20 блоков</span>
              )}
            </div>
          )}
          {view === 'workspace' && (
            <>
              <div className={w.grid}>
                {blocks.map((block, index) => (
                  <PersonnelWorkspaceBlock
                    key={block.id}
                    block={block}
                    data={data}
                    preview={data.block_previews?.find((item) => item.id === block.id)}
                    dormitory={dormitory}
                    configuring={canEdit && configuring}
                    busy={busy}
                    first={index === 0}
                    last={index === blocks.length - 1}
                    onPerson={onPerson}
                    onList={onList}
                    onPlanning={canEdit ? () => setView('planning') : undefined}
                    onEdit={canEdit ? () => setBlockEditor(block) : undefined}
                    onMove={(direction) => {
                      const next = [...blocks];
                      [next[index], next[index + direction]] = [
                        next[index + direction],
                        next[index],
                      ];
                      void savePreferences({ blocks: next }).catch(() => {});
                    }}
                    onRemove={() =>
                      void savePreferences({
                        blocks: blocks.filter((item) => item.id !== block.id),
                      }).catch(() => {})
                    }
                  />
                ))}
              </div>
              {canEdit && (
                <button
                  type="button"
                  className={`btn btn--outline btn--compact ${w.addCard}`}
                  disabled={blocks.length >= 20 || busy}
                  onClick={() => setBlockEditor('new')}
                >
                  <PersonnelBlockIcon name="plus" />
                  <span>
                    <strong>
                      {blocks.length >= 20 ? 'Добавлено 20 блоков' : 'Добавить свой блок'}
                    </strong>
                    <small>Список, контакты или отдельное общежитие</small>
                  </span>
                  <img src={plant} alt="" />
                </button>
              )}
              {canEdit && configuring && (
                <div className={s.toolbar}>
                  <span className={s.hint}>
                    До 20 блоков. Расположение и содержимое сохраняются в вашем аккаунте.
                  </span>
                  <button
                    disabled={busy}
                    className="btn btn--outline btn--compact"
                    onClick={() => void savePreferences({ blocks: defaultBlocks }).catch(() => {})}
                  >
                    Вернуть стандартные блоки
                  </button>
                </div>
              )}
            </>
          )}
          {view === 'planning' && canEdit && (
            <ArrivalPlanningBoard
              data={data}
              dormitory={dormitory}
              mutate={mutate}
              currentManager={user?.full_name}
            />
          )}
          {view === 'list' && (
            <section className={`${s.board} ${f.employeeBoard}`} data-testid="personnel-list">
              <div className={s.saved}>
                <span className={s.eyebrow}>МОИ СПИСКИ</span>
                {data.preferences.lists.map((list) => (
                  <span key={list.id}>
                    <button onClick={() => onList(list)}>{list.name}</button>
                    {canEdit && (
                      <button
                        disabled={busy}
                        aria-label={`Убрать сохранённый список «${list.name}»`}
                        onClick={() =>
                          void savePreferences({
                            lists: data.preferences.lists.filter((item) => item.id !== list.id),
                          }).catch(() => {})
                        }
                      >
                        ×
                      </button>
                    )}
                  </span>
                ))}
                {canEdit && !finished && (
                  <button
                    disabled={busy || data.preferences.lists.length >= 50}
                    onClick={() => setSavingList(true)}
                  >
                    + Сохранить текущий список
                  </button>
                )}
              </div>
              <div className={s.toolbar}>
                <div>
                  <h2>{finished ? 'Закончили вахту' : `${names[filter]} · ${total}`}</h2>
                  <p className={s.hint}>
                    {finished
                      ? 'Подтверждённые выселения за выбранный период.'
                      : 'Карточка связывает вахты и перемещения одного человека.'}
                  </p>
                </div>
                <input
                  aria-label="Поиск сотрудника"
                  placeholder="Имя, табельный номер, телефон"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
              </div>
              <div className={s.chips}>
                {(['all', 'current', 'ending', 'finished'] as const).map((id) => {
                  // Доступное имя повторяет видимый текст: у «Все сотрудники» в нём
                  // есть счётчик, иначе axe ругается label-content-name-mismatch.
                  const text =
                    id === 'finished'
                      ? 'Закончили вахту'
                      : id === 'all'
                        ? `${names[id]} · ${listSummary(id) ?? 0}`
                        : names[id];
                  return (
                    <button
                      key={id}
                      aria-pressed={listMode === id}
                      data-testid={
                        id === 'finished' ? 'personnel-filter-finished' : `personnel-filter-${id}`
                      }
                      aria-label={text}
                      onClick={() => setFilter(id)}
                    >
                      {text}
                    </button>
                  );
                })}
              </div>
              {finished ? (
                <FinishedShifts
                  key={JSON.stringify([dormitoryFilter, period.from, period.to, debouncedQuery])}
                  data={data}
                  dormitory={dormitoryFilter}
                  period={period}
                  query={debouncedQuery}
                  revision={revision}
                />
              ) : (
                <>
                  {scope.length > 0 && (
                    <p className={s.hint}>
                      Общежития списка: {scope.map((id) => dormName(data, id)).join(' · ')}{' '}
                      <button className={s.linkButton} onClick={() => setScope([])}>
                        Сбросить ограничение
                      </button>
                    </p>
                  )}
                  <EmployeeListFilters
                    data={listData}
                    criteria={shownCriteria}
                    fields={listFields}
                    onChange={setColumnFilters}
                  />
                  <div className={s.bulk}>
                    <strong>
                      {selectedRows.length ? `Выбрано: ${selectedRows.length}` : `Список: ${total}`}
                    </strong>
                    <button
                      type="button"
                      className={s.primary}
                      disabled={!selectedRows.length}
                      onClick={() => setSelectedList(selectedRows.map((person) => person.id))}
                    >
                      Список выбранных{selectedRows.length ? ` (${selectedRows.length})` : ''}
                    </button>
                    {selectedRows.length > 0 && (
                      <button onClick={() => setSelected([])}>Снять выбор</button>
                    )}
                    {selectedRows.length > 0 && (
                      <span className={listStyles.selectionHint}>
                        В текущей выборке: {selectedInRows.length} из {selectedRows.length}{' '}
                        выбранных. Выбор сохраняется при смене фильтров.
                      </span>
                    )}
                  </div>
                  {view === 'list' && list.loading && !list.result && (
                    <p role="status" className={s.hint}>
                      Загружаем сотрудников…
                    </p>
                  )}
                  {view === 'list' && list.error && (
                    <p role="alert" className={s.error}>
                      {list.error}{' '}
                      <button type="button" onClick={list.reload}>
                        Повторить
                      </button>
                    </p>
                  )}
                  {view === 'list' &&
                    !list.loading &&
                    !list.error &&
                    list.result &&
                    total === 0 && (
                      <p className={s.empty} data-testid="personnel-list-empty">
                        По этим условиям сотрудников нет. Измените фильтры или строку поиска.
                      </p>
                    )}
                  <PersonnelEmployeeFocus
                    people={visible}
                    rows={rows}
                    selected={selected}
                    onSelection={setSelected}
                    data={data}
                    criteria={criteria}
                    fields={extraFields}
                    columns={
                      columnIds == null
                        ? undefined
                        : employeeDisplayColumns(availableFields, columnIds)
                    }
                    onPerson={onPerson}
                    pagination={
                      <nav
                        className={`${s.pagination} ${s.listPagination}`}
                        aria-label="Страницы списка сотрудников"
                        data-testid="personnel-pagination"
                      >
                        <span>
                          {total ? shownPage * PAGE_SIZE + 1 : 0}–
                          {Math.min(total, (shownPage + 1) * PAGE_SIZE)} из {total}
                        </span>
                        <button
                          type="button"
                          disabled={shownPage === 0}
                          onClick={() => setPage(shownPage - 1)}
                        >
                          Назад
                        </button>
                        <button
                          type="button"
                          disabled={shownPage >= pages - 1}
                          onClick={() => setPage(shownPage + 1)}
                        >
                          Далее
                        </button>
                      </nav>
                    }
                  />
                </>
              )}
            </section>
          )}
          <div className={s.footer}>
            <span>Сведения из таблиц общежитий · {dateLabel(data.today, true)}</span>
            <span>
              {busy
                ? 'Сохраняем изменения…'
                : 'Настройки рабочей поверхности сохраняются в аккаунте'}
            </span>
          </div>
        </>
      )}
      {selectedList !== null && (
        <SelectedEmployeesDialog
          people={directorySelection(selectedList)}
          data={listData}
          criteria={fullCriteria}
          fields={previewFields}
          onPerson={onPerson}
          onClose={() => setSelectedList(null)}
        />
      )}
      {employee && (
        <PersonnelProfile
          key={employee.id}
          employee={employee}
          data={data}
          tab={profileTab}
          onClose={closeProfile}
          mutate={mutate}
          onReload={() => setAttempt((n) => n + 1)}
          onCardFieldChoice={(field, value) => {
            // Обновлённая карточка может уйти со страницы после пересчёта фильтра.
            const current = cards.current.get(employee.id) ?? employee;
            cards.current.set(employee.id, { ...current, [field]: value });
          }}
        />
      )}
      {selectedId && !employee && (
        <EmployeeProfileDialog employeeId={selectedId} onClose={closeProfile} />
      )}
      {canEdit && settingsOpen && (
        <PersonnelSettingsDialog
          initialPage={
            view === 'list' && !customActive ? 'columns' : extension?.settings ? 'tabs' : 'cards'
          }
          dormitory={dormitory}
          tabs={extension?.settings?.tabs}
          columns={{
            fields: availableFields,
            initial: columnIds ?? ['residence', ...extraFields.map((field) => field.id)],
            onSave: (ids) => savePreferences({ employee_list_columns: ids }),
          }}
          onClose={() => setSettingsOpen(false)}
          onCardsSaved={() => {
            cards.current.clear();
            setAttempt((value) => value + 1);
          }}
        />
      )}
      {canEdit && blockEditor && (
        <BlockDialog
          block={blockEditor === 'new' ? null : blockEditor}
          data={data}
          onClose={() => setBlockEditor(null)}
          onSave={(block) =>
            savePreferences({
              blocks:
                blockEditor === 'new'
                  ? [...blocks, block]
                  : blocks.map((item) => (item.id === block.id ? block : item)),
            })
          }
        />
      )}
      {canEdit && savingList && (
        <SaveListDialog
          criteria={shownCriteria}
          data={data}
          onClose={() => setSavingList(false)}
          onSave={async (list, pin) => {
            if (pin && blocks.length >= 20)
              throw new ApiError(
                422,
                'На поверхности уже 20 блоков. Снимите закрепление или уберите один блок.',
              );
            await savePreferences({
              lists: [...data.preferences.lists, list],
              blocks: pin
                ? [
                    ...blocks,
                    {
                      id: crypto.randomUUID(),
                      kind: 'saved',
                      title: list.name,
                      scope: [],
                      days: list.days,
                      limit: 4,
                      wide: false,
                      saved_list_id: list.id,
                    },
                  ]
                : blocks,
            });
          }}
        />
      )}
      {createOpen && (
        <PersonnelCreateDialog
          onClose={() => setCreateOpen(false)}
          onCreated={() => setAttempt((value) => value + 1)}
          onOpen={(id) => {
            setCreateOpen(false);
            onPerson(id);
          }}
        />
      )}
      {importOpen && (
        <PersonnelImportDialog
          job={importJob}
          busy={importBusy}
          error={importError}
          onUpload={uploadImport}
          onCancel={cancelImport}
          onClose={() => setImportOpen(false)}
          onDownloadTemplate={downloadTemplate}
          onDownloadSkipped={downloadSkipped}
          onOpenCard={(id) => {
            setImportOpen(false);
            onPerson(id);
          }}
        />
      )}
    </section>
  );
}
