import { MEMBER_ACCESS_DISABLED_DETAIL, notifyAccessDisabled } from '../auth/accessDisabled';
import { ACTIVATION_REQUIRED_DETAIL, notifyActivationRequired } from '../auth/activation';
import { notifyTrialExpired } from '../auth/trial';
import type { ExchangePermissions } from '../auth/exchangePermissions';
import type { Entry, Field, Values } from '../crm/cards/model';
import type {
  BuiltinBlockConfig,
  BuiltinMetric,
  CatalogDormitory,
  DashboardBreakdown,
  DashboardLayout,
  DashboardSummaryMetric,
  DashboardSummaryReportMetrics,
  DashboardSummaryReportSource,
  DashboardSummarySeries,
  WidgetConfig,
  WidgetResult,
} from './dashboardBlocks';

/** Текст 403 с рабочих ручек на закрытом кабинете: он же — сигнал «нужен тариф». */
export const TRIAL_EXPIRED_DETAIL =
  'Пробный период закончился. Выберите тариф, чтобы продолжить работу';

/**
 * Заголовок 409 «предел мест исчерпан».
 *
 * Один и тот же отказ у пробного периода (если предел задан) и у тарифа
 * (`max_members` его яруса): текст серверный, а по заголовку отказ по местам
 * отличается от прочих `409` (занятый адрес, занятые слоты подписки). Без
 * заголовка идёт обычный путь ошибки — так и должно быть.
 */
export const MEMBER_LIMIT_HEADER = 'X-Member-Limit';

/** Значение этого заголовка: отказ именно по пределу мест. */
export const MEMBER_LIMIT_HEADER_VALUE = 'seats';

/** Уровень права из каталога: «Просмотр / Изменение». */
export type PermissionLevel = 'none' | 'view' | 'edit';

/** Код системной роли для совместимых типов уведомлений и участников. */
export type OrganizationRole = 'owner' | 'admin' | 'manager' | 'commandant' | 'member';

/** Пункт каталога прав: ключ, подписи уровней и родительская связь. */
export interface PermissionCatalogItem {
  key: string;
  group: string;
  view_label: string | null;
  edit_label: string;
  levels: ('view' | 'edit')[];
  parent: string | null;
}

/** Роль организации с полным словарём уровней по ключам каталога. */
export interface Role {
  id: number;
  name: string;
  description: string | null;
  is_owner: boolean;
  only_own_dormitories: boolean;
  permissions: Record<string, PermissionLevel>;
}

/** Ответ списка ролей: каталог прав и роли организации. */
export interface RoleListResponse {
  catalog: PermissionCatalogItem[];
  roles: Role[];
}

/** Роль для выбора при приглашении и смене роли (владелец не входит). */
export interface RoleOption {
  id: number;
  name: string;
  description: string | null;
}

export interface RoleInput {
  name: string;
  description?: string;
  only_own_dormitories?: boolean;
  permissions: Record<string, PermissionLevel>;
}

export interface RoleUpdateInput {
  name?: string;
  description?: string | null;
  only_own_dormitories?: boolean;
  permissions?: Record<string, PermissionLevel>;
}

export interface UserProfile {
  email: string;
  full_name: string;
  created_at: string;
  /** false — кабинет ещё не активирован по ссылке из письма. */
  is_active: boolean;
  /**
   * Код роли или её название; приходит только из `GET /api/me`.
   * `null` — организации ещё нет.
   */
  role?: string | null;
  /** Название роли с сервера (в том числе созданной владельцем). */
  role_name?: string | null;
  /** Ограничение роли «только свои общежития». */
  only_own_dormitories?: boolean;
  /** Эффективные уровни прав по ключам каталога из GET /api/me. */
  permissions?: ExchangePermissions;
  /**
   * Доступ сотрудника отключён владельцем или администратором организации.
   * Приходит только из `GET /api/me`: экран показывает `access-disabled`.
   */
  is_deactivated?: boolean;
}

/**
 * Состояние пробного периода.
 *
 * `ends_at: null` — пробного периода нет вовсе, а не «он ещё не начался».
 * `locked` — кабинет закрыт: рабочие разделы недоступны. `is_active` — доступ
 * определяет именно пробный период, поэтому только тогда действует
 * `member_limit`.
 *
 * `member_limit: null` — предела нет: пробный период не ограничивает число
 * сотрудников (`TRIAL_MEMBER_LIMIT` на сервере не задан). Число мест экран не
 * придумывает и не держит константой — печатает то, что ответил сервер.
 */
export interface TrialState {
  ends_at: string | null;
  days_left: number;
  is_active: boolean;
  locked: boolean;
  member_limit: number | null;
}

export interface RegisterResult {
  email: string;
  full_name: string;
  created_at: string;
  /** Ушло ли письмо активации: без настроенного SMTP сервер отвечает false. */
  activation_email_sent: boolean;
}

export interface ActivationInfo {
  email: string;
  full_name: string;
  expires_at: string;
  /** Согласия ещё нет: экран активации показывает обязательный чекбокс. */
  consent_required: boolean;
  /** Правила использования ещё не приняты: у них свой, независимый чекбокс. */
  terms_required: boolean;
}

export interface Curator {
  id: number;
  full_name: string;
  email: string;
}

/** Кандидат в кураторы: активный комендант организации. */
export interface CuratorCandidate extends Curator {
  is_active: boolean;
}

export interface Dormitory {
  id: number;
  name: string;
  client_name: string;
  is_archived: boolean;
  /** Курирующий комендант; `null` или отсутствует — не назначен. */
  curator?: Curator | null;
  section_states?: Record<string, 'active' | 'hidden' | 'deleted'>;
  section_parents?: Record<string, string | null>;
  exchange_options?: Record<string, ExchangeOptions>;
  standard_clear_list?: Record<string, boolean>;
  standard_add_row?: Record<string, boolean>;
  period_filters?: Record<string, StandardPeriodFilterView>;
  created_at: string;
}

export interface CreateDormitoryInput {
  name: string;
  client_name: string;
  template_id?: number;
  structure_template_id?: number;
  structure_template_keys?: string[];
  tabs?: { source_id: string }[];
}

export interface Organization {
  id: number;
  /** null — организация ещё не заполнена: сразу после активации оба поля пустые. */
  name: string | null;
  inn: string | null;
  /** Реквизиты из DaData. У индивидуального предпринимателя `kpp` всегда null. */
  kpp: string | null;
  ogrn: string | null;
  address: string | null;
  created_at: string;
}

export interface UpdateOrganizationInput {
  name: string;
  inn: string;
  kpp: string;
  ogrn: string;
  address: string;
}

/** Реквизиты, найденные в DaData по ИНН. Пустое поле приходит как null. */
export interface OrganizationLookupDetails {
  name: string | null;
  kpp: string | null;
  ogrn: string | null;
  address: string | null;
}

/**
 * Результат поиска организации по ИНН.
 *
 * `found: false` — не ошибка запроса: форма остаётся рабочей. `reason`
 * различает «по этому ИНН ничего не найдено», «сервис проверки недоступен» и
 * «ИНН занят другой организацией» (`inn_taken`), чтобы пользователь видел
 * разные тексты.
 */
export interface OrganizationLookup {
  found: boolean;
  reason: 'not_found' | 'unavailable' | 'inn_taken' | null;
  details: OrganizationLookupDetails | null;
}

/**
 * Период списания тарифа: код в базе, «в месяц»/«раз в квартал»/«в год»
 * собирает сервер.
 *
 * Набор общий с решениями магазина улучшений (`SOLUTION_PERIODS` на сервере):
 * `quarter` появился в #99, `half_year` остался ради уже проданного «Стандарта».
 */
export type TariffPeriod = 'month' | 'quarter' | 'half_year' | 'year' | 'once';

/**
 * Строка прайса.
 *
 * `group_code` — код яруса: строки одного яруса с разными сроками делят его, и
 * страница собирает из них переключатель срока. У прежних строк кода нет —
 * тогда ярусом считается само имя, и строка стоит в прайсе одна.
 *
 * `max_members` — предел мест яруса, `null` — без ограничения. `tooltip` —
 * подсказка к плашке, `null` — подсказки нет.
 */
export interface Tariff {
  id: number;
  name: string;
  description: string | null;
  /** Строка, а не число: `Numeric` едет по JSON как «5000.00», копейки терять нельзя. */
  amount: string;
  currency: string;
  period: TariffPeriod;
  /** «За что» именно эти деньги: «за одно место». */
  unit_label: string | null;
  position: number;
  max_members: number | null;
  tooltip: string | null;
  group_code: string | null;
  /** Готовая цена от сервера: «5 000 ₽ за одно место в месяц». */
  price_label: string;
}

/** Оплаченный вперёд период: тариф и день, с которого он действует. */
export interface NextTariff {
  tariff: Tariff;
  /**
   * Момент начала. Равен `ends_at` текущего периода: граница исключающая, в
   * этот момент текущий тариф уже не действует.
   */
  starts_at: string;
}

/**
 * Подписка организации.
 *
 * `tariff: null` — действующего тарифа нет: работал и кончился, либо его ещё не
 * было. `ends_at: null` при непустом `tariff` — бессрочный тариф. `days_left`,
 * `is_expiring` и `next` считает сервер (`app/subscription.py`): клиент не
 * вычитает дни из `ends_at` и не держит вторую копию правила «за 14 дней
 * предупредить».
 *
 * **Предел мест едет готовым.** `member_limit` — сколько сотрудников допускает
 * действующая подписка: `max_members` тарифа плюс `extra_seats` докупленных
 * мест; `null` — предела нет (безлимитный ярус или нет действующего тарифа).
 * Экран не складывает эти числа сам, а `extra_seats` рядом нужен только для
 * разбивки «сколько по тарифу + сколько докуплено».
 */
export interface OrganizationTariff {
  tariff: Tariff | null;
  ends_at: string | null;
  days_left: number;
  is_expiring: boolean;
  next: NextTariff | null;
  /** Предел мест по подписке: `max_members` тарифа плюс докупленные места. */
  member_limit: number | null;
  /** Сколько мест докуплено сверх тарифа; `0` — не докупали. */
  extra_seats: number;
}

/**
 * Ступень скидки за дополнительные места.
 *
 * `from` и `to` — границы включительно: `{ from: 10, to: 19 }` — места с
 * десятого по девятнадцатое. `unit_amount` — готовая цена одного места на этой
 * ступени: скидка действует на весь набор, и экран показывает число сервера,
 * а не выводит процент сам.
 */
export interface ExtraSeatBand {
  from: number;
  to: number;
  discount_percent: number;
  /** Строка, а не число: `Numeric` едет по JSON как «1350.00». */
  unit_amount: string;
}

/**
 * Параметры докупки мест (`GET /api/tariffs/extra-seats`).
 *
 * `max_quantity` — потолок одной покупки; у последней ступени `to` равен ему.
 * `404` ручки означает, что строки каталога нет или она скрыта: дополнительные
 * сотрудники не продаются.
 */
export interface ExtraSeats {
  /** Цена места без скидки из строки каталога. */
  base_amount: string;
  currency: string;
  max_quantity: number;
  bands: ExtraSeatBand[];
}

/** Решение магазина улучшений: отдельный продаваемый предмет.
 *
 * `code` — машинное имя решения (`push_notifications`): по нему кабинет
 * решает, показывать ли пункт меню и страницу платной функции. `price_label`
 * собирает сервер: «500 ₽ разово».
 *
 * **Своего срока у решения нет** (#195): право действует, пока у организации
 * есть действующий тариф, поэтому `period` в ответе всегда `once`, а сроком
 * карточка показывает не право, а тариф (`expires_at`).
 */
export interface Solution {
  id: number;
  code: string;
  name: string;
  description: string | null;
  /** Строка, а не число: `Numeric` едет по JSON как «500.00». */
  amount: string;
  currency: string;
  /**
   * Всегда `once`: цена разовая, а срок даёт не строка каталога, а тариф
   * организации. Поле остаётся в ответе, чтобы клиент видел объявленный набор.
   */
  period: TariffPeriod;
  /** Готовая цена от сервера: «500 ₽ разово». */
  price_label: string;
  /** Куплено ли решение и действует ли тариф организации **сейчас**. */
  is_owned: boolean;
  /**
   * Конец действующего тарифа организации, а не срок права: `null` у
   * бессрочного тарифа и у некупленного решения. Дату форматирует клиент.
   */
  expires_at: string | null;
}

/** Каталог решений целиком: обёртка оставляет место новым полям ответа. */
export interface SolutionsResponse {
  items: Solution[];
}

/** Статус счёта. Подпись для человека приходит отдельным полем `status_label`. */
export type InvoiceStatus = 'new' | 'paid' | 'closed' | 'cancelled';

/** Статусы, в которые счёт переводится из кабинета: `new` ставится покупкой. */
export type UpdatableInvoiceStatus = 'paid' | 'closed' | 'cancelled';

/**
 * Позиция счёта: что куплено, сколько и за какую сумму.
 *
 * У покупки «тариф + места» позиций две, и `amount` счёта — их сумма. Деньги
 * приходят готовыми: `unit_amount × quantity` сходится до копейки, а скидку
 * ступени клиент не выводит — её считает сервер (`app/seats.py`).
 *
 * `quantity` заполнено только у позиции мест; у тарифа и решения `null` —
 * количество там неприменимо, а не «одно».
 */
export interface InvoiceItem {
  kind: 'tariff' | 'solution' | 'seats';
  /** Название предмета: имя тарифа или решения; у мест его нет. */
  name: string | null;
  period: string | null;
  quantity: number | null;
  /** Цена одного места со скидкой ступени; `null` у тарифа и решения. */
  unit_amount: string | null;
  /** Сумма позиции строкой (`Numeric` едет по JSON как «67500.00»). */
  amount: string;
}

/**
 * Счёт организации.
 *
 * Реквизиты покупателя и предмет приходят снимком: это то, что попало в счёт в
 * момент покупки, и оно не меняется вслед за карточкой организации или прайсом.
 * `amount_label` и `status_label` собирает сервер — кабинет их не пересчитывает.
 *
 * `items` — состав счёта: одна позиция у счёта за один предмет и две у счёта за
 * «тариф + места». Сумма позиций равна `amount`, поэтому итог экран берёт у
 * сервера, а не складывает сам.
 */
export interface Invoice {
  id: number;
  number: string;
  status: InvoiceStatus;
  status_label: string;
  /** Вид предмета: тариф, решение магазина улучшений или докупленные места. */
  item_kind: 'tariff' | 'solution' | 'seats';
  /**
   * Сколько мест докуплено. `null` у тарифа и решения — количество там
   * неприменимо, а не «одно»; у счёта за места это число от 1 до 100.
   */
  quantity: number | null;
  /** Строка, а не число: `Numeric` едет по JSON как «10000.00». */
  amount: string;
  currency: string;
  /** Готовая подпись суммы: «10 000 ₽ в месяц». */
  amount_label: string;
  /** Название предмета счёта: тарифа или решения. */
  tariff_name: string | null;
  tariff_period: string | null;
  buyer_name: string | null;
  buyer_inn: string | null;
  buyer_kpp: string | null;
  buyer_ogrn: string | null;
  buyer_address: string | null;
  /** Акт появился после оплаты: по нему экран показывает ссылку на файл. */
  has_act: boolean;
  /** Право менять статус: правило ролей живёт на сервере, экран его не повторяет. */
  can_manage: boolean;
  paid_at: string | null;
  created_at: string;
  /** Состав счёта; у счёта «тариф + места» здесь две позиции. */
  items: InvoiceItem[];
}

/**
 * Предмет покупки: тариф (один или вместе с местами), решение магазина
 * улучшений или докупка мест к живому тарифу.
 *
 * Сервер отвечает `422`, если не выбран ни один предмет или решение смешано с
 * другими, поэтому тип-объединение, а не набор необязательных полей.
 *
 * Тариф требует явной отметки оферты: без `offer_accepted: true` сервер счёт не
 * выставляет и отвечает `422` с текстом под чекбоксом. Для решения магазина
 * улучшений отметки нет — его покупка идёт без окна подтверждения.
 *
 * `seats` — дополнительные сотрудники сверх тарифа: передаётся только
 * количество (1…100), сумму `цена места × N` со скидкой ступени считает сервер
 * (`app/seats.py`), поэтому денег в теле нет. Вместе с `tariff_id` места дают
 * один счёт из двух позиций.
 */
export type CreateInvoiceInput =
  | { tariff_id: number; seats?: number; offer_accepted: true }
  | { solution_id: number }
  | { seats: number };

export interface UpdateInvoiceStatusInput {
  status: UpdatableInvoiceStatus;
}

/** Строка списка документов: подвал и оглавление обходятся без текста. */
export interface DocumentSummary {
  code: string;
  title: string;
}

/** Публичный документ целиком. `body` — plain text, абзацы разделены пустой строкой. */
export interface Document extends DocumentSummary {
  body: string;
  updated_at: string;
}

/**
 * Состояние подключения Telegram.
 *
 * `bot_username` приходит с сервера: фронт имени бота не знает и в ссылку его
 * не подставляет. Подписки на события карточка не читает: единственный механизм
 * подписки — конструктор персональных правил.
 */
export interface TelegramStatus {
  connected: boolean;
  username: string | null;
  bot_username: string;
}

/** Код привязки и готовая ссылка на бота. Код одноразовый и живёт 15 минут. */
export interface TelegramConnectResult {
  code: string;
  deep_link: string;
  expires_at: string;
}

/** Состояние подписки на браузерные пуши. */
export interface PushStatus {
  subscribed: boolean;
}

/** Тело запроса подписки на браузерные пуши: endpoint и ключи из PushManager. */
export interface PushSubscriptionRequest {
  endpoint: string;
  p256dh: string;
  auth: string;
}

/** Ответ подписки на браузерные пуши. */
export interface PushSubscriptionResponse {
  subscribed: boolean;
}

/** Ответ на отправку тестового пуш-уведомления. */
export interface PushTestResponse {
  queued: boolean;
}

/** Активный сотрудник организации для выбора в матрице push-событий. */
export interface PushEmployee {
  user_id: number;
  full_name: string;
  email: string;
  role: OrganizationRole;
  is_subscribed: boolean;
}

/** Событие фиксированного каталога push-уведомлений. */
export interface PushEventCatalogItem {
  code: string;
  title: string;
  description: string;
  roles: string[];
}

/** Одно событие в настройках сотрудника. */
export interface PushEventSetting {
  event_code: string;
  title: string;
  description: string;
  is_enabled: boolean;
  notify_time: string;
}

/** Матрица событий выбранного сотрудника. */
export interface PushEmployeeSettings {
  employee_id: number;
  full_name: string;
  role: OrganizationRole;
  is_subscribed: boolean;
  events: PushEventSetting[];
}

/** Тело сохранения настройки события. */
export interface PushEventSettingInput {
  is_enabled: boolean;
  notify_time: string;
}

/** Сохранённая настройка события. */
export interface PushEventSettingResponse {
  event_code: string;
  is_enabled: boolean;
  notify_time: string;
}

/**
 * Оператор условия правила.
 *
 * Словарь повторяет `app/notification_rules.py::OPERATORS_BY_KIND`: набор
 * допустимых операторов зависит от типа столбца, и его присылает каталог —
 * клиент операторы не выдумывает.
 */
export type RuleOperator = 'equals' | 'not_equals' | 'greater' | 'less' | 'not_empty' | 'is_empty';

/** Типы столбцов, по которым можно построить условие: `action` и `hostel` не годятся. */
export type RuleColumnKind = 'text' | 'number' | 'date' | 'checkbox' | 'select';

/**
 * Условие правила.
 *
 * `value` уже приведено к типу столбца: число — строкой, дата — ISO-строкой,
 * чекбокс — `bool`; у «заполнено/не заполнено» значения нет (`null`). У столбца
 * вида `select` значение — идентификатор варианта списка, а не подпись.
 */
export interface NotificationRuleCondition {
  column_id: number;
  operator: RuleOperator;
  value: string | boolean | number | null;
}

/**
 * Правило уведомлений: что человек назвал событием, к какой таблице оно
 * относится и при каких условиях по столбцам срабатывает.
 *
 * `table_title` — человеческое название таблицы для чтения (`table_key` нужен
 * запросам). `broken` — правило ссылается на удалённый столбец или таблицу:
 * оно молчит, но остаётся в списке и удаляется.
 */
export interface NotificationRule {
  id: number;
  name: string;
  table_key: TableKey;
  table_title: string;
  is_enabled: boolean;
  conditions: NotificationRuleCondition[];
  broken: boolean;
}

/**
 * Тело `POST`/`PUT` правила. `dormitory_id` в теле нет: общежитие берётся из
 * пути, иначе ручку можно было бы перевести в чужое общежитие телом запроса.
 */
export interface NotificationRuleInput {
  name: string;
  table_key: TableKey;
  is_enabled: boolean;
  conditions: NotificationRuleCondition[];
}

/** Столбец каталога и операторы, которые к нему подходят. */
export interface NotificationRuleCatalogColumn {
  id: number;
  name: string;
  kind: RuleColumnKind;
  operators: RuleOperator[];
}

/** Таблица каталога: встроенный раздел или пользовательская вкладка. */
export interface NotificationRuleCatalogTable {
  key: TableKey;
  title: string;
  columns: NotificationRuleCatalogColumn[];
}

/** Каталог конструктора: таблицы только этого общежития. */
export interface NotificationRuleCatalog {
  tables: NotificationRuleCatalogTable[];
}

/**
 * Ответ предпросмотра: ровно текст сообщения Telegram и число подходящих строк.
 *
 * `text` — название правила, когда под правило подходит хотя бы одна строка, и
 * `null`, когда не подходит ни одна. Клиент показывает `text` как есть и никогда
 * не склеивает сообщение сам.
 */
export interface NotificationRulePreview {
  text: string | null;
  matched: number;
}

export interface OrganizationMember {
  /** Идентификатор строки членства, а не пользователя. */
  id: number;
  email: string;
  full_name: string;
  /** Идентификатор роли организации; `null` только у битых старых строк. */
  role_id: number | null;
  /** Название роли для показа в списке. */
  role_name: string;
  /** Код системной роли или название пользовательской; `owner` у владельца. */
  role: string;
  /** false — приглашение отправлено, пароль по ссылке ещё не задан. */
  is_active: boolean;
  /** true — доступ к кабинету отключён; членство, роль и данные сохранены. */
  is_deactivated: boolean;
  /** Момент отключения доступа; `null` — доступ открыт. */
  deactivated_at: string | null;
  created_at: string;
}

export interface InviteMemberInput {
  email: string;
  full_name: string;
  role_id: number;
}

export interface ReportTemplate {
  id: number;
  name: string;
  row_count: number;
  created_at: string;
}

export interface ReportTemplateDetail extends ReportTemplate {
  rows: {
    name: string;
    position: number;
    formula: string | null;
    display_percent?: boolean;
    linked?: boolean;
  }[];
}

export interface ReportRow {
  link?: ReportLink | null;
  id: number;
  name: string;
  metric_key?: BuiltinMetric | null;
  metric_block_name?: string | null;
  position: number;
  formula: string | null;
  display_percent?: boolean;
  percent_dates?: string[];
  values: Record<string, string>;
  errors: Record<string, string>;
}

export interface DormitoryReport {
  from_date: string;
  to_date: string;
  rows: ReportRow[];
}

export type PlaceField = 'residents_m' | 'residents_f' | 'paid_m' | 'paid_f';

export interface StayDateSource {
  table_key: TableKey;
  column_id: number;
}

export interface HostelTableLink extends ReportTableLink {
  count_mode?: 'daily' | 'snapshot' | 'stay';
  scope?: 'dormitory' | 'hostel';
  stay_start?: StayDateSource | null;
  stay_end?: StayDateSource | null;
}

export type HostelLink =
  | HostelTableLink
  | ArrivalPlanReportLink
  | { table_key: 'resident_occupancy'; gender: 'М' | 'Ж' | 'all' }
  | { table_key: 'report'; row_id: number };

export interface HostelRow {
  key: string;
  name: string;
  formula: string | null;
  display_percent?: boolean;
  link: HostelLink | null;
  archived: boolean;
}

export interface HostelSettings {
  defaults: HostelRow[];
  hostels: { id: number; name: string; version: number; rows: HostelRow[]; until: string | null }[];
  removed_hostels?: { id: number; name: string; version: number; removed_from_month: string }[];
  templates: { id: number; name: string }[];
}

export interface HostelPlaces {
  months: {
    month: string;
    days: string[];
    hostels: {
      id: number;
      name: string;
      values: Record<string, Record<string, number | string>>;
      rows?: HostelRow[];
      errors?: Record<string, Record<string, string>>;
      percent_rows?: string[];
    }[];
  }[];
}

/** Разбор файла импорта: `failed` приходит с ответом 422 и полным списком ошибок. */
export type PlacesImportStatus = 'ready' | 'failed';

export interface PlacesImportIssue {
  row: number | null;
  column: string | null;
  message: string;
}

export interface PlacesImportCounts {
  hostels: number;
  cells: number;
  /** Сколько сохранённых значений исчезнет: полная замена месяца. */
  deleted: number;
}

export interface PlacesImportRow {
  row: number;
  hostel: string;
  field: PlaceField;
  /** Значения по дням месяца с ключом `ГГГГ-ММ-ДД`; пустые в файл не попадают. */
  values: Record<string, number>;
}

export interface PlacesImportResult {
  import_id: number;
  status: PlacesImportStatus;
  months: string[];
  counts: PlacesImportCounts;
  rows: PlacesImportRow[];
  errors: PlacesImportIssue[];
  warnings: PlacesImportIssue[];
}

export interface PlacesImportApplied {
  import_id: number;
  month: string;
  hostels: number;
  cells: number;
}

/**
 * Предельный размер файла импорта. Тот же лимит стоит в nginx
 * (`client_max_body_size 20m`) и в API: проверять его до отправки дешевле.
 */
export const PLACES_IMPORT_MAX_BYTES = 20 * 1024 * 1024;

export interface Resident {
  arrival_source?: {
    plan_id: string;
    person_id: string;
    date: string;
    dormitory_id: number;
  } | null;
  employee_id?: string | null;
  custom_values?: Record<string, CellValue>;
  id: number;
  gender: string | null;
  personnel_number: string | null;
  full_name: string | null;
  hostel_id: number | null;
  hostel_name: string | null;
  shift_start: string | null;
  shift_count: number | null;
  shift_end: string | null;
  phone: string | null;
  medical_book: 'Есть' | 'Нет' | 'Делается' | null;
  notes: string | null;
}

export interface ResidentsResponse {
  residents: Resident[];
  hostels: { id: number; name: string }[];
}

export type ResidentHistoryRow = Pick<
  Resident,
  'id' | 'full_name' | 'personnel_number' | 'hostel_name'
>;

export interface ResidentHistoryPage extends TablePage<ResidentHistoryRow> {
  since: string;
  availability: 'available' | 'before_history' | 'future';
}

export type ResidentField = keyof Omit<
  Resident,
  'id' | 'hostel_name' | 'custom_values' | 'employee_id' | 'arrival_source'
>;

export interface ResidentTransferPreview {
  target_dormitory_id: number;
  matched_columns: string[];
  warnings: { column: string; reason: string }[];
  empty_columns: string[];
  preview_token: string;
  column_choices?: TransferColumnChoice[];
  outflow: ResidentOutflowPreview;
}

export interface ResidentOutflowPreview {
  matched_columns: string[];
  warnings: { column: string; reason: string }[];
  empty_columns: string[];
  departure_date: string | null;
  payments_to_delete: Record<PaymentKind, number>;
  preview_token: string;
  fields: OutflowFields;
  column_choices?: TransferColumnChoice[];
}

export interface OutflowFields {
  reason_column: TableColumn | null;
  departure_column: TableColumn | null;
  reasons: { value: string; label: string }[];
}

export interface InflowRow {
  employee_id?: string | null;
  custom_values?: Record<string, CellValue>;
  id: number;
  settlement_date: string | null;
  personnel_number: string | null;
  full_name: string | null;
  citizenship: string | null;
  notes: string | null;
  shift_count: number | null;
  processed_as?: 'residents' | 'outflow' | null;
  processed_row_id?: number | null;
  processed_at?: string | null;
  moved_to_outflow?: boolean;
}

export type InflowField = keyof Omit<
  InflowRow,
  | 'id'
  | 'custom_values'
  | 'employee_id'
  | 'processed_as'
  | 'processed_row_id'
  | 'processed_at'
  | 'moved_to_outflow'
>;

export type InflowAction = 'settle' | 'outflow';
export interface InflowEntryForm {
  columns: TableColumn[];
  identity_columns?: Partial<Record<'full_name' | 'phone', number>>;
  hostels: { id: number; name: string }[];
  month: string;
  schema_token: string;
}
export interface InflowActionPreview {
  destination: 'residents' | 'outflow';
  preview_token: string;
  matched_columns: string[];
  warnings: { column: string; reason: string }[];
  empty_columns: string[];
  fields: OutflowFields | null;
  departure_date: string | null;
  settlement_date?: string | null;
  transfer_departure_date?: string | null;
  can_correct_transfer_departure?: boolean;
  transfer_hostel_id?: number | null;
  transfer_hostels?: {
    id: number;
    name: string;
    active_from_month: string;
    active_until_month: string | null;
  }[];
  column_choices?: TransferColumnChoice[];
}
export interface InflowActionResponse {
  inflow: InflowRow;
  destination: 'residents' | 'outflow';
  row_id: number;
}

export interface SettlementCancellationPreview {
  preview_token: string;
  deletes: {
    dormitory_name: string;
    table: 'residents' | 'outflow' | 'advance' | 'settlement';
    count: number;
  }[];
}

export interface OutflowRow {
  employee_id?: string | null;
  evicted_at?: string | null;
  is_transfer_departure?: boolean;
  custom_values?: Record<string, CellValue>;
  id: number;
  departure_date: string | null;
  personnel_number: string | null;
  full_name: string | null;
  shift_start: string | null;
  reason: string | null;
  notes: string | null;
  additional_info: string | null;
}

export type OutflowField = keyof Omit<
  OutflowRow,
  'id' | 'custom_values' | 'employee_id' | 'evicted_at' | 'is_transfer_departure'
>;

export type PaymentKind = 'advance' | 'settlement';

export interface PaymentRow {
  custom_values?: Record<string, CellValue>;
  id: number;
  personnel_number: string | null;
  full_name: string | null;
  advance_amount: string | null;
  settlement_date: string | null;
}

export type PaymentField = keyof Omit<PaymentRow, 'id' | 'custom_values'>;

export interface ResidentPaymentResult {
  payment: PaymentRow;
  created: boolean;
  copied_columns: string[];
  skipped_columns: string[];
}

export type TransferTable = 'residents' | 'inflow' | 'outflow' | PaymentKind;

export interface TransferColumnRoute {
  source: TransferTable;
  target: TransferTable;
  targetDormitoryId?: number;
}

interface TransferColumnOption {
  id: number;
  name: string;
}

export interface TransferColumnChoice {
  source: TransferColumnOption;
  targets: TransferColumnOption[];
  target_id: number | null;
}

export interface PaymentColumnsRequired {
  column_choices: TransferColumnChoice[];
  can_continue: boolean;
}

function transferColumnPath(id: string, route: TransferColumnRoute): string {
  const query = new URLSearchParams({ source: route.source, target: route.target });
  if (route.targetDormitoryId) query.set('target_dormitory_id', String(route.targetDormitoryId));
  return `/dormitories/${encodeURIComponent(id)}/settings/transfer-columns?${query}`;
}

export interface DailyReportReadiness {
  report_date: string;
  is_ready: boolean;
  confirmed_at: string | null;
  confirmed_by: string | null;
}

export interface DashboardResponse {
  layout?: DashboardLayout;
  widgets?: WidgetResult[];
  report_date?: string;
  snapshot_date: string | null;
  percent_metrics?: BuiltinMetric[];
  chart_percent_metrics?: BuiltinMetric[];
  summary_metrics?: Partial<Record<DashboardSummaryMetric, DashboardSummarySeries>>;
  summary_report_metrics?: DashboardSummaryReportMetrics;
  totals: { attendance: number | null; residents: number | null };
  dormitories: {
    id: string;
    name: string;
    is_archived?: boolean;
    residents: number | null;
    attendance: number | null;
    turnover: number | null;
    vacancies: number | null;
    percent_metrics?: BuiltinMetric[];
    report_readiness?: DailyReportReadiness;
  }[];
  clients: { name: string; attendance: number | null; display_percent?: boolean }[];
  daily: {
    date: string;
    attendance: number | null;
    residents: number | null;
    turnover: number | null;
  }[];
}

export class ApiError extends Error {
  readonly status: number;
  /** 409 по пределу мест: сервер помечает его заголовком `X-Member-Limit`. */
  readonly memberLimit: boolean;
  /**
   * Разобранный `detail` ответа, если сервер прислал объект (#339): так создание
   * карточки отдаёт найденного сотрудника рядом с текстом ошибки.
   */
  readonly detail: unknown;

  constructor(status: number, message: string, memberLimit = false, detail: unknown = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.memberLimit = memberLimit;
    this.detail = detail;
  }
}

const pendingWrites = new Map<Promise<unknown>, string>();

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const operation = sendRequest<T>(path, init);
  if (!init.method || init.method === 'GET') return operation;
  pendingWrites.set(operation, path);
  try {
    return await operation;
  } finally {
    pendingWrites.delete(operation);
  }
}

export async function waitForDormitoryWrites(id: string): Promise<void> {
  // Opening the manager blurs cell editors and starts their saves.
  const prefix = `/dormitories/${encodeURIComponent(id)}/`;
  let writes: Promise<unknown>[];
  while (
    (writes = [...pendingWrites]
      .filter(([, path]) => path.startsWith(prefix))
      .map(([promise]) => promise)).length
  ) {
    const results = await Promise.allSettled(writes);
    if (results.some((result) => result.status === 'rejected'))
      throw new ApiError(409, 'Сначала исправьте ошибки сохранения данных.');
  }
  if (document.querySelector('[data-save-state="error"]'))
    throw new ApiError(409, 'Сначала исправьте ошибки сохранения данных.');
}

export function requestBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  return sendRequest<Blob>(path, init, true);
}

async function sendRequest<T>(path: string, init: RequestInit = {}, blob = false): Promise<T> {
  const response = await fetch(`/api${path}`, {
    // Cookie сессии — единственное хранилище токена, поэтому её надо отправлять всегда.
    credentials: 'include',
    ...init,
    headers: {
      ...(init.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init.headers ?? {}),
    },
  });

  if (!response.ok) {
    const failure = await readFailure(response);
    const message = failure.message;
    // 403 на рабочей ручке означает «кабинет не активирован»: экран активации
    // важнее, чем «не удалось загрузить» на конкретной странице.
    if (response.status === 403 && message === ACTIVATION_REQUIRED_DETAIL) {
      notifyActivationRequired();
    }
    // 403 «Доступ отключён»: сотрудника деактивировали — перечитываем профиль.
    if (response.status === 403 && message === MEMBER_ACCESS_DISABLED_DETAIL) {
      notifyAccessDisabled();
    }
    // Второй смысл того же 403 — «пробный период закончился». Обработку
    // активации он не подменяет: тексты у отказов разные.
    if (response.status === 403 && message === TRIAL_EXPIRED_DETAIL) {
      notifyTrialExpired();
    }
    throw new ApiError(
      response.status,
      message,
      response.headers.get(MEMBER_LIMIT_HEADER) === MEMBER_LIMIT_HEADER_VALUE,
      failure.detail,
    );
  }
  if (response.status === 204) {
    return undefined as T;
  }
  if (blob) return (await response.blob()) as T;
  return (await response.json()) as T;
}

/**
 * Текст ошибки для пользователя.
 *
 * У ошибки приложения `detail` — строка («Организация с таким ИНН уже есть»), а у
 * ошибки валидации FastAPI — **список** объектов вида
 * `{type, loc, msg, input}`. Из-за этой разницы раньше любой 422 показывался
 * пользователю как «Запрос не удался (422)» вместо конкретной причины, хотя
 * требование задачи — показывать текст сервера. Поэтому список разбираем:
 * берём `msg` каждого элемента и убираем служебную приставку pydantic.
 */
async function readFailure(response: Response): Promise<{ message: string; detail: unknown }> {
  try {
    const body: unknown = await response.json();
    return { message: errorText(response.status, body), detail: detailOf(body) };
  } catch {
    // Тело не JSON — показываем общий текст ниже.
    return {
      message: `Запрос не удался (${response.status})`,
      detail: null,
    };
  }
}

function detailOf(body: unknown): unknown {
  return body && typeof body === 'object' && 'detail' in body
    ? (body as { detail: unknown }).detail
    : null;
}

/** Текст ошибки по уже разобранному телу ответа. */
function errorText(status: number, body: unknown): string {
  const detail = detailOf(body);
  if (typeof detail === 'string') {
    return detail;
  }
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const message = (detail as { message: unknown }).message;
    if (typeof message === 'string') return message;
  }
  const validation = validationErrorsText(detail);
  if (validation) {
    return validation;
  }
  return `Запрос не удался (${status})`;
}

/** `loc` вида `['body', 'inn']` → «inn»: путь поля в теле запроса. */
function fieldFromLocation(location: unknown): string {
  if (!Array.isArray(location)) return '';
  const parts = location
    .filter((part): part is string | number => typeof part === 'string' || typeof part === 'number')
    .map(String)
    .filter((part) => part !== 'body');
  return parts.length > 0 ? `${parts.join('.')}: ` : '';
}

function validationErrorsText(detail: unknown): string {
  if (!Array.isArray(detail)) return '';
  const messages = detail
    .map((item) => {
      if (!item || typeof item !== 'object') return '';
      const error = item as { loc?: unknown; msg?: unknown };
      if (typeof error.msg !== 'string') return '';
      // pydantic предваряет текст валидатора: «Value error, ИНН должен…».
      const message = error.msg.replace(/^Value error,\s*/i, '').trim();
      if (!message) return '';
      return `${fieldFromLocation(error.loc)}${message}`;
    })
    .filter(Boolean);
  return messages.join('; ');
}

export type BuiltinTableKey =
  'residents' | 'inflow' | 'outflow' | 'advance' | 'settlement' | 'archive';
export type TableKey = BuiltinTableKey | `custom_${number}`;
export type RowDeletionMode = 'delete' | 'delete_inflow_only' | 'cancel_departure' | 'delete_stay';
export interface RowDeletionEffect {
  table: string;
  dormitory_name: string;
  count: number;
  operation: 'delete' | 'restore' | 'update';
  from_date?: string | null;
  to_date?: string | null;
}
export interface RowDeletionOption {
  mode: RowDeletionMode;
  preview_token: string | null;
  effects: RowDeletionEffect[];
  blocked_reason?: string | null;
  warnings?: string[];
}
export interface RowDeletionPreview {
  row_label: string | null;
  options: RowDeletionOption[];
}
export type CellValue = string | number | boolean | null;
export type ColumnKind = 'text' | 'number' | 'date' | 'checkbox' | 'select' | 'action' | 'hostel';
export interface ColumnOption {
  id: string | null;
  label: string;
  archived: boolean;
}
export interface TableColumn {
  id: number;
  table_key: TableKey;
  builtin_key: string | null;
  name: string;
  kind: ColumnKind;
  position: number;
  options: ColumnOption[];
  archived: boolean;
  fill?: CellFillConfig | null;
  type_change_reason?: string | null;
  system_named?: boolean;
}
export type ColumnInput = Pick<TableColumn, 'name' | 'kind' | 'options' | 'fill'> & {
  client_id?: number;
};
export interface CellFillConfig {
  mode: 'pick' | 'lookup';
  source: TableKey | 'personnel';
  field: string;
  match_column_id: number | null;
  update: 'live' | 'copy';
}
export interface CellFillSource {
  key: TableKey | 'personnel';
  name: string;
  fields: { id: string; name: string; kind: string }[];
}
export interface CellFillRow {
  id: number;
  fill_selections?: Record<string, { source: string; record_id: string }>;
  fill_values?: Record<string, CellValue>;
  fill_errors?: Record<string, string>;
}
export interface CellFillRecord {
  id: string;
  label: string;
  detail: string;
}
export interface ReportTableLink {
  table_key: TableKey;
  column_id: number;
  operator?: 'equals' | 'not_empty';
  value: CellValue;
  date_column_id: number | null;
}
export type PlaceMetric =
  PlaceField | 'residents_total' | 'paid_total' | 'free_m' | 'free_f' | 'free_total';
export interface PlaceReportLink {
  table_key: 'places';
  hostel_id: number | null;
  metric: PlaceMetric;
}
export type ArrivalPlanReportLink = { table_key: 'arrival_plan' };
export type ReportLink = ReportTableLink | PlaceReportLink | ArrivalPlanReportLink;
export interface ArchiveRow {
  employee_id?: string | null;
  id: number;
  created_at: string;
  custom_values: Record<string, CellValue>;
}
export interface ExchangeOptions {
  import_enabled?: boolean;
  export_enabled?: boolean;
}
export interface CustomTabOptions extends ExchangeOptions {
  data_source?: 'manual' | 'arrival_plan';
  arrival_columns?: Record<string, string>;
  arrival_schema_revision?: number | null;
  table_format: 'list' | 'calendar';
  period_mode: 'none' | 'range' | 'month';
  date_column_id: number | null;
  add_row: boolean;
  clear_list: boolean;
  row_actions: boolean;
  show_dates: boolean;
}
export interface CustomTab {
  id: number;
  dormitory_id: number;
  name: string;
  kind?: 'table' | 'archive';
  parent_id?: number | null;
  parent_section?: string | null;
  is_group?: boolean;
  table_key: `custom_${number}`;
  options?: CustomTabOptions;
  table_created: boolean;
  is_active: boolean;
  has_data: boolean;
  delete_block_reason: string | null;
}
export interface CustomTabTemplate extends CustomTab {
  dormitory_name: string;
  client_name: string;
}
export interface DormitoryHistoryPage {
  items: { id: number; date: string; action: string; author: string }[];
  next_cursor: string | null;
}
export interface CustomTabRow extends CellFillRow {
  calendar_values?: Record<string, string>;
  employee_id?: string | null;
  id: number;
  custom_values: Record<string, CellValue>;
}

export interface StandardSection {
  key: string;
  name: string;
  parent_key: string | null;
  status: 'active' | 'hidden' | 'deleted';
  has_data: boolean;
  delete_block_reason: string | null;
}

export interface TabCatalogVariant {
  id: string;
  name: string;
  kind: 'standard' | 'custom';
  section_key: string | null;
  tab_id: number | null;
  dormitory_id: number | null;
  dormitory_name: string;
  client_name: string;
  parent_name: string | null;
  path: string[];
}
export interface TabCatalogItem {
  id: string;
  name: string;
  variants: TabCatalogVariant[];
}

export interface SettingsColumn extends TableColumn {
  used_by: string[];
}
export interface StandardPeriodFilter {
  source: 'none' | 'created' | 'column';
  column_id: number | null;
  include_undated: boolean;
}
export interface StandardPeriodFilterView extends StandardPeriodFilter {
  column_name?: string | null;
}
export interface DormitorySettings {
  exchange_options?: Record<string, ExchangeOptions>;
  standard_clear_list?: Record<string, boolean>;
  standard_add_row?: Record<string, boolean>;
  standard_period_filters?: Record<string, StandardPeriodFilterView>;
  revision: string;
  tables: Record<string, SettingsColumn[]>;
  tabs: CustomTab[];
  sections: StandardSection[];
  rules: Pick<ReportRow, 'id' | 'name' | 'formula' | 'link'>[];
}
export interface SettingsInput {
  exchange_options?: Record<string, ExchangeOptions>;
  standard_clear_list?: Record<string, boolean>;
  standard_add_row?: Record<string, boolean>;
  standard_period_filters?: Record<string, StandardPeriodFilter>;
  revision: string;
  tables: { key: string; columns: (ColumnInput & { id?: number; archived: boolean })[] }[];
  tabs: {
    key: string;
    name: string;
    parent_key: string | null;
    is_active: boolean;
    options?: CustomTabOptions;
    date_column_name?: string | null;
  }[];
  sections: Record<string, 'active' | 'hidden'>;
  deleted: string[];
}
export interface StructureTemplate {
  id: number;
  name: string;
  tab_count: number;
  created_at: string;
}
export interface StructureTemplateDetail extends StructureTemplate {
  snapshot: {
    sections: Record<string, 'active' | 'hidden' | 'deleted'>;
    parents: Record<string, string | null>;
    tabs: { key: string; name: string; parent: string | null; is_active: boolean }[];
    columns: Record<string, TableColumn[]>;
    rows: Pick<ReportRow, 'name' | 'formula' | 'link'>[];
  };
}

/** Виды действий журнала: те же три, что `app.audit.AUDIT_KINDS` на сервере. */
export type JournalKind = 'security' | 'data' | 'noise';

/**
 * Одна запись журнала действий.
 *
 * `status` и `duration_ms` пустые у строк, которые ушли коммитом самого
 * действия: на момент коммита код ответа ещё неизвестен. Поэтому оба поля
 * `null`, и экран показывает прочерк.
 *
 * `actor_id` — идентификатор, а не ФИО: ссылки на `users` в журнале нет, и
 * join при чтении дал бы текущее имя. `actor_name` — ФИО, **снимок на момент
 * записи**; у запросов без сессии и у строк старше ревизии `0044` он `null`, и
 * экран показывает строку по `actor_id`.
 *
 * `request_body` и `changes` уже очищены при записи (секреты заменены, ПДн
 * замаскированы), поэтому показывать их можно как есть.
 */
export interface JournalEntry {
  id: number;
  /** ISO-момент с таймзоной (`…Z`): экран переводит его в московское время. */
  created_at: string;
  actor_id: number | null;
  /** Снимок ФИО автора на момент записи; `null` — имени у строки нет. */
  actor_name: string | null;
  method: string;
  path: string;
  action: string;
  /** Название действия из справочника; для незнакомого кода — сам код. */
  action_title: string;
  kind: JournalKind;
  status: number | null;
  duration_ms: number | null;
  ip: string | null;
  user_agent: string | null;
  request_id: string | null;
  path_params: Record<string, unknown> | null;
  request_body: unknown;
  changes: Record<string, unknown>[] | null;
}

/**
 * Страница ленты журнала: свежие записи сверху.
 *
 * `next_cursor` непрозрачен для клиента — формат `<created_at ISO>|<id>` знает
 * только сервер, и склеивать курсор самостоятельно нельзя. `total` — число
 * записей за период во всей ленте; оно приходит только с первой страницей,
 * поэтому у страниц «Показать ещё» поле `null`, а экран показывает число,
 * полученное в первый раз.
 */
export interface JournalPage {
  items: JournalEntry[];
  next_cursor: string | null;
  total: number | null;
}

/**
 * Фильтры журнала. Необязательные поля не уходят в адрес: сервер сам берёт
 * неделю по сегодня включительно, и дублировать его умолчания в клиенте незачем.
 */
export interface JournalParams {
  kind?: JournalKind | '';
  /** `YYYY-MM-DD`, начало периода включительно (московский календарь). */
  date_from?: string;
  /** `YYYY-MM-DD`, конец периода включительно. */
  date_to?: string;
  /** 1..200, по умолчанию 50. */
  limit?: number;
  cursor?: string;
}

/**
 * Адрес конструктора правил по общежитию.
 *
 * `dormitory_id` живёт только в пути: в теле запроса его нет, и подменить
 * общежитие телом нельзя. Один помощник на все шесть ручек — чтобы путь не
 * разъезжался между ними.
 */
function rulePath(dormitoryId: number): string {
  return `/dormitories/${encodeURIComponent(String(dormitoryId))}/telegram-rules`;
}

export interface TablePage<T> {
  rows: T[];
  total: number;
  page: number;
}

export interface TablePageOptions {
  page: number;
  search: string;
  sort?: { column: string; direction: 'ascending' | 'descending' };
}

export type DormitoryArrivalRow = {
  id: string;
  date: string;
  plan_id?: string;
  person_id?: string;
  revision?: number;
  status?: 'expected' | 'arrived' | 'no_show' | 'cancelled';
  has_name?: boolean;
  employee_id?: string | null;
  employee_columns?: string[];
  custom_values: Record<string, CellValue>;
};

export type ArrivalDecision = 'arrived' | 'no_show';
export type ArrivalInflowMap = {
  revision: string;
  fields: {
    id: string;
    label: string;
    kind: string;
    system: string | null;
    target_id: number | null;
    targets: { id: number; name: string; kind: string }[];
  }[];
};

function tableQuery(filters: Record<string, string> = {}, options?: TablePageOptions): string {
  const params = new URLSearchParams(filters);
  if (options) {
    params.set('page', String(options.page));
    if (options.search) params.set('q', options.search);
    if (options.sort) {
      params.set('sort_column', options.sort.column);
      params.set('direction', options.sort.direction);
    }
  }
  return params.size ? `?${params}` : '';
}

/** Вид CRM-карточки: физическое или юридическое лицо. */
export type CrmCardKind = 'individual' | 'legal_entity';

/** Карточка CRM в списке и на странице просмотра. */
export interface CrmCard {
  custom_values: Values;
  revision: number;
  id: number;
  kind: CrmCardKind;
  name: string;
  phone: string | null;
  email: string | null;
  inn: string | null;
  status_id: number | null;
  status_name: string | null;
  is_archived: boolean;
  created_at: string;
  responsible_user_id: number | null;
  responsible_name: string | null;
}

/** Настраиваемый статус лида организации. */
export interface CrmStatus {
  id: number;
  name: string;
}

/** Воронка продаж: статусы в порядке этапов. */
export interface CrmFunnel {
  id: number;
  name: string;
  status_ids: number[];
}

export interface CrmStatusInput {
  name: string;
}

export interface CrmFunnelInput {
  name: string;
  status_ids: number[];
}

export interface CrmFunnelUpdateInput {
  name?: string;
  status_ids?: number[];
}

/** Тело создания CRM-карточки: организация и автор подставляются сервером. */
export interface CrmCardInput {
  custom_values?: Values;
  kind: CrmCardKind;
  name: string;
  phone: string | null;
  email: string | null;
  inn: string | null;
  status_id?: number | null;
  responsible_user_id?: number | null;
  responsible_name?: string | null;
}

/** Тело правки CRM-карточки: отправляются только изменённые поля, без `kind`. */
export interface CrmCardUpdateInput {
  custom_values?: Values;
  revision?: number;
  name?: string;
  phone?: string | null;
  email?: string | null;
  inn?: string | null;
  status_id?: number | null;
  is_archived?: boolean;
  responsible_user_id?: number | null;
  responsible_name?: string | null;
}

export interface CrmSettings {
  fields: Field[];
  tile_field_ids: string[];
  revision: number;
  author: string;
}

/** Выбранная в настройках CRM роль ответственных сотрудников. */
export interface CrmResponsibleRole {
  role_id: number | null;
}

/** Роль организации в справочнике CRM. */
export interface CrmDirectoryRole {
  id: number;
  name: string;
}

/** Активный сотрудник организации в справочнике CRM. */
export interface CrmDirectoryEmployee {
  id: number;
  full_name: string;
  email: string;
}

/** Коннектор Avito Job организации. Секрет с сервера не приходит никогда. */
export interface CrmConnector {
  id: number;
  name: string;
  client_id: string;
  fetch_limit: number;
  is_active: boolean;
  last_sync_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface CrmConnectorInput {
  name: string;
  client_id: string;
  client_secret: string;
  fetch_limit?: number;
  is_active?: boolean;
}

/** Правка коннектора: пустой/отсутствующий `client_secret` не меняет сохранённый. */
export interface CrmConnectorUpdateInput {
  name?: string;
  client_id?: string;
  client_secret?: string;
  fetch_limit?: number;
  is_active?: boolean;
}

export interface CrmConnectorTestResult {
  ok: boolean;
  imported: number;
  card_id: number | null;
  detail: string;
}

export interface CrmConnectorSyncResult {
  queued: boolean;
}

export const api = {
  crmSettings(signal?: AbortSignal): Promise<CrmSettings> {
    return request<CrmSettings>('/crm/settings', { signal });
  },
  saveCrmSettings(payload: Omit<CrmSettings, 'author'>): Promise<CrmSettings> {
    return request<CrmSettings>('/crm/settings', { method: 'PUT', body: JSON.stringify(payload) });
  },
  crmResponsibleRole(signal?: AbortSignal): Promise<CrmResponsibleRole> {
    return request<CrmResponsibleRole>('/crm/responsible-role', { signal });
  },
  saveCrmResponsibleRole(payload: CrmResponsibleRole): Promise<CrmResponsibleRole> {
    return request<CrmResponsibleRole>('/crm/responsible-role', {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },
  /** Роли организации для выбора роли ответственных: сортировка по id. */
  crmDirectoryRoles(signal?: AbortSignal): Promise<CrmDirectoryRole[]> {
    return request<CrmDirectoryRole[]>('/crm/directory/roles', { signal });
  },
  /** Активные сотрудники выбранной роли организации. */
  crmDirectoryEmployees(roleId: number, signal?: AbortSignal): Promise<CrmDirectoryEmployee[]> {
    return request<CrmDirectoryEmployee[]>(`/crm/directory/employees?role_id=${roleId}`, {
      signal,
    });
  },
  /** Статусы лидов своей организации: сортировка по id. */
  crmStatuses(signal?: AbortSignal): Promise<CrmStatus[]> {
    return request<CrmStatus[]>('/crm/statuses', { signal });
  },
  createCrmStatus(payload: CrmStatusInput): Promise<CrmStatus> {
    return request<CrmStatus>('/crm/statuses', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
  renameCrmStatus(id: number, payload: CrmStatusInput): Promise<CrmStatus> {
    return request<CrmStatus>(`/crm/statuses/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },
  deleteCrmStatus(id: number): Promise<void> {
    return request<void>(`/crm/statuses/${id}`, { method: 'DELETE' });
  },
  /** Воронки своей организации: сортировка по id, порядок этапов сохранён. */
  crmFunnels(signal?: AbortSignal): Promise<CrmFunnel[]> {
    return request<CrmFunnel[]>('/crm/funnels', { signal });
  },
  createCrmFunnel(payload: CrmFunnelInput): Promise<CrmFunnel> {
    return request<CrmFunnel>('/crm/funnels', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
  updateCrmFunnel(id: number, payload: CrmFunnelUpdateInput): Promise<CrmFunnel> {
    return request<CrmFunnel>(`/crm/funnels/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },
  deleteCrmFunnel(id: number): Promise<void> {
    return request<void>(`/crm/funnels/${id}`, { method: 'DELETE' });
  },
  crmHistory(id: number, signal?: AbortSignal): Promise<Entry[]> {
    return request<Entry[]>(`/crm/cards/${id}/history`, { signal });
  },
  sendCrmMessage(id: number, text: string): Promise<Entry> {
    return request<Entry>(`/crm/cards/${id}/messages`, {
      method: 'POST',
      body: JSON.stringify({ text }),
    });
  },
  /** Все CRM-карточки своей организации: сначала активные, затем архивные; внутри — свежие сверху. */
  crmCards(signal?: AbortSignal): Promise<CrmCard[]> {
    return request<CrmCard[]>('/crm/cards', { signal });
  },

  /** Одна CRM-карточка организации; чужая карточка — 404. */
  crmCard(id: string | number, signal?: AbortSignal): Promise<CrmCard> {
    return request<CrmCard>(`/crm/cards/${encodeURIComponent(String(id))}`, { signal });
  },

  /** Создать CRM-карточку: ответ — сохранённая карточка. */
  createCrmCard(payload: CrmCardInput): Promise<CrmCard> {
    return request<CrmCard>('/crm/cards', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  /** Изменить переданные поля CRM-карточки и/или её статус архива. */
  updateCrmCard(id: string | number, payload: CrmCardUpdateInput): Promise<CrmCard> {
    return request<CrmCard>(`/crm/cards/${encodeURIComponent(String(id))}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  /** Коннекторы Avito Job своей организации: сначала активные, затем по id. */
  crmConnectors(signal?: AbortSignal): Promise<CrmConnector[]> {
    return request<CrmConnector[]>('/crm/connectors', { signal });
  },

  createCrmConnector(payload: CrmConnectorInput): Promise<CrmConnector> {
    return request<CrmConnector>('/crm/connectors', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  updateCrmConnector(id: string | number, payload: CrmConnectorUpdateInput): Promise<CrmConnector> {
    return request<CrmConnector>(`/crm/connectors/${encodeURIComponent(String(id))}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  deleteCrmConnector(id: string | number): Promise<void> {
    return request<void>(`/crm/connectors/${encodeURIComponent(String(id))}`, {
      method: 'DELETE',
    });
  },

  testCrmConnector(id: string | number): Promise<CrmConnectorTestResult> {
    return request<CrmConnectorTestResult>(
      `/crm/connectors/${encodeURIComponent(String(id))}/test`,
      {
        method: 'POST',
      },
    );
  },

  syncCrmConnector(id: string | number): Promise<CrmConnectorSyncResult> {
    return request<CrmConnectorSyncResult>(
      `/crm/connectors/${encodeURIComponent(String(id))}/sync`,
      {
        method: 'POST',
      },
    );
  },

  arrivalInflowMap(id: string, tabId: number, signal: AbortSignal): Promise<ArrivalInflowMap> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/arrival-inflow`, {
      signal,
    });
  },
  saveArrivalInflowMap(
    id: string,
    tabId: number,
    revision: string,
    mappings: Record<string, number | null>,
  ): Promise<void> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/arrival-inflow`, {
      method: 'PUT',
      body: JSON.stringify({ revision, mappings }),
    });
  },
  markDormitoryArrival(
    id: string,
    tabId: number,
    row: DormitoryArrivalRow,
    status: ArrivalDecision,
  ): Promise<void> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/arrival-status`, {
      method: 'POST',
      body: JSON.stringify({
        plan_id: row.plan_id,
        person_id: row.person_id,
        revision: row.revision,
        status,
      }),
    });
  },
  arrivalSourceFields(
    id: string,
    signal?: AbortSignal,
  ): Promise<{ id: string; label: string; kind: string }[]> {
    return request(`/dormitories/${encodeURIComponent(id)}/arrival-fields`, { signal });
  },
  dormitoryArrivalRows(
    id: string,
    tabId: number,
    signal?: AbortSignal,
    range?: { from: string; to: string },
    paging?: TablePageOptions,
  ): Promise<
    | (TablePage<DormitoryArrivalRow> &
        Pick<CustomTabOptions, 'arrival_columns' | 'arrival_schema_revision'>)
    | DormitoryArrivalRow[]
  > {
    const query = tableQuery(range, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/arrival-rows${query}`, {
      signal,
    });
  },
  dormitoryLookup(
    signal?: AbortSignal,
  ): Promise<Pick<Dormitory, 'id' | 'name' | 'client_name' | 'is_archived'>[]> {
    return request('/dormitories/lookup', { signal });
  },
  solutionEntitlements(signal?: AbortSignal): Promise<string[]> {
    return request('/solutions/entitlements', { signal });
  },
  dormitorySettings(id: string, signal?: AbortSignal): Promise<DormitorySettings> {
    return request(`/dormitories/${encodeURIComponent(id)}/settings`, { signal });
  },
  saveDormitorySettings(id: string, input: SettingsInput): Promise<DormitorySettings> {
    return request(`/dormitories/${encodeURIComponent(id)}/settings`, {
      method: 'PUT',
      body: JSON.stringify(input),
    });
  },
  clearStandardList(id: string, key: 'residents' | 'inflow' | 'outflow'): Promise<void> {
    return request(`/dormitories/${encodeURIComponent(id)}/sections/${key}/clear`, {
      method: 'POST',
    });
  },
  previewRowDeletion(
    dormitoryId: string,
    tableKey: TableKey,
    rowId: number,
    signal?: AbortSignal,
  ): Promise<RowDeletionPreview> {
    return request(
      `/dormitories/${encodeURIComponent(dormitoryId)}/tables/${tableKey}/rows/${rowId}/deletion/preview`,
      { signal },
    );
  },
  deleteTableRow(
    dormitoryId: string,
    tableKey: TableKey,
    rowId: number,
    mode: RowDeletionMode,
    previewToken: string,
  ): Promise<void> {
    return request(
      `/dormitories/${encodeURIComponent(dormitoryId)}/tables/${tableKey}/rows/${rowId}/deletion`,
      { method: 'POST', body: JSON.stringify({ mode, preview_token: previewToken }) },
    );
  },
  structureTemplates(signal?: AbortSignal): Promise<StructureTemplate[]> {
    return request('/dormitory-templates', { signal });
  },
  structureTemplate(id: number, signal?: AbortSignal): Promise<StructureTemplateDetail> {
    return request(`/dormitory-templates/${id}`, { signal });
  },
  saveStructureTemplate(dormitoryId: string, name: string): Promise<StructureTemplate> {
    return request('/dormitory-templates', {
      method: 'POST',
      body: JSON.stringify({ dormitory_id: Number(dormitoryId), name }),
    });
  },
  deleteStructureTemplate(id: number): Promise<void> {
    return request(`/dormitory-templates/${id}`, { method: 'DELETE' });
  },
  customTabs(id: string, signal?: AbortSignal): Promise<CustomTab[]> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs`, { signal });
  },
  setCustomTabActive(id: string, tabId: number, active: boolean): Promise<CustomTab> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}`, {
      method: 'PATCH',
      body: JSON.stringify({ is_active: active }),
    });
  },
  deleteCustomTab(id: string, tabId: number): Promise<void> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}`, { method: 'DELETE' });
  },
  reportHostels(id: string, signal?: AbortSignal): Promise<{ id: number; name: string }[]> {
    return request(`/dormitories/${encodeURIComponent(id)}/hostels/sources`, { signal });
  },
  customTabTemplates(signal?: AbortSignal): Promise<CustomTabTemplate[]> {
    return request('/custom-tab-templates', { signal });
  },
  standardSections(id: string, signal?: AbortSignal): Promise<StandardSection[]> {
    return request(`/dormitories/${encodeURIComponent(id)}/sections`, { signal });
  },
  tabCatalog(signal?: AbortSignal): Promise<TabCatalogItem[]> {
    return request('/dormitory-tab-catalog', { signal });
  },
  changeStandardSection(
    id: string,
    key: string,
    status: 'active' | 'hidden' | 'deleted',
  ): Promise<StandardSection[]> {
    return request(`/dormitories/${encodeURIComponent(id)}/sections/${encodeURIComponent(key)}`, {
      method: status === 'deleted' ? 'DELETE' : 'PATCH',
      ...(status === 'deleted' ? {} : { body: JSON.stringify({ status }) }),
    });
  },
  createCustomTab(
    id: string,
    name: string,
    sourceTabId: number | null,
    subtabs: string[] = [],
    parentId: number | null = null,
    parentSection: string | null = null,
    options?: CustomTabOptions,
    kind: 'table' | 'archive' = 'table',
  ): Promise<CustomTab> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs`, {
      method: 'POST',
      body: JSON.stringify({
        name,
        source_tab_id: sourceTabId,
        ...(kind === 'archive' ? { kind } : {}),
        ...(options ? { options } : {}),
        ...(subtabs.length ? { subtabs } : {}),
        ...(parentId ? { parent_id: parentId } : {}),
        ...(parentSection ? { parent_section: parentSection } : {}),
      }),
    });
  },
  createCustomTabTable(id: string, tabId: number, columns: ColumnInput[]): Promise<CustomTab> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/table`, {
      method: 'POST',
      body: JSON.stringify({ columns }),
    });
  },
  dormitoryHistory(
    id: string,
    tabId: number,
    from: string,
    to: string,
    signal?: AbortSignal,
    cursor?: string,
    paging?: TablePageOptions,
  ): Promise<DormitoryHistoryPage & { page?: number; total?: number }> {
    const params = tableQuery({ from, to, ...(cursor ? { cursor } : {}) }, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/history${params}`, {
      signal,
    });
  },
  customTabRows(
    id: string,
    tabId: number,
    signal?: AbortSignal,
    range?: { from: string; to: string },
    paging?: TablePageOptions,
  ): Promise<TablePage<CustomTabRow> | CustomTabRow[]> {
    const query = tableQuery(range, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/rows${query}`, { signal });
  },
  createCustomTabRow(id: string, tabId: number, date?: string): Promise<CustomTabRow> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/rows${date ? `?entry_date=${date}` : ''}`,
      { method: 'POST' },
    );
  },
  clearCustomTab(id: string, tabId: number): Promise<{ deleted: number }> {
    return request(`/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/clear`, {
      method: 'POST',
    });
  },
  saveCustomDay(
    id: string,
    tabId: number,
    rowId: number,
    day: string,
    value: string,
  ): Promise<{ value: string }> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/tabs/${tabId}/rows/${rowId}/days/${day}`,
      { method: 'PUT', body: JSON.stringify({ value }) },
    );
  },
  tableColumns(id: string, table: TableKey, signal?: AbortSignal): Promise<TableColumn[]> {
    return request(`/dormitories/${encodeURIComponent(id)}/tables/${table}/columns`, { signal });
  },
  createColumn(id: string, table: TableKey, input: ColumnInput): Promise<TableColumn> {
    return request(`/dormitories/${encodeURIComponent(id)}/tables/${table}/columns`, {
      method: 'POST',
      body: JSON.stringify(input),
    });
  },
  updateColumn(
    id: string,
    table: TableKey,
    columnId: number,
    input: ColumnInput,
  ): Promise<TableColumn> {
    return request(`/dormitories/${encodeURIComponent(id)}/tables/${table}/columns/${columnId}`, {
      method: 'PATCH',
      body: JSON.stringify(input),
    });
  },
  deleteColumn(id: string, table: TableKey, columnId: number): Promise<void> {
    return request(`/dormitories/${encodeURIComponent(id)}/tables/${table}/columns/${columnId}`, {
      method: 'DELETE',
    });
  },
  restoreColumn(id: string, table: TableKey, columnId: number): Promise<TableColumn> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/tables/${table}/columns/${columnId}/restore`,
      { method: 'POST' },
    );
  },
  saveCustomCell(
    id: string,
    table: TableKey,
    rowId: number,
    columnId: number,
    value: CellValue,
  ): Promise<{ value: CellValue }> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/tables/${table}/rows/${rowId}/cells/${columnId}`,
      {
        method: 'PUT',
        body: JSON.stringify({ value }),
      },
    );
  },
  cellFillSources(id: string, signal?: AbortSignal): Promise<CellFillSource[]> {
    return request(`/dormitories/${encodeURIComponent(id)}/cell-fill/sources`, { signal });
  },
  cellFillRecords(
    id: string,
    source: string,
    field: string,
    search: string,
    signal?: AbortSignal,
  ): Promise<{ records: CellFillRecord[]; has_more: boolean }> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/cell-fill/records?${new URLSearchParams({ source, field, search })}`,
      { signal },
    );
  },
  selectCellRecord(
    id: string,
    table: TableKey,
    rowId: number,
    columnId: number,
    recordId: string | null,
  ): Promise<CustomTabRow> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/cell-fill/${table}/rows/${rowId}/selection/${columnId}`,
      { method: 'PUT', body: JSON.stringify({ record_id: recordId }) },
    );
  },
  cellFillValues(
    id: string,
    table: TableKey,
    signal?: AbortSignal,
    rowIds?: string,
  ): Promise<CellFillRow[]> {
    const query = rowIds ? `?${new URLSearchParams({ row_ids: rowIds })}` : '';
    return request(`/dormitories/${encodeURIComponent(id)}/cell-fill/${table}/values${query}`, {
      signal,
    });
  },
  archive(
    id: string,
    from: string,
    to: string,
    signal?: AbortSignal,
    paging?: TablePageOptions,
  ): Promise<TablePage<ArchiveRow> | ArchiveRow[]> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/tables/archive/rows${tableQuery({ from, to }, paging)}`,
      { signal },
    );
  },
  createArchiveRow(id: string): Promise<ArchiveRow> {
    return request(`/dormitories/${encodeURIComponent(id)}/tables/archive/rows`, {
      method: 'POST',
    });
  },
  register(
    email: string,
    fullName: string,
    consent: boolean,
    termsAccepted: boolean,
  ): Promise<RegisterResult> {
    return request<RegisterResult>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, full_name: fullName, consent, terms_accepted: termsAccepted }),
    });
  },

  /** Проверка ссылки из письма: 410 приходит как ApiError с текстом причины. */
  activateInfo(token: string): Promise<ActivationInfo> {
    return request<ActivationInfo>(`/auth/activate/${encodeURIComponent(token)}`);
  },

  /** Новый пароль по ссылке: сервер активирует кабинет и ставит cookie сессии. */
  activate(
    token: string,
    password: string,
    consent: boolean,
    termsAccepted: boolean,
  ): Promise<UserProfile> {
    return request<UserProfile>('/auth/activate', {
      method: 'POST',
      body: JSON.stringify({ token, password, consent, terms_accepted: termsAccepted }),
    });
  },

  /** Повторная отправка письма. Ответ всегда 200 — адреса не перечисляются. */
  resendActivation(email: string): Promise<{ detail: string }> {
    return request<{ detail: string }>('/auth/activate/resend', {
      method: 'POST',
      body: JSON.stringify({ email }),
    });
  },

  /** Запрос письма для восстановления пароля. Ответ тоже всегда 200. */
  requestPasswordRecovery(email: string): Promise<{ detail: string }> {
    return request<{ detail: string }>('/auth/password-recovery', {
      method: 'POST',
      body: JSON.stringify({ email }),
    });
  },

  login(email: string, password: string): Promise<UserProfile> {
    return request<UserProfile>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
  },

  /**
   * Вход по ссылке кабинета оператора.
   *
   * Cookie сессии ставит только этот API и только на своём origin — сама
   * страница `/su/:token` её не сочиняет. Тело ответа то же, что у входа
   * (`UserResponse`) и роли в нём нет, поэтому `SessionProvider` дочитает
   * профиль из `/api/me`. Отказы — `400` (подпись, срок, вид токена),
   * `404` и `409`; их `detail` показывается дословно.
   */
  impersonate(token: string): Promise<UserProfile> {
    return request<UserProfile>('/auth/impersonate', {
      method: 'POST',
      body: JSON.stringify({ token }),
    });
  },

  logout(): Promise<void> {
    return request<void>('/auth/logout', { method: 'POST' });
  },

  me(): Promise<UserProfile> {
    return request<UserProfile>('/me');
  },

  /** Своё ФИО: единственное, что человек меняет в профиле сам (email — логин). */
  updateMe(input: { full_name: string }): Promise<UserProfile> {
    return request<UserProfile>('/me', {
      method: 'PATCH',
      body: JSON.stringify(input),
    });
  },

  /**
   * Пробный период кабинета.
   *
   * Отдельная ручка, а не поле в `/api/me`: у профиля общий контракт входа и
   * активации, а это данные одного экрана. Ручка отвечает и на закрытом
   * кабинете — иначе фронт не узнал бы, что разделы пора закрыть.
   */
  trial(signal?: AbortSignal): Promise<TrialState> {
    return request<TrialState>('/trial', { signal });
  },

  /** Организация пользователя. 404 приходит как ApiError: он не привязан к организации. */
  organization(signal?: AbortSignal): Promise<Organization> {
    return request<Organization>('/organization', { signal });
  },

  /** Правка организации. Пустая строка очищает поле; 409 — занятый ИНН. */
  saveOrganization(input: UpdateOrganizationInput): Promise<Organization> {
    return request<Organization>('/organization', {
      method: 'PATCH',
      body: JSON.stringify(input),
    });
  },

  /**
   * Реквизиты организации по ИНН в DaData.
   *
   * Неудачный поиск — это 200 с `found: false`, а не ошибка: 422 приходит
   * только на ИНН не по формату.
   */
  lookupOrganization(inn: string, signal?: AbortSignal): Promise<OrganizationLookup> {
    return request<OrganizationLookup>(`/organization/lookup?${new URLSearchParams({ inn })}`, {
      signal,
    });
  },

  /** Участники организации. Приглашённые приходят с `is_active: false`. */
  members(signal?: AbortSignal): Promise<OrganizationMember[]> {
    return request<OrganizationMember[]>('/organization/members', { signal });
  },

  organizationPresence(signal?: AbortSignal): Promise<{ online_member_ids: number[] }> {
    return request('/organization/members/presence', { signal, cache: 'no-store' });
  },

  sendOrganizationPresence(signal?: AbortSignal): Promise<void> {
    return request('/organization/presence', { method: 'POST', signal });
  },

  /** Пригласить сотрудника. 409 — email занят, 422 — роль или поля не подходят. */
  inviteMember(input: InviteMemberInput): Promise<OrganizationMember> {
    return request<OrganizationMember>('/organization/invitations', {
      method: 'POST',
      body: JSON.stringify(input),
    });
  },

  /**
   * Сменить роль участника на роль организации. Доступно с правом `members`
   * уровня edit.
   *
   * 403 — «Нет права на изменение раздела «Сотрудники»», «Роль владельца
   * изменить нельзя» или «Свою роль изменить нельзя»; 404 — «Участник не
   * найден»; 422 — «Роль не найдена». Тексты показываются дословно.
   */
  updateMemberRole(memberId: number, roleId: number): Promise<OrganizationMember> {
    return request<OrganizationMember>(`/organization/members/${memberId}`, {
      method: 'PATCH',
      body: JSON.stringify({ role_id: roleId }),
    });
  },

  /**
   * Отправить приглашение неактивному сотруднику ещё раз. Тела у запроса нет.
   *
   * 403 — «Недостаточно прав», 404 — «Участник не найден», 409 — «Сотрудник уже
   * активирован» или «Сотрудник деактивирован», 429 — «Повторно отправить
   * приглашение можно не чаще раза в 5 минут». Тексты показываются дословно.
   */
  resendInvitation(memberId: number): Promise<OrganizationMember> {
    return request<OrganizationMember>(`/organization/members/${memberId}/invitation/resend`, {
      method: 'POST',
    });
  },

  /**
   * Деактивировать сотрудника: доступ к кабинету закрывается, членство и роль
   * остаются. Тела у запроса нет.
   *
   * 403 — «Недостаточно прав», «Владельца деактивировать нельзя» или «Себя
   * деактивировать нельзя»; 404 — «Участник не найден»; 409 — «Сотрудник уже
   * деактивирован». Тексты показываются дословно.
   */
  deactivateMember(memberId: number): Promise<OrganizationMember> {
    return request<OrganizationMember>(`/organization/members/${memberId}/deactivate`, {
      method: 'POST',
    });
  },

  /**
   * Вернуть доступ деактивированному сотруднику. Тела у запроса нет.
   *
   * 403 — «Недостаточно прав»; 404 — «Участник не найден»; 409 — «Сотрудник не
   * деактивирован». Тексты показываются дословно.
   */
  activateMember(memberId: number): Promise<OrganizationMember> {
    return request<OrganizationMember>(`/organization/members/${memberId}/activate`, {
      method: 'POST',
    });
  },

  /**
   * Каталог прав и роли своей организации — раздел владельца «Права и доступы».
   *
   * 403 приходит не-владельцу («Недостаточно прав»), 404 — пользователю без
   * организации. Текст отказа показывается на экране дословно.
   */
  roles(signal?: AbortSignal): Promise<RoleListResponse> {
    return request<RoleListResponse>('/organization/roles', { signal });
  },

  /** Создать роль организации. Владелец неизменяем и в приглашении не виден. */
  createRole(input: RoleInput): Promise<Role> {
    return request<Role>('/organization/roles', {
      method: 'POST',
      body: JSON.stringify(input),
    });
  },

  /** Изменить имя, описание, scope или права роли. */
  updateRole(roleId: number, input: RoleUpdateInput): Promise<Role> {
    return request<Role>(`/organization/roles/${roleId}`, {
      method: 'PATCH',
      body: JSON.stringify(input),
    });
  },

  /** Удалить роль, не назначенную ни одному сотруднику. */
  deleteRole(roleId: number): Promise<void> {
    return request<void>(`/organization/roles/${roleId}`, { method: 'DELETE' });
  },

  /** Роли организации для приглашения и смены роли (без владельца). */
  roleOptions(signal?: AbortSignal): Promise<RoleOption[]> {
    return request<RoleOption[]>('/organization/role-options', { signal });
  },

  /**
   * Чтение журнала действий организации — раздел «Журнал» владельца.
   *
   * Только чтение: ручка ничего не пишет, поэтому повторный вызов безопасен.
   * 403 — роль не `owner` (или кабинет не активирован), 404 — у пользователя
   * нет организации, 422 — период длиннее 90 дней, начало позже конца или
   * битый курсор. Текст отказа приходит в `ApiError.message` с сервера.
   */
  journal(params: JournalParams = {}, signal?: AbortSignal): Promise<JournalPage> {
    const query = new URLSearchParams();
    if (params.kind) query.set('kind', params.kind);
    if (params.date_from) query.set('date_from', params.date_from);
    if (params.date_to) query.set('date_to', params.date_to);
    if (params.limit !== undefined) query.set('limit', String(params.limit));
    if (params.cursor) query.set('cursor', params.cursor);
    const search = query.toString();
    return request<JournalPage>(`/journal${search ? `?${search}` : ''}`, { signal });
  },

  dormitories(signal?: AbortSignal): Promise<Dormitory[]> {
    return request<Dormitory[]>('/dormitories', { signal });
  },

  /** Опубликованный прайс: страница `/pricing` ходит сюда без сессии. */
  tariffs(signal?: AbortSignal): Promise<Tariff[]> {
    return request<Tariff[]>('/tariffs', { signal });
  },

  /**
   * Ступени скидки за дополнительные места: тоже открыты анониму, как прайс.
   * `404` — строки каталога мест нет или она скрыта: места не продаются, и
   * ступени показывать нечего.
   */
  extraSeats(signal?: AbortSignal): Promise<ExtraSeats> {
    return request<ExtraSeats>('/tariffs/extra-seats', { signal });
  },

  /**
   * Подписка организации: действующий тариф, его конец, остаток дней и
   * оплаченный вперёд период. Только чтение: 404 — у пользователя нет
   * организации, `tariff: null` — действующего тарифа нет (не ошибка).
   */
  currentTariff(signal?: AbortSignal): Promise<OrganizationTariff> {
    return request<OrganizationTariff>('/tariffs/current', { signal });
  },

  /** Каталог решений магазина улучшений с признаком владения. */
  solutions(signal?: AbortSignal): Promise<SolutionsResponse> {
    return request<SolutionsResponse>('/solutions', { signal });
  },

  /** Счета организации, свежие первыми. Читает любой участник. */
  invoices(signal?: AbortSignal): Promise<Invoice[]> {
    return request<Invoice[]>('/billing/invoices', { signal });
  },

  /** Один счёт своей организации. Чужой счёт отвечает 404. */
  invoice(id: number, signal?: AbortSignal): Promise<Invoice> {
    return request<Invoice>(`/billing/invoices/${id}`, { signal });
  },

  /**
   * «Купить»: выставить организации счёт за тариф, за решение или за места.
   *
   * Предмет передаётся одним из трёх полей (`{ tariff_id }`, `{ solution_id }`
   * или `{ seats }`). У тарифа обязательна отметка оферты — `offer_accepted:
   * true`; без неё сервер отвечает `422`, и это его правило, а не проверка
   * клиента. Повторный клик безопасен: живой неоплаченный счёт за тот же
   * предмет сервер вернёт как есть (`200`), а не создаст второй, и уже
   * записанный акцепт не перезапишет.
   *
   * `seats` — докупка сотрудников сверх тарифа: передаётся только количество
   * (1…100), сумму `цена места × N` считает сервер, поэтому в теле её нет.
   * Счётчик мест растёт не покупкой, а оплатой счёта — так же, как право на
   * решение.
   *
   * Покупка тарифа — продление на будущий период: свободен текущий слот —
   * заполняется он, занят — будущий (`201`), а когда оплачены оба, сервер
   * отвечает `409` «Тариф уже оплачен на будущий период». Клиент слоты не
   * размечает: правило одно и живёт на сервере.
   */
  purchaseInvoice(input: CreateInvoiceInput): Promise<Invoice> {
    return request<Invoice>('/billing/invoices', {
      method: 'POST',
      body: JSON.stringify(input satisfies CreateInvoiceInput),
    });
  },

  /** Смена статуса счёта. Запрещённый переход отвечает 409 с текстом сервера. */
  setInvoiceStatus(id: number, status: UpdatableInvoiceStatus): Promise<Invoice> {
    return request<Invoice>(`/billing/invoices/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ status } satisfies UpdateInvoiceStatusInput),
    });
  },

  /** Публичный список документов: страница `/documents/<код>` ходит сюда без сессии. */
  documents(signal?: AbortSignal): Promise<DocumentSummary[]> {
    return request<DocumentSummary[]>('/documents', { signal });
  },

  /** Публичный документ по коду. 404 приходит как ApiError: такого документа нет. */
  document(code: string, signal?: AbortSignal): Promise<Document> {
    return request<Document>(`/documents/${encodeURIComponent(code)}`, { signal });
  },

  /** Состояние подключения Telegram. */
  telegramStatus(signal?: AbortSignal): Promise<TelegramStatus> {
    return request<TelegramStatus>('/telegram/status', { signal });
  },

  /** Код привязки. 503 приходит как ApiError: бот ещё не настроен. */
  connectTelegram(): Promise<TelegramConnectResult> {
    return request<TelegramConnectResult>('/telegram/connect', { method: 'POST' });
  },

  /** Отвязка чата: сообщения человеку больше не уходят. */
  disconnectTelegram(): Promise<{ connected: boolean }> {
    return request<{ connected: boolean }>('/telegram/disconnect', { method: 'POST' });
  },

  /** Тестовое уведомление: проверка всей цепочки до Telegram. */
  sendTelegramTestMessage(): Promise<{ queued: boolean }> {
    return request<{ queued: boolean }>('/telegram/test-message', { method: 'POST' });
  },

  /** Состояние подписки на браузерные пуши. */
  pushStatus(signal?: AbortSignal): Promise<PushStatus> {
    return request<PushStatus>('/push/status', { signal });
  },

  /** Подписка на браузерные пуши: endpoint и ключи из PushManager.subscribe. */
  subscribePush(input: PushSubscriptionRequest): Promise<PushSubscriptionResponse> {
    return request<PushSubscriptionResponse>('/push/subscribe', {
      method: 'POST',
      body: JSON.stringify(input),
    });
  },

  /** Отписка от браузерных пушей: сообщения больше не уходят. */
  unsubscribePush(): Promise<PushSubscriptionResponse> {
    return request<PushSubscriptionResponse>('/push/unsubscribe', { method: 'POST' });
  },

  /** Тестовое пуш-уведомление: проверка всей цепочки до браузера. */
  sendPushTestMessage(): Promise<PushTestResponse> {
    return request<PushTestResponse>('/push/test-message', { method: 'POST' });
  },

  /** Активные сотрудники организации — выбор в матрице push-событий. */
  pushEmployees(signal?: AbortSignal): Promise<PushEmployee[]> {
    return request<PushEmployee[]>('/push/employees', { signal });
  },

  /** Фиксированный каталог push-событий. */
  pushEvents(signal?: AbortSignal): Promise<PushEventCatalogItem[]> {
    return request<PushEventCatalogItem[]>('/push/events', { signal });
  },

  /** Настройки событий сотрудника: только события его роли. */
  pushSettings(employeeId: number, signal?: AbortSignal): Promise<PushEmployeeSettings> {
    return request<PushEmployeeSettings>(`/push/settings?employee_id=${employeeId}`, { signal });
  },

  /** Сохранить включение и время события. Отказы 422 показываются дословно. */
  updatePushSetting(
    employeeId: number,
    eventCode: string,
    input: PushEventSettingInput,
  ): Promise<PushEventSettingResponse> {
    return request<PushEventSettingResponse>(
      `/push/settings/${employeeId}/${encodeURIComponent(eventCode)}`,
      {
        method: 'PUT',
        body: JSON.stringify(input),
      },
    );
  },

  /**
   * Правила уведомлений пользователя в этом общежитии.
   *
   * Правила персональные: у коллеги по организации свои, и список за него сервер
   * не дополняет. 403 — нет права на решение, 404 — общежитие не наше.
   */
  notificationRules(dormitoryId: number, signal?: AbortSignal): Promise<NotificationRule[]> {
    return request<NotificationRule[]>(rulePath(dormitoryId), { signal });
  },

  /** Каталог «таблица → столбцы → операторы» для условий правила. */
  notificationRuleCatalog(
    dormitoryId: number,
    signal?: AbortSignal,
  ): Promise<NotificationRuleCatalog> {
    return request<NotificationRuleCatalog>(`${rulePath(dormitoryId)}/catalog`, { signal });
  },

  /** Завести правило. 201 — создано, `422` приходит как `ApiError` с текстом контракта. */
  createNotificationRule(
    dormitoryId: number,
    input: NotificationRuleInput,
  ): Promise<NotificationRule> {
    return request<NotificationRule>(rulePath(dormitoryId), {
      method: 'POST',
      body: JSON.stringify(input),
    });
  },

  /** Переписать правило целиком: `PUT`, а не `PATCH` — так же правило читает клиент. */
  updateNotificationRule(
    dormitoryId: number,
    ruleId: number,
    input: NotificationRuleInput,
  ): Promise<NotificationRule> {
    return request<NotificationRule>(`${rulePath(dormitoryId)}/${ruleId}`, {
      method: 'PUT',
      body: JSON.stringify(input),
    });
  },

  /** Удалить правило. 404 (правило уже удалено) приходит как `ApiError`. */
  deleteNotificationRule(dormitoryId: number, ruleId: number): Promise<void> {
    return request<void>(`${rulePath(dormitoryId)}/${ruleId}`, { method: 'DELETE' });
  },

  /** Предпросмотр: текст сообщения собирает сервер, клиент его не пересобирает. */
  previewNotificationRule(
    dormitoryId: number,
    input: Omit<NotificationRuleInput, 'is_enabled'>,
  ): Promise<NotificationRulePreview> {
    return request<NotificationRulePreview>(`${rulePath(dormitoryId)}/preview`, {
      method: 'POST',
      body: JSON.stringify(input),
    });
  },

  reportReadiness(id: string, signal?: AbortSignal): Promise<DailyReportReadiness> {
    return request<DailyReportReadiness>(
      `/dormitories/${encodeURIComponent(id)}/report-readiness`,
      {
        signal,
      },
    );
  },

  setReportReadiness(
    id: string,
    reportDate: string,
    isReady: boolean,
  ): Promise<DailyReportReadiness> {
    return request<DailyReportReadiness>(
      `/dormitories/${encodeURIComponent(id)}/report-readiness`,
      {
        method: 'PUT',
        body: JSON.stringify({ report_date: reportDate, is_ready: isReady }),
      },
    );
  },

  dashboard(
    from: string,
    to: string,
    signal?: AbortSignal,
    dormitoryId?: string | null,
  ): Promise<DashboardResponse> {
    const query = new URLSearchParams({ from, to });
    if (dormitoryId) query.set('dormitory_id', dormitoryId);
    return request<DashboardResponse>(`/dashboard?${query}`, { signal });
  },

  dashboardSources(signal?: AbortSignal): Promise<CatalogDormitory[]> {
    return request<CatalogDormitory[]>('/dashboard/sources', { signal });
  },
  dashboardSummaryRows(signal?: AbortSignal): Promise<DashboardSummaryReportSource[]> {
    return request<DashboardSummaryReportSource[]>('/dashboard/summary/report-rows', { signal });
  },
  previewDashboardSummary(
    sources: DashboardSummaryReportSource[],
    from: string,
    to: string,
    signal?: AbortSignal,
  ): Promise<DashboardSummaryReportMetrics> {
    const query = new URLSearchParams({ from, to });
    return request<DashboardSummaryReportMetrics>(`/dashboard/summary/preview?${query}`, {
      method: 'POST',
      body: JSON.stringify({ sources }),
      signal,
    });
  },
  saveDashboardLayout(
    input: Pick<
      DashboardLayout,
      'revision' | 'order' | 'hidden' | 'builtin_settings' | 'summary_settings'
    >,
  ): Promise<DashboardLayout> {
    return request<DashboardLayout>('/dashboard/layout', {
      method: 'PUT',
      body: JSON.stringify(input),
    });
  },
  dashboardBreakdown(
    metric: BuiltinMetric,
    from: string,
    to: string,
    aggregate: BuiltinBlockConfig['aggregate'],
    signal?: AbortSignal,
  ): Promise<DashboardBreakdown> {
    const query = new URLSearchParams({ from, to, aggregate });
    return request<DashboardBreakdown>(`/dashboard/breakdowns/${metric}?${query}`, { signal });
  },
  saveDashboardBlock(
    revision: number,
    config: WidgetConfig,
    id?: number,
  ): Promise<DashboardLayout> {
    return request<DashboardLayout>(id ? `/dashboard/blocks/${id}` : '/dashboard/blocks', {
      method: id ? 'PUT' : 'POST',
      body: JSON.stringify({ revision, config }),
    });
  },
  deleteDashboardBlock(id: number, revision: number): Promise<DashboardLayout> {
    return request<DashboardLayout>(`/dashboard/blocks/${id}?revision=${revision}`, {
      method: 'DELETE',
    });
  },
  previewDashboardBlock(config: WidgetConfig, from: string, to: string): Promise<WidgetResult> {
    return request<WidgetResult>(`/dashboard/preview?${new URLSearchParams({ from, to })}`, {
      method: 'POST',
      body: JSON.stringify(config),
    });
  },

  createDormitory(input: CreateDormitoryInput): Promise<Dormitory> {
    return request<Dormitory>('/dormitories', { method: 'POST', body: JSON.stringify(input) });
  },

  updateDormitory(
    id: string,
    input: { name?: string; client_name?: string; is_archived?: boolean },
  ): Promise<Dormitory> {
    return request<Dormitory>(`/dormitories/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(input),
    });
  },

  /** Назначить (`curatorId`) или снять (`null`) курирующего коменданта. */
  putDormitoryCurator(id: string, curatorId: number | null): Promise<Dormitory> {
    return request<Dormitory>(`/dormitories/${encodeURIComponent(id)}/curator`, {
      method: 'PUT',
      body: JSON.stringify({ curator_id: curatorId }),
    });
  },

  /** Активные коменданты организации — кандидаты в кураторы общежития. */
  curatorCandidates(id: string, signal?: AbortSignal): Promise<CuratorCandidate[]> {
    return request<CuratorCandidate[]>(
      `/dormitories/${encodeURIComponent(id)}/curator-candidates`,
      { signal },
    );
  },

  reportTemplates(signal?: AbortSignal): Promise<ReportTemplate[]> {
    return request<ReportTemplate[]>('/report-templates', { signal });
  },

  reportTemplate(id: number, signal?: AbortSignal): Promise<ReportTemplateDetail> {
    return request<ReportTemplateDetail>(`/report-templates/${id}`, { signal });
  },

  saveReportTemplate(dormitoryId: string, name: string): Promise<ReportTemplate> {
    return request<ReportTemplate>('/report-templates', {
      method: 'POST',
      body: JSON.stringify({ name, dormitory_id: Number(dormitoryId) }),
    });
  },

  deleteReportTemplate(templateId: number): Promise<void> {
    return request<void>(`/report-templates/${templateId}`, { method: 'DELETE' });
  },

  dormitory(id: string, signal?: AbortSignal): Promise<Dormitory> {
    return request<Dormitory>(`/dormitories/${encodeURIComponent(id)}`, { signal });
  },

  report(
    id: string,
    from: string,
    to: string,
    signal?: AbortSignal,
    paging?: TablePageOptions,
  ): Promise<DormitoryReport & { page?: number; total?: number; outline?: ReportRow[] }> {
    const query = tableQuery({ from, to }, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/report${query}`, {
      signal,
    });
  },

  hostelPlaces(
    id: string,
    from: string,
    to: string,
    signal?: AbortSignal,
    paging?: TablePageOptions,
  ): Promise<HostelPlaces & { page?: number; total?: number; page_size?: number }> {
    const query = tableQuery({ from, to }, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/hostels${query}`, {
      signal,
    });
  },

  residents(
    id: string,
    month: string,
    signal?: AbortSignal,
    paging?: TablePageOptions,
    range?: { from: string; to: string },
  ): Promise<ResidentsResponse & { total?: number; page?: number }> {
    const query = tableQuery({ month: `${month}-01`, ...range }, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/residents${query}`, {
      signal,
    });
  },

  residentsOnDay(
    id: string,
    day: string,
    paging: TablePageOptions,
    signal?: AbortSignal,
  ): Promise<ResidentHistoryPage> {
    const query = tableQuery({ day }, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/residents/history${query}`, { signal });
  },

  createResident(id: string): Promise<Resident> {
    return request<Resident>(`/dormitories/${encodeURIComponent(id)}/residents`, {
      method: 'POST',
    });
  },

  updateResident(
    id: string,
    residentId: number,
    month: string,
    field: ResidentField,
    value: string | number | null,
  ): Promise<Resident> {
    const query = new URLSearchParams({ month: `${month}-01` });
    return request<Resident>(
      `/dormitories/${encodeURIComponent(id)}/residents/${residentId}?${query}`,
      { method: 'PATCH', body: JSON.stringify({ [field]: value }) },
    );
  },

  registerResidentPayment(
    id: string,
    residentId: number,
    kind: PaymentKind,
    checkColumns = true,
    previewOnly = false,
  ): Promise<ResidentPaymentResult | PaymentColumnsRequired> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/residents/${residentId}/payments/${kind}`,
      {
        method: 'POST',
        body: JSON.stringify({
          check_columns: checkColumns,
          ...(previewOnly && { preview_only: true }),
        }),
      },
    );
  },

  transferColumns(
    id: string,
    route: TransferColumnRoute,
    signal?: AbortSignal,
  ): Promise<TransferColumnChoice[]> {
    return request(transferColumnPath(id, route), { signal });
  },

  saveTransferColumns(
    id: string,
    route: TransferColumnRoute,
    mappings: Record<number, number | null>,
  ): Promise<void> {
    return request(transferColumnPath(id, route), {
      method: 'PUT',
      body: JSON.stringify({ mappings }),
    });
  },

  previewResidentTransfer(
    id: string,
    residentId: number,
    targetId: number,
    month: string,
    signal?: AbortSignal,
  ): Promise<ResidentTransferPreview> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/residents/${residentId}/transfer/preview`,
      {
        method: 'POST',
        body: JSON.stringify({ target_dormitory_id: targetId, month: `${month}-01` }),
        signal,
      },
    );
  },

  transferResident(
    id: string,
    residentId: number,
    targetId: number,
    month: string,
    previewToken: string,
    confirmLoss: boolean,
    fields: { reason: string; departure_date: string },
  ): Promise<{ outflow_id: number; inflow_id: number }> {
    return request(`/dormitories/${encodeURIComponent(id)}/residents/${residentId}/transfer`, {
      method: 'POST',
      body: JSON.stringify({
        target_dormitory_id: targetId,
        month: `${month}-01`,
        preview_token: previewToken,
        confirm_loss: confirmLoss,
        ...fields,
      }),
    });
  },

  previewResidentOutflow(
    id: string,
    residentId: number,
    signal?: AbortSignal,
  ): Promise<ResidentOutflowPreview> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/residents/${residentId}/outflow/preview`,
      {
        method: 'POST',
        signal,
      },
    );
  },

  moveResidentToOutflow(
    id: string,
    residentId: number,
    previewToken: string,
    confirmLoss: boolean,
    fields: { reason?: string; departure_date?: string } = {},
  ): Promise<OutflowRow> {
    return request(`/dormitories/${encodeURIComponent(id)}/residents/${residentId}/outflow`, {
      method: 'POST',
      body: JSON.stringify({ preview_token: previewToken, confirm_loss: confirmLoss, ...fields }),
    });
  },

  outflowFields(id: string, signal?: AbortSignal): Promise<OutflowFields> {
    return request(`/dormitories/${encodeURIComponent(id)}/outflow/fields`, { signal });
  },

  inflow(
    id: string,
    from: string,
    to: string,
    options: TablePageOptions,
    signal?: AbortSignal,
  ): Promise<TablePage<InflowRow>> {
    const query = tableQuery({ from, to }, options);
    return request(`/dormitories/${encodeURIComponent(id)}/inflow${query}`, {
      signal,
    });
  },

  createInflowRow(id: string): Promise<InflowRow> {
    return request<InflowRow>(`/dormitories/${encodeURIComponent(id)}/inflow`, {
      method: 'POST',
    });
  },

  previewInflowAction(
    id: string,
    rowId: number,
    action: InflowAction,
    signal?: AbortSignal,
  ): Promise<InflowActionPreview> {
    return request(`/dormitories/${encodeURIComponent(id)}/inflow/${rowId}/${action}/preview`, {
      method: 'POST',
      signal,
    });
  },

  inflowEntryForm(id: string, month: string, signal?: AbortSignal): Promise<InflowEntryForm> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/inflow/entry-form?${new URLSearchParams({ month })}`,
      { signal },
    );
  },

  createInflowEntry(
    id: string,
    payload: {
      employee_id: string;
      month: string;
      schema_token: string;
      values: Record<string, CellValue>;
    },
  ): Promise<InflowRow> {
    return request(`/dormitories/${encodeURIComponent(id)}/inflow/entries`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  correctTransferDeparture(
    id: string,
    rowId: number,
    previewToken: string,
    departureDate: string,
  ): Promise<void> {
    return request(`/dormitories/${encodeURIComponent(id)}/inflow/${rowId}/transfer-departure`, {
      method: 'PATCH',
      body: JSON.stringify({ preview_token: previewToken, departure_date: departureDate }),
    });
  },

  processInflow(
    id: string,
    rowId: number,
    action: InflowAction,
    previewToken: string,
    fields: {
      reason?: string;
      departure_date?: string;
      settlement_date?: string;
      hostel_id?: number | null;
    } = {},
  ): Promise<InflowActionResponse> {
    return request(`/dormitories/${encodeURIComponent(id)}/inflow/${rowId}/${action}`, {
      method: 'POST',
      body: JSON.stringify({ preview_token: previewToken, ...fields }),
    });
  },

  updateInflowRow(
    id: string,
    rowId: number,
    field: InflowField,
    value: string | number | null,
  ): Promise<InflowRow> {
    return request<InflowRow>(`/dormitories/${encodeURIComponent(id)}/inflow/${rowId}`, {
      method: 'PATCH',
      body: JSON.stringify({ [field]: value }),
    });
  },

  previewSettlementCancellation(
    id: string,
    rowId: number,
    signal?: AbortSignal,
  ): Promise<SettlementCancellationPreview> {
    return request(
      `/dormitories/${encodeURIComponent(id)}/inflow/${rowId}/settlement/cancel/preview`,
      {
        method: 'POST',
        signal,
      },
    );
  },
  cancelInflowSettlement(id: string, rowId: number, previewToken: string): Promise<InflowRow> {
    return request(`/dormitories/${encodeURIComponent(id)}/inflow/${rowId}/settlement/cancel`, {
      method: 'POST',
      body: JSON.stringify({ preview_token: previewToken }),
    });
  },

  outflow(
    id: string,
    from: string,
    to: string,
    signal?: AbortSignal,
    paging?: TablePageOptions,
  ): Promise<TablePage<OutflowRow> | OutflowRow[]> {
    const query = tableQuery({ from, to }, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/outflow${query}`, {
      signal,
    });
  },

  createOutflowRow(id: string): Promise<OutflowRow> {
    return request<OutflowRow>(`/dormitories/${encodeURIComponent(id)}/outflow`, {
      method: 'POST',
    });
  },

  updateOutflowRow(
    id: string,
    rowId: number,
    field: OutflowField,
    value: string | null,
  ): Promise<OutflowRow> {
    return request<OutflowRow>(`/dormitories/${encodeURIComponent(id)}/outflow/${rowId}`, {
      method: 'PATCH',
      body: JSON.stringify({ [field]: value }),
    });
  },

  previewOutflowEviction(
    id: string,
    rowId: number,
    signal?: AbortSignal,
  ): Promise<{ preview_token: string }> {
    return request(`/dormitories/${encodeURIComponent(id)}/outflow/${rowId}/evict/preview`, {
      method: 'POST',
      signal,
    });
  },

  evictOutflowEmployee(id: string, rowId: number, previewToken: string): Promise<OutflowRow> {
    return request(`/dormitories/${encodeURIComponent(id)}/outflow/${rowId}/evict`, {
      method: 'POST',
      body: JSON.stringify({ preview_token: previewToken }),
    });
  },

  payments(
    id: string,
    kind: PaymentKind,
    from: string,
    to: string,
    signal?: AbortSignal,
    paging?: TablePageOptions,
  ): Promise<TablePage<PaymentRow> | PaymentRow[]> {
    const query = tableQuery(from && to ? { from, to } : {}, paging);
    return request(`/dormitories/${encodeURIComponent(id)}/payments/${kind}${query}`, {
      signal,
    });
  },

  createPaymentRow(id: string, kind: PaymentKind): Promise<PaymentRow> {
    return request<PaymentRow>(`/dormitories/${encodeURIComponent(id)}/payments/${kind}`, {
      method: 'POST',
    });
  },

  updatePaymentRow(
    id: string,
    kind: PaymentKind,
    rowId: number,
    field: PaymentField,
    value: string | null,
  ): Promise<PaymentRow> {
    return request<PaymentRow>(`/dormitories/${encodeURIComponent(id)}/payments/${kind}/${rowId}`, {
      method: 'PATCH',
      body: JSON.stringify({ [field]: value }),
    });
  },

  clearPaymentRows(id: string, kind: PaymentKind): Promise<void> {
    return request<void>(`/dormitories/${encodeURIComponent(id)}/payments/${kind}`, {
      method: 'DELETE',
    });
  },

  createHostel(
    id: string,
    name: string,
    month: string,
    rows?: HostelRow[],
  ): Promise<{ id: number; name: string }> {
    return request<{ id: number; name: string }>(`/dormitories/${encodeURIComponent(id)}/hostels`, {
      method: 'POST',
      body: JSON.stringify({ name, month, rows }),
    });
  },

  hostelSettings(id: string, month: string, signal?: AbortSignal): Promise<HostelSettings> {
    return request(`/dormitories/${encodeURIComponent(id)}/hostels/settings?month=${month}`, {
      signal,
    });
  },

  hostelReportSources(id: string, signal?: AbortSignal): Promise<Pick<ReportRow, 'id' | 'name'>[]> {
    return request(`/dormitories/${encodeURIComponent(id)}/hostels/report-sources`, { signal });
  },

  updateHostelSettings(
    id: string,
    hostelId: number,
    month: string,
    name: string,
    rows: HostelRow[],
    version: number,
  ): Promise<void> {
    return request(`/dormitories/${encodeURIComponent(id)}/hostels/${hostelId}/settings`, {
      method: 'PUT',
      body: JSON.stringify({ name, month, rows, version }),
    });
  },

  hostelTemplate(
    id: string,
    templateId: number,
  ): Promise<{ rows: HostelRow[]; warnings: Record<string, string> }> {
    return request(`/dormitories/${encodeURIComponent(id)}/hostels/templates/${templateId}`);
  },

  saveHostelTemplate(
    id: string,
    name: string,
    rows: HostelRow[],
  ): Promise<{ id: number; name: string }> {
    return request(`/dormitories/${encodeURIComponent(id)}/hostels/templates`, {
      method: 'POST',
      body: JSON.stringify({ name, rows }),
    });
  },

  removeHostel(id: string, hostelId: number, month: string): Promise<void> {
    const query = new URLSearchParams({ month });
    return request<void>(`/dormitories/${encodeURIComponent(id)}/hostels/${hostelId}?${query}`, {
      method: 'DELETE',
    });
  },

  renameHostel(id: string, hostelId: number, name: string, version: number): Promise<void> {
    return request(`/dormitories/${encodeURIComponent(id)}/hostels/${hostelId}/name`, {
      method: 'PATCH',
      body: JSON.stringify({ name, version }),
    });
  },

  restoreHostel(id: string, hostelId: number, version: number): Promise<void> {
    const query = new URLSearchParams({ version: String(version) });
    return request(`/dormitories/${encodeURIComponent(id)}/hostels/${hostelId}/restore?${query}`, {
      method: 'POST',
    });
  },

  saveHostelCell(
    id: string,
    hostelId: number,
    date: string,
    field: string,
    value: number | null,
  ): Promise<void> {
    return request<void>(
      `/dormitories/${encodeURIComponent(id)}/hostels/${hostelId}/cells/${date}/${field}`,
      {
        method: 'PUT',
        body: JSON.stringify({ value }),
      },
    );
  },

  createReportRow(
    id: string,
    name: string,
    formula: string | null,
    link?: ReportLink | null,
    displayPercent?: boolean,
  ): Promise<ReportRow> {
    return request<ReportRow>(`/dormitories/${encodeURIComponent(id)}/report/rows`, {
      method: 'POST',
      body: JSON.stringify({ name, formula, link, display_percent: displayPercent }),
    });
  },

  updateReportRow(
    id: string,
    rowId: number,
    name: string,
    formula: string | null,
    link?: ReportLink | null,
    displayPercent?: boolean,
  ): Promise<ReportRow> {
    return request<ReportRow>(`/dormitories/${encodeURIComponent(id)}/report/rows/${rowId}`, {
      method: 'PATCH',
      body: JSON.stringify({ name, formula, link, display_percent: displayPercent }),
    });
  },

  moveReportRow(id: string, rowId: number, direction: 'up' | 'down'): Promise<ReportRow> {
    return request<ReportRow>(`/dormitories/${encodeURIComponent(id)}/report/rows/${rowId}/move`, {
      method: 'PATCH',
      body: JSON.stringify({ direction }),
    });
  },

  deleteReportRow(id: string, rowId: number): Promise<void> {
    return request<void>(`/dormitories/${encodeURIComponent(id)}/report/rows/${rowId}`, {
      method: 'DELETE',
    });
  },

  tableZoom(viewKey: string, signal: AbortSignal): Promise<{ percent: number }> {
    return request<{ percent: number }>(`/${viewKey}/zoom`, { signal });
  },

  saveTableZoom(viewKey: string, percent: number): Promise<{ percent: number }> {
    return sendRequest<{ percent: number }>(`/${viewKey}/zoom`, {
      method: 'PUT',
      body: JSON.stringify({ percent }),
      keepalive: true,
    });
  },

  saveReportCell(id: string, rowId: number, date: string, value: string): Promise<void> {
    return request<void>(
      `/dormitories/${encodeURIComponent(id)}/report/rows/${rowId}/cells/${date}`,
      { method: 'PUT', body: JSON.stringify({ value }) },
    );
  },

  saveReportCells(
    id: string,
    cells: { row_id: number; report_date: string; value: string }[],
  ): Promise<void> {
    return request<void>(`/dormitories/${encodeURIComponent(id)}/report/cells`, {
      method: 'PUT',
      body: JSON.stringify({ cells }),
    });
  },

  /** Активные непрочитанные объявления платформы. Только чтение. */
  getAnnouncements(signal?: AbortSignal): Promise<PlatformAnnouncement[]> {
    return request<PlatformAnnouncement[]>('/platform/announcements', { signal });
  },

  /** Отметить объявление прочитанным: оно больше не показывается пользователю. */
  markAnnouncementRead(id: number): Promise<void> {
    return request<void>(`/platform/announcements/${id}/read`, { method: 'POST' });
  },
};

/** Интерфейс одной строки реестра объявлений платформы (форма основного API). */
export interface PlatformAnnouncement {
  id: number;
  title: string;
  text: string;
  published_at: string | null;
  expires_at: string | null;
  is_active: boolean;
  author_id: number | null;
  organization_id: number | null;
  created_at: string;
  updated_at: string;
}

/** Адрес шаблона импорта: скачивание идёт навигацией браузера, без `fetch`. */
export function placesImportTemplateUrl(id: string, month: string): string {
  const query = new URLSearchParams({ month: `${month}-01` });
  return `/api/dormitories/${encodeURIComponent(id)}/hostels/import/template?${query}`;
}

/** Адрес счёта на скачивание: файл отдаётся вложением, ссылкой. */
export function invoiceFileUrl(id: number): string {
  return `/api/billing/invoices/${id}/file`;
}

/** Адрес акта на скачивание. До оплаты ручка отвечает 404, поэтому ссылку даёт `has_act`. */
export function invoiceActFileUrl(id: number): string {
  return `/api/billing/invoices/${id}/act-file`;
}

/** Тело ответа разбора: по нему экран отличает результат от обычной ошибки. */
function isPlacesImportResult(body: unknown): body is PlacesImportResult {
  return (
    !!body &&
    typeof body === 'object' &&
    'import_id' in body &&
    'status' in body &&
    'errors' in body
  );
}

/**
 * Загрузка файла импорта «Размещение персонала».
 *
 * Отдельная функция на `XMLHttpRequest`, а не `request()`: тот жёстко ставит
 * `Content-Type: application/json` и не умеет показывать прогресс выгрузки.
 * Ответ 422 с телом разбора — не ошибка запроса, а результат: экран берёт из
 * него список ошибок, поэтому такое тело возвращается как обычный результат,
 * а `ApiError` летит только на настоящие отказы (размер, тип, доступ).
 */
export function uploadPlacesImport(
  id: string,
  file: File,
  onProgress: (percent: number) => void,
  onUploaded?: () => void,
): Promise<PlacesImportResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `/api/dormitories/${encodeURIComponent(id)}/hostels/import`);
    // Cookie сессии — единственное хранилище токена, как и в `request()`.
    xhr.withCredentials = true;
    xhr.responseType = 'json';
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
    // Файл ушёл: сервер ещё разбирает его, и это уже неопределённый этап.
    xhr.upload.onload = () => {
      onProgress(100);
      onUploaded?.();
    };
    xhr.onerror = () => reject(new ApiError(0, 'Не удалось отправить файл. Проверьте соединение.'));
    xhr.onabort = () => reject(new ApiError(0, 'Загрузка файла отменена.'));
    xhr.onload = () => {
      const body: unknown = xhr.response;
      if ((xhr.status === 200 || xhr.status === 422) && isPlacesImportResult(body)) {
        resolve(body);
        return;
      }
      const message = errorText(xhr.status, body);
      if (xhr.status === 403 && message === ACTIVATION_REQUIRED_DETAIL) {
        notifyActivationRequired();
      }
      if (xhr.status === 403 && message === MEMBER_ACCESS_DISABLED_DETAIL) {
        notifyAccessDisabled();
      }
      // Тот же 403 у закрытого кабинета: разбор отказов здесь свой, потому что
      // `uploadPlacesImport` идёт мимо `request()`.
      if (xhr.status === 403 && message === TRIAL_EXPIRED_DETAIL) {
        notifyTrialExpired();
      }
      reject(new ApiError(xhr.status, message));
    };
    const form = new FormData();
    form.append('file', file);
    xhr.send(form);
  });
}

/** Применить разобранное задание: месяц из файла заменяется целиком. */
export function confirmPlacesImport(id: string, importId: number): Promise<PlacesImportApplied> {
  return request<PlacesImportApplied>(
    `/dormitories/${encodeURIComponent(id)}/hostels/import/${importId}/confirm`,
    { method: 'POST' },
  );
}
