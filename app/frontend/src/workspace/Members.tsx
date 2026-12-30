import { useEffect, useRef, useState } from 'react';
import { ResizableTable } from '../components/ResizableTable';
import { useUnsavedChanges } from '../components/useUnsavedChanges';
import type { FormEvent } from 'react';

import { api, ApiError } from '../api/client';
import type { OrganizationMember, RoleOption } from '../api/client';
import { canEdit as canEditPermission, useExchangePermissions } from '../auth/exchangePermissions';
import { useSession } from '../auth/SessionProvider';
import { useSubscription } from '../auth/SubscriptionProvider';
import { useTrial } from '../auth/TrialProvider';
import styles from './Workspace.module.css';

/**
 * Роль владельца. Владелец есть в списке участников, но места не занимает:
 * `max_members` — «сколько сотрудников, кроме владельца».
 */
const OWNER_ROLE = 'owner';

function preferredRoleId(options: RoleOption[]): number | null {
  const manager = options.find((option) => option.name === 'Менеджер');
  return manager?.id ?? options[0]?.id ?? null;
}

const STATUS_ACTIVE = 'Активирован';
const STATUS_INVITED = 'Приглашение отправлено';
const STATUS_DEACTIVATED = 'Доступ отключён';
const PRESENCE_REFRESH_MS = 30_000;
const PRESENCE_LABELS = {
  online: 'Онлайн',
  offline: 'Офлайн',
  unknown: 'Статус присутствия неизвестен',
};

function statusLabel(member: OrganizationMember): string {
  if (member.is_deactivated) return STATUS_DEACTIVATED;
  return member.is_active ? STATUS_ACTIVE : STATUS_INVITED;
}

function PresenceDot({ online }: { online: boolean | null }): JSX.Element {
  const presence = online === null ? 'unknown' : online ? 'online' : 'offline';
  return (
    <span
      className={styles['member-presence']}
      data-presence={presence}
      role="img"
      aria-label={PRESENCE_LABELS[presence]}
      title={PRESENCE_LABELS[presence]}
    />
  );
}

export function Members(): JSX.Element {
  const { user } = useSession();
  return <OrganizationMembers key={user?.email} />;
}

/**
 * Сотрудники организации: список участников, смена роли и форма приглашения.
 *
 * Роль — это право: сервер пускает к смене роли и приглашению только `owner`/
 * `admin` (`EDIT_ROLES`), а экран прячет управление у остальных. Владельца и
 * собственную роль менять нельзя — сервер отвечает `403`, и эти строки
 * показываются текстом без кнопки. Текст ошибки с сервера печатается дословно,
 * как и на форме приглашения.
 */
function OrganizationMembers(): JSX.Element {
  const { user } = useSession();
  const permissions = useExchangePermissions();
  const { state: trial } = useTrial();
  const { state: subscription } = useSubscription();
  const [members, setMembers] = useState<OrganizationMember[]>([]);
  const [roles, setRoles] = useState<RoleOption[] | null>(null);
  const [defaultRoleId, setDefaultRoleId] = useState<number | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'not-linked' | 'error'>('loading');
  const [onlineMembers, setOnlineMembers] = useState<ReadonlySet<number> | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [roleId, setRoleId] = useState<number | null>(null);
  // Смена роли в строке: одно редактирование за раз, как и один запрос.
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draftRoleId, setDraftRoleId] = useState<number | null>(null);
  const [savingId, setSavingId] = useState<number | null>(null);
  const [roleError, setRoleError] = useState('');
  const [roleSavedId, setRoleSavedId] = useState<number | null>(null);
  const editButtonRefs = useRef<Map<number, HTMLButtonElement>>(new Map());
  const canManage = canEditPermission(permissions, 'members');
  useUnsavedChanges(!!email || !!fullName || roleId !== defaultRoleId || editingId !== null);
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState('');
  const [sendError, setSendError] = useState('');
  // Повторная отправка приглашения: состояния по строке, чтобы отправка одной
  // строки не блокировала кнопки соседних.
  const [resending, setResending] = useState<ReadonlySet<number>>(() => new Set());
  const [resendResults, setResendResults] = useState<
    Record<number, { ok: boolean; message: string }>
  >({});
  const resendingRef = useRef<Set<number>>(new Set());
  // Деактивация и активация строки: состояние по строке, чтобы запрос одной
  // строки не блокировал кнопки соседних.
  const [accessing, setAccessing] = useState<ReadonlySet<number>>(() => new Set());
  const [accessErrors, setAccessErrors] = useState<Record<number, string>>({});
  const accessingRef = useRef<Set<number>>(new Set());
  // 409 по пределу мест сервер помечает заголовком `X-Member-Limit`: текст
  // показывает та же плашка, а признак отличает этот отказ от конфликта по email.
  const [limitError, setLimitError] = useState(false);
  const inFlight = useRef(false);
  const emailRef = useRef<HTMLInputElement>(null);
  const fullNameRef = useRef<HTMLInputElement>(null);
  // Куда вернуть фокус после отправки: пока идёт запрос, кнопка задизейблена и
  // фокус с неё слетает на `<body>`.
  const focusAfterSend = useRef<'email' | 'full_name' | null>(null);

  /**
   * Предел мест: готовое число из `/api/tariffs/current` (`member_limit` —
   * `max_members` тарифа плюс докупленные места) либо пробный предел из
   * `/api/trial`; `null` — предела нет (и на тарифе, и на пробном периоде он
   * может быть не задан). Считает его сервер (`app/subscription.py`) и отказывает
   * он тоже сам — здесь число нужно только для подсказки и счётчика, а не для
   * проверки.
   *
   * Экран не складывает `max_members` и `extra_seats` сам: `?? null`/`?? 0`
   * стоят только на случай сервера без этих полей, и тогда подсказки о пределе
   * нет вовсе — показать посчитанное по-своему число было бы хуже.
   */
  const tariff = subscription?.tariff ?? null;
  const memberLimit = tariff
    ? (subscription?.member_limit ?? null)
    : trial?.is_active
      ? trial.member_limit
      : null;
  // Докупленные места нужны только для разбивки в подсказке, а не для счёта.
  const extraSeats = tariff ? (subscription?.extra_seats ?? 0) : 0;
  // Место занимает сотрудник, а не владелец: сервер считает предел по
  // `_employee_count` (`role != 'owner'`), а владелец в списке участников есть.
  // Счёт по длине списка врал бы в обе стороны — писал «мест нет», когда одно
  // свободно, и «6 из 5» на пяти местах.
  const seatsUsed = members.filter(
    (member) => member.role !== OWNER_ROLE && !member.is_deactivated,
  ).length;
  const seatsFull = memberLimit !== null && seatsUsed >= memberLimit;

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    void api
      .members(controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setMembers(value);
        setStatus('ready');
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        // 404 — пользователь не привязан к организации: форма приглашения тут
        // не поможет, поэтому состояние отдельное от сбоя загрузки.
        setStatus(error instanceof ApiError && error.status === 404 ? 'not-linked' : 'error');
      });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (!canManage) return;
    const controller = new AbortController();
    void api.roleOptions(controller.signal).then(
      (options) => {
        if (controller.signal.aborted) return;
        setRoles(options);
        const initial = preferredRoleId(options);
        setDefaultRoleId(initial);
        setRoleId((current) => current ?? initial);
      },
      () => {
        if (controller.signal.aborted) return;
        setRoles([]);
        setDefaultRoleId(null);
      },
    );
    return () => controller.abort();
  }, [canManage, attempt]);

  useEffect(() => {
    if (status !== 'ready') return;
    let request: AbortController | null = null;

    function refresh(): void {
      if (request || document.visibilityState === 'hidden') return;
      const controller = new AbortController();
      request = controller;
      void api
        .organizationPresence(controller.signal)
        .then(({ online_member_ids }) => {
          if (!controller.signal.aborted) setOnlineMembers(new Set(online_member_ids));
        })
        .catch(() => {
          if (!controller.signal.aborted) setOnlineMembers(null);
        })
        .finally(() => {
          if (request === controller) request = null;
        });
    }

    function onVisibilityChange(): void {
      if (document.visibilityState === 'hidden') {
        request?.abort();
        request = null;
        return;
      }
      refresh();
    }

    refresh();
    const timer = window.setInterval(refresh, PRESENCE_REFRESH_MS);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      request?.abort();
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [status]);

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (inFlight.current) return;
    if (roleId === null) return;
    inFlight.current = true;
    setSending(true);
    setSent('');
    setSendError('');
    setLimitError(false);
    try {
      const created = await api.inviteMember({ email, full_name: fullName, role_id: roleId });
      setMembers((current) => [...current, created]);
      setEmail('');
      setFullName('');
      setRoleId(defaultRoleId);
      setSent(`Приглашение отправлено на ${created.email}.`);
      focusAfterSend.current = 'email';
    } catch (error) {
      setSendError(inviteErrorMessage(error));
      setLimitError(error instanceof ApiError && error.memberLimit);
      focusAfterSend.current = fieldForError(error);
    } finally {
      inFlight.current = false;
      setSending(false);
      const target = focusAfterSend.current;
      focusAfterSend.current = null;
      // Кадр нужен потому, что сразу после `setSending(false)` поля ещё
      // задизейблены, а задизейбленный элемент фокус не принимает.
      window.requestAnimationFrame(() => {
        const field = target === 'full_name' ? fullNameRef.current : emailRef.current;
        field?.focus({ preventScroll: true });
      });
    }
  }

  function startEdit(member: OrganizationMember): void {
    // Пока идёт сохранение, соседнюю строку не открываем: иначе успех или отказ
    // первого сохранения закроет или испортит редактор второй строки.
    if (savingId !== null) return;
    const options = roles ?? [];
    const current =
      member.role_id !== null && options.some((option) => option.id === member.role_id)
        ? member.role_id
        : preferredRoleId(options);
    if (current === null) return;
    setEditingId(member.id);
    setDraftRoleId(current);
    setRoleError('');
    setRoleSavedId(null);
  }

  function cancelEdit(memberId: number): void {
    if (savingId !== null) return;
    setEditingId(null);
    setRoleError('');
    // Фокус возвращается на «Изменить роль» той же строки: кнопка пропадала из
    // DOM на время правки, и без этого фокус уехал бы на `<body>`.
    window.requestAnimationFrame(() => {
      editButtonRefs.current.get(memberId)?.focus({ preventScroll: true });
    });
  }

  async function saveRole(member: OrganizationMember): Promise<void> {
    if (savingId !== null || draftRoleId === null) return;
    setSavingId(member.id);
    setRoleError('');
    setRoleSavedId(null);
    try {
      const updated = await api.updateMemberRole(member.id, draftRoleId);
      setMembers((current) => current.map((row) => (row.id === updated.id ? updated : row)));
      setEditingId(null);
      setRoleSavedId(updated.id);
    } catch (error) {
      // Режим остаётся открытым: пользователь видит текст сервера под контролами
      // и может повторить или отменить, не выбирая роль заново.
      setRoleError(roleErrorMessage(error));
    } finally {
      setSavingId(null);
    }
  }

  async function resendMemberInvitation(member: OrganizationMember): Promise<void> {
    if (resendingRef.current.has(member.id)) return;
    resendingRef.current.add(member.id);
    setResending(new Set(resendingRef.current));
    setResendResults((current) => {
      const next = { ...current };
      delete next[member.id];
      return next;
    });
    try {
      await api.resendInvitation(member.id);
      setResendResults((current) => ({
        ...current,
        [member.id]: {
          ok: true,
          message: `Приглашение отправлено ещё раз на ${member.email}.`,
        },
      }));
    } catch (error) {
      setResendResults((current) => ({
        ...current,
        [member.id]: {
          ok: false,
          message: messageFor(
            error,
            'Не удалось отправить приглашение. Проверьте соединение и попробуйте ещё раз.',
          ),
        },
      }));
    } finally {
      resendingRef.current.delete(member.id);
      setResending(new Set(resendingRef.current));
    }
  }

  async function changeMemberAccess(member: OrganizationMember): Promise<void> {
    if (accessingRef.current.has(member.id)) return;
    const deactivating = !member.is_deactivated;
    if (
      deactivating &&
      !window.confirm(
        `Деактивировать сотрудника «${member.full_name}»? Он потеряет доступ к кабинету.`,
      )
    ) {
      return;
    }
    accessingRef.current.add(member.id);
    setAccessing(new Set(accessingRef.current));
    setAccessErrors((current) => {
      const next = { ...current };
      delete next[member.id];
      return next;
    });
    try {
      const updated = deactivating
        ? await api.deactivateMember(member.id)
        : await api.activateMember(member.id);
      setMembers((current) => current.map((row) => (row.id === updated.id ? updated : row)));
    } catch (error) {
      setAccessErrors((current) => ({
        ...current,
        [member.id]: messageFor(
          error,
          'Не удалось изменить доступ. Проверьте соединение и попробуйте ещё раз.',
        ),
      }));
    } finally {
      accessingRef.current.delete(member.id);
      setAccessing(new Set(accessingRef.current));
    }
  }

  // Плашка успеха стоит над таблицей и берёт ФИО и роль из уже обновлённой строки.
  const savedMember =
    roleSavedId === null ? undefined : members.find((member) => member.id === roleSavedId);

  return (
    <section aria-labelledby="members-title" data-testid="members-page">
      <div className="page-head">
        <div>
          <p className={styles.eyebrow}>Рабочее пространство</p>
          <h1 id="members-title" tabIndex={-1}>
            Сотрудники
          </h1>
          <p className={styles.subtitle}>Участники организации и их роли</p>
        </div>
      </div>

      {status === 'loading' && (
        <p className={styles['view-note']} role="status" data-testid="members-loading">
          Загружаем сотрудников…
        </p>
      )}

      {status === 'not-linked' && (
        <section
          className={styles['profile-card']}
          aria-labelledby="members-not-linked-title"
          data-testid="members-not-linked"
        >
          <div className={styles['profile-intro']}>
            <div>
              <h2 id="members-not-linked-title">Организация не привязана</h2>
              <p>
                Список сотрудников появится, когда учётная запись будет привязана к организации.
              </p>
            </div>
          </div>
        </section>
      )}

      {status === 'error' && (
        <div className={styles['organization-error']} role="alert" data-testid="members-error">
          <p>Не удалось загрузить список сотрудников.</p>
          <button type="button" onClick={() => setAttempt((value) => value + 1)}>
            Повторить
          </button>
        </div>
      )}

      {status === 'ready' && (
        <>
          {savedMember && (
            <p
              className={`alert alert--ok ${styles['role-success']}`}
              role="status"
              data-testid="member-role-success"
            >
              Роль сохранена: {savedMember.full_name} — {savedMember.role_name}.
            </p>
          )}
          <section
            className="panel"
            aria-labelledby="members-table-title"
            data-testid="members-table"
          >
            <div className={styles['table-heading']}>
              <h2 id="members-table-title">Участники организации</h2>
              <p className={styles['table-meta']} data-testid="members-count">
                {members.length} чел.
              </p>
            </div>
            <div className={styles['table-scroll']}>
              <ResizableTable
                className={`${styles['members-table']} data-table`}
                resizeKey="organization/members"
                columnKeys={['name', 'email', 'role', 'status']}
              >
                <caption className="visually-hidden">Участники организации</caption>
                <thead>
                  <tr>
                    <th scope="col">ФИО</th>
                    <th scope="col">Email</th>
                    <th scope="col">Роль</th>
                    <th scope="col">Статус</th>
                  </tr>
                </thead>
                <tbody>
                  {members.map((member) => {
                    const resendResult = resendResults[member.id];
                    const isResending = resending.has(member.id);
                    const isDeactivated = member.is_deactivated;
                    const isAccessing = accessing.has(member.id);
                    const accessError = accessErrors[member.id];
                    return (
                      <tr
                        key={member.id}
                        data-testid="member-row"
                        className={editingId === member.id ? styles['row-editing'] : undefined}
                      >
                        <td data-testid="member-name">
                          <span className={styles.person}>
                            <PresenceDot
                              online={
                                isDeactivated ? null : (onlineMembers?.has(member.id) ?? null)
                              }
                            />
                            <span>{member.full_name}</span>
                          </span>
                        </td>
                        <td className={styles['muted-cell']} data-testid="member-email">
                          {member.email}
                        </td>
                        <td className={styles['role-cell']}>
                          {editingId === member.id ? (
                            <div className={styles['role-editor']}>
                              <select
                                className={styles['role-select']}
                                data-testid={`member-role-select-${member.id}`}
                                aria-label={`Роль: ${member.full_name}`}
                                value={draftRoleId ?? ''}
                                disabled={savingId === member.id}
                                onChange={(event) => setDraftRoleId(Number(event.target.value))}
                              >
                                {(roles ?? []).map((option) => (
                                  <option key={option.id} value={option.id}>
                                    {option.name}
                                  </option>
                                ))}
                              </select>
                              <div className={styles['role-actions']}>
                                <button
                                  type="button"
                                  className="btn btn--primary btn--compact"
                                  data-testid="member-role-save"
                                  disabled={
                                    savingId === member.id ||
                                    draftRoleId === null ||
                                    draftRoleId === member.role_id
                                  }
                                  aria-busy={savingId === member.id}
                                  onClick={() => void saveRole(member)}
                                >
                                  Сохранить
                                </button>
                                <button
                                  type="button"
                                  className="btn btn--ghost btn--compact"
                                  data-testid="member-role-cancel"
                                  disabled={savingId === member.id}
                                  onClick={() => cancelEdit(member.id)}
                                >
                                  Отмена
                                </button>
                              </div>
                              {roleError && (
                                <p
                                  className={styles['role-error']}
                                  role="alert"
                                  data-testid="member-role-error"
                                >
                                  {roleError}
                                </p>
                              )}
                            </div>
                          ) : (
                            <div className={styles['role-view']}>
                              <span data-testid="member-role">{member.role_name}</span>
                              {canManage &&
                                member.role !== OWNER_ROLE &&
                                member.email !== user?.email && (
                                  <button
                                    type="button"
                                    className={`link-button ${styles['role-edit']}`}
                                    data-testid="member-role-edit"
                                    ref={(element) => {
                                      if (element) editButtonRefs.current.set(member.id, element);
                                      else editButtonRefs.current.delete(member.id);
                                    }}
                                    onClick={() => startEdit(member)}
                                  >
                                    Изменить роль
                                  </button>
                                )}
                            </div>
                          )}
                        </td>
                        <td className={styles['invite-cell']}>
                          <div className={styles['invite-status']}>
                            <span
                              className={`tag ${
                                isDeactivated
                                  ? 'tag--out'
                                  : member.is_active
                                    ? 'tag--ok'
                                    : 'tag--wait'
                              }`}
                              data-testid="member-status"
                              data-active={String(!isDeactivated && member.is_active)}
                              data-deactivated={String(isDeactivated)}
                            >
                              {statusLabel(member)}
                            </span>
                            {canManage &&
                              member.role !== OWNER_ROLE &&
                              member.email !== user?.email &&
                              (isDeactivated ? (
                                <button
                                  type="button"
                                  className="btn btn--ghost btn--compact"
                                  data-testid="member-activate"
                                  disabled={isAccessing}
                                  aria-busy={isAccessing}
                                  onClick={() => void changeMemberAccess(member)}
                                >
                                  Активировать
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="btn btn--ghost btn--compact"
                                  data-testid="member-deactivate"
                                  disabled={isAccessing}
                                  aria-busy={isAccessing}
                                  onClick={() => void changeMemberAccess(member)}
                                >
                                  Деактивировать
                                </button>
                              ))}
                            {!member.is_active && !isDeactivated && canManage && (
                              <button
                                type="button"
                                className="btn btn--ghost btn--compact"
                                data-testid="member-resend-invite"
                                disabled={isResending}
                                aria-busy={isResending}
                                onClick={() => void resendMemberInvitation(member)}
                              >
                                Отправить ещё раз
                              </button>
                            )}
                            {accessError && (
                              <p
                                className={styles['member-access-error']}
                                role="alert"
                                data-testid="member-access-error"
                              >
                                {accessError}
                              </p>
                            )}
                            {resendResult?.ok && (
                              <p
                                className={`${styles['invite-feedback']} ${styles['invite-feedback--ok']}`}
                                role="status"
                                data-testid="member-resend-success"
                              >
                                {resendResult.message}
                              </p>
                            )}
                            {resendResult && !resendResult.ok && (
                              <p
                                className={styles['invite-feedback']}
                                role="alert"
                                data-testid="member-resend-error"
                              >
                                {resendResult.message}
                              </p>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </ResizableTable>
            </div>
          </section>

          {canManage ? (
            <section
              className={`${styles['profile-card']} ${styles['invite-card']}`}
              aria-labelledby="invite-title"
              data-testid="invite-card"
            >
              <div className={styles['profile-intro']}>
                <div>
                  <h2 id="invite-title">Пригласить сотрудника</h2>
                  <p>
                    Мы отправим письмо со ссылкой: по ней сотрудник задаст пароль и войдёт в вашу
                    организацию.
                  </p>
                  {trial?.is_active && !tariff && memberLimit !== null && (
                    // Предел пробного периода задаётся настройкой сервера и может
                    // отсутствовать (`null`): тогда подсказки нет и форма работает
                    // как обычно — своего числа мест фронт не подставляет.
                    <p className={styles['organization-hint']} data-testid="members-seat-limit">
                      На пробном периоде — не больше {memberLimit} сотрудников.
                    </p>
                  )}
                  {tariff && memberLimit !== null && (
                    // Предел тарифа: понижение лимита никого не выгоняет, поэтому
                    // подсказка говорит об этом прямо — иначе счётчик читается как
                    // «лишних уберут». При докупленных местах рядом с пределом
                    // печатается разбивка: числа берутся из ответа сервера, экран
                    // их не складывает.
                    <p
                      className={styles['organization-hint']}
                      data-testid="members-seat-limit"
                      data-limit={memberLimit}
                      data-extra-seats={extraSeats > 0 ? extraSeats : undefined}
                    >
                      {extraSeats > 0 ? (
                        <>
                          Тариф допускает до {memberLimit} сотрудников ({tariff.max_members} по
                          тарифу + {extraSeats} докуплено). Занято {seatsUsed} из {memberLimit}
                        </>
                      ) : (
                        <>
                          Тариф допускает до {memberLimit} сотрудников. Занято {seatsUsed} из{' '}
                          {memberLimit}
                        </>
                      )}
                      {seatsFull
                        ? '. Сотрудники, приглашённые раньше, продолжают работать — предел касается только новых приглашений.'
                        : '.'}
                    </p>
                  )}
                </div>
              </div>
              <form
                className={`${styles['organization-form']} ${styles['invite-form']}`}
                noValidate
                aria-busy={sending}
                onSubmit={(event) => void submit(event)}
              >
                <div className="field">
                  <label className="field__label" htmlFor="invite-email">
                    Email
                  </label>
                  <input
                    className="field__input"
                    id="invite-email"
                    data-testid="invite-email"
                    ref={emailRef}
                    type="email"
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                    maxLength={320}
                    disabled={sending}
                    placeholder="novyi@example.com"
                    aria-describedby="invite-email-hint"
                  />
                  <p className={styles['organization-hint']} id="invite-email-hint">
                    На этот адрес уйдёт письмо-приглашение.
                  </p>
                </div>

                <div className="field">
                  <label className="field__label" htmlFor="invite-full-name">
                    ФИО
                  </label>
                  <input
                    className="field__input"
                    id="invite-full-name"
                    data-testid="invite-full-name"
                    ref={fullNameRef}
                    value={fullName}
                    onChange={(event) => setFullName(event.target.value)}
                    maxLength={255}
                    disabled={sending}
                    placeholder="Например, Петров Пётр"
                  />
                </div>

                <div className="field">
                  <label className="field__label" htmlFor="invite-role">
                    Роль
                  </label>
                  <select
                    className="field__input"
                    id="invite-role"
                    data-testid="member-invite-role"
                    value={roleId ?? ''}
                    onChange={(event) => setRoleId(Number(event.target.value))}
                    disabled={sending || roles === null || roles.length === 0}
                  >
                    {(roles ?? []).map((option) => (
                      <option key={option.id} value={option.id}>
                        {option.name}
                      </option>
                    ))}
                  </select>
                  <p className={styles['organization-hint']} id="invite-role-hint">
                    Роль можно будет изменить в списке сотрудников.
                  </p>
                </div>

                {sent && (
                  <p className="alert alert--ok" role="status" data-testid="invite-success">
                    {sent}
                  </p>
                )}
                {sendError && (
                  <p
                    className="alert alert--error"
                    role="alert"
                    data-testid="invite-error"
                    data-member-limit={
                      limitError ? (memberLimit === null ? 'true' : String(memberLimit)) : undefined
                    }
                  >
                    {sendError}
                  </p>
                )}

                <button
                  className="btn btn--primary"
                  type="submit"
                  disabled={sending || roleId === null || (roles?.length ?? 0) === 0}
                  data-testid="member-invite-submit"
                >
                  {sending ? 'Отправляем…' : 'Пригласить'}
                </button>
              </form>
            </section>
          ) : (
            <p className={styles['invite-forbidden']} data-testid="invite-forbidden">
              Приглашать сотрудников может участник с правом изменения раздела «Сотрудники».
            </p>
          )}
        </>
      )}
    </section>
  );
}

/**
 * Текст ошибки для экрана: 401 — конец сессии (текст отличается от отказа
 * валидации), остальное — ответ сервера дословно, а `fallback` — для не-`ApiError`.
 */
function messageFor(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    return error.status === 401 ? 'Сессия завершилась. Войдите в аккаунт снова.' : error.message;
  }
  return fallback;
}

function inviteErrorMessage(error: unknown): string {
  return messageFor(
    error,
    'Не удалось отправить приглашение. Проверьте соединение и попробуйте ещё раз.',
  );
}

function roleErrorMessage(error: unknown): string {
  return messageFor(error, 'Не удалось изменить роль. Проверьте соединение и попробуйте ещё раз.');
}

/**
 * Куда вернуть фокус при ошибке отправки.
 *
 * Поле определяется по имени в тексте сервера (`email: …`, `full_name: …`), как
 * на странице организации. Если поле не названо (например, 409 про занятый
 * адрес), возвращаемся на первое — там начинается форма.
 */
function fieldForError(error: unknown): 'email' | 'full_name' {
  if (error instanceof ApiError && /(?:^|[\s;])full_name\s*:/i.test(error.message)) {
    return 'full_name';
  }
  return 'email';
}
