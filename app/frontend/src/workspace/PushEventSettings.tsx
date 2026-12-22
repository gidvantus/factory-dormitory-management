import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { api, ApiError } from '../api/client';
import type { PushEmployee, PushEmployeeSettings, PushEventSetting } from '../api/client';
import { userInitials } from './userInitials';
import { WorkspaceIcon } from './WorkspaceIcon';
import styles from './Workspace.module.css';

export const PUSH_EMPLOYEES_ERROR_TEXT =
  'Не удалось загрузить сотрудников. Проверьте соединение и попробуйте ещё раз.';
export const PUSH_SETTINGS_ERROR_TEXT =
  'Не удалось загрузить настройки. Проверьте соединение и попробуйте ещё раз.';
export const PUSH_SETTING_SAVE_ERROR_TEXT =
  'Не удалось сохранить настройки. Проверьте соединение и попробуйте ещё раз.';

const ROLE_LABELS: Record<string, string> = {
  owner: 'Владелец',
  admin: 'Администратор',
  manager: 'Менеджер',
  commandant: 'Комендант',
  member: 'Сотрудник',
};

function roleLabel(role: string): string {
  return ROLE_LABELS[role] ?? role;
}

/**
 * Матрица push-событий сотрудника для владельца организации.
 *
 * Сверху выбор сотрудника, его роль и статус подписки на браузерные пуши —
 * без подписки доставка не сработает, и об этом говорит строка-предупреждение.
 * Ниже список событий роли сотрудника: переключатель и время `HH:MM` в одной
 * строке. Изменение сразу уходит `PUT`; на время запроса строка неактивна,
 * при ошибке показывается `detail` дословно, а контролы возвращаются к
 * значениям до запроса.
 */
export function PushEventSettings(): JSX.Element {
  const [employees, setEmployees] = useState<PushEmployee[]>([]);
  const [employeesLoading, setEmployeesLoading] = useState(true);
  const [employeesError, setEmployeesError] = useState(false);
  const [employeesAttempt, setEmployeesAttempt] = useState(0);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [settings, setSettings] = useState<PushEmployeeSettings | null>(null);
  const [settingsLoading, setSettingsLoading] = useState(false);
  const [settingsError, setSettingsError] = useState(false);
  const [settingsAttempt, setSettingsAttempt] = useState(0);
  const [saving, setSaving] = useState<Record<string, boolean>>({});
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});
  const selectedIdRef = useRef<number | null>(null);

  useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);

  useEffect(() => {
    const controller = new AbortController();
    setEmployeesLoading(true);
    setEmployeesError(false);
    // Каталог событий загружается вместе со списком сотрудников: его отдаёт
    // совместимый сервер, а экран показывает события из ответа настроек.
    void api.pushEvents(controller.signal).catch(() => undefined);
    void api
      .pushEmployees(controller.signal)
      .then((list) => {
        if (controller.signal.aborted) return;
        const rows = Array.isArray(list) ? list : [];
        setEmployees(rows);
        setSelectedId((current) => {
          if (current !== null && rows.some((row) => row.user_id === current)) return current;
          return rows.length > 0 ? rows[0].user_id : null;
        });
        setEmployeesLoading(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setEmployees([]);
        setSelectedId(null);
        setEmployeesError(true);
        setEmployeesLoading(false);
      });
    return () => controller.abort();
  }, [employeesAttempt]);

  useEffect(() => {
    if (selectedId === null) {
      setSettings(null);
      setSettingsLoading(false);
      setSettingsError(false);
      return;
    }
    const controller = new AbortController();
    setSettings(null);
    setSettingsLoading(true);
    setSettingsError(false);
    setRowErrors({});
    setSaving({});
    void api
      .pushSettings(selectedId, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setSettings(value);
        setSettingsLoading(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setSettings(null);
        setSettingsError(true);
        setSettingsLoading(false);
      });
    return () => controller.abort();
  }, [selectedId, settingsAttempt]);

  const selectedEmployee = employees.find((item) => item.user_id === selectedId) ?? null;
  const subscribed = settings?.is_subscribed ?? selectedEmployee?.is_subscribed ?? false;

  function updateEventInSettings(
    employeeId: number,
    eventCode: string,
    values: { is_enabled: boolean; notify_time: string },
  ): void {
    setSettings((current) => {
      if (!current || current.employee_id !== employeeId) return current;
      return {
        ...current,
        events: current.events.map((item) =>
          item.event_code === eventCode ? { ...item, ...values } : item,
        ),
      };
    });
  }

  async function saveSetting(
    event: PushEventSetting,
    patch: Partial<Pick<PushEventSetting, 'is_enabled' | 'notify_time'>>,
  ): Promise<void> {
    const employeeId = selectedId;
    if (employeeId === null || saving[event.event_code] === true) return;
    const previous = { is_enabled: event.is_enabled, notify_time: event.notify_time };
    const input = {
      is_enabled: patch.is_enabled ?? event.is_enabled,
      notify_time: patch.notify_time ?? event.notify_time,
    };
    setRowErrors((current) => {
      const next = { ...current };
      delete next[event.event_code];
      return next;
    });
    setSaving((current) => ({ ...current, [event.event_code]: true }));
    updateEventInSettings(employeeId, event.event_code, input);
    try {
      const saved = await api.updatePushSetting(employeeId, event.event_code, input);
      if (selectedIdRef.current !== employeeId) return;
      updateEventInSettings(employeeId, event.event_code, {
        is_enabled: saved.is_enabled,
        notify_time: saved.notify_time,
      });
    } catch (caught) {
      if (selectedIdRef.current !== employeeId) return;
      updateEventInSettings(employeeId, event.event_code, previous);
      setRowErrors((current) => ({
        ...current,
        [event.event_code]:
          caught instanceof ApiError ? caught.message : PUSH_SETTING_SAVE_ERROR_TEXT,
      }));
    } finally {
      if (selectedIdRef.current === employeeId) {
        setSaving((current) => {
          const next = { ...current };
          delete next[event.event_code];
          return next;
        });
      }
    }
  }

  return (
    <div data-testid="push-event-settings">
      {employeesLoading && (
        <p className={styles['view-note']} role="status" data-testid="push-employees-loading">
          Загружаем сотрудников…
        </p>
      )}

      {!employeesLoading && employeesError && (
        <div className={styles['push-state']}>
          <p className="alert alert--error" role="alert" data-testid="push-employees-error">
            {PUSH_EMPLOYEES_ERROR_TEXT}
          </p>
          <div className={styles['push-state__actions']}>
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              data-testid="push-employees-retry"
              onClick={() => setEmployeesAttempt((value) => value + 1)}
            >
              Повторить
            </button>
          </div>
        </div>
      )}

      {!employeesLoading && !employeesError && employees.length === 0 && (
        <div className={styles['empty-state']} data-testid="push-employees-empty">
          <span className={styles['empty-state-icon']} aria-hidden="true">
            <WorkspaceIcon name="people" />
          </span>
          <h2>В организации нет активных сотрудников</h2>
          <p>Пригласите сотрудников, чтобы настроить для них push-уведомления.</p>
          <Link className="btn btn--primary btn--sm" to="/cabinet/organization/members">
            Пригласить сотрудников
          </Link>
        </div>
      )}

      {!employeesLoading && !employeesError && selectedEmployee && (
        <section
          className={`${styles['profile-card']} ${styles['push-settings-card']}`}
          aria-labelledby="push-person-title"
        >
          <header className={styles['push-person']}>
            <div className={styles['push-field']}>
              <label className={styles['push-field__label']} htmlFor="push-employee-select">
                Сотрудник
              </label>
              <select
                id="push-employee-select"
                className={styles['push-select']}
                data-testid="push-employee-select"
                value={selectedId ?? ''}
                onChange={(event) => setSelectedId(Number(event.target.value))}
              >
                {employees.map((employee) => (
                  <option key={employee.user_id} value={employee.user_id}>
                    {employee.full_name}
                  </option>
                ))}
              </select>
            </div>

            <div className={styles['push-person__meta']}>
              <div className={styles['push-person__who']}>
                <span className={styles['push-person__avatar']} aria-hidden="true">
                  {userInitials(selectedEmployee.full_name)}
                </span>
                <div>
                  <p className={styles['push-person__role']} id="push-person-title">
                    {roleLabel(selectedEmployee.role)}
                  </p>
                  <p className={styles['push-person__email']}>{selectedEmployee.email}</p>
                </div>
              </div>
              <span
                className={`${styles['push-status']} ${
                  subscribed ? styles['push-status--on'] : styles['push-status--off']
                }`}
                data-testid="push-employee-subscribed"
              >
                {subscribed ? 'Подписан' : 'Не подписан'}
              </span>
            </div>

            {!subscribed && (
              <p className={styles['push-subscribe-hint']}>
                <WorkspaceIcon name="info" />
                <span>
                  Браузер сотрудника не подписан на пуши — уведомления не придут, пока он не включит
                  их в «Личных данных».
                </span>
              </p>
            )}
          </header>

          <div className={styles['push-events']}>
            <div className={styles['push-events-head']}>
              <h2>События для роли «{roleLabel(selectedEmployee.role)}»</h2>
              <p className={styles['push-events-note']}>
                Время — по Москве. Ежедневные события приходят раз в день в указанный час,
                мгновенные — сразу, если час уже прошёл.
              </p>
            </div>

            {settingsLoading && (
              <p className={styles['view-note']} role="status" data-testid="push-settings-loading">
                Загружаем настройки…
              </p>
            )}

            {!settingsLoading && settingsError && (
              <div className={styles['push-state']}>
                <p className="alert alert--error" role="alert" data-testid="push-settings-error">
                  {PUSH_SETTINGS_ERROR_TEXT}
                </p>
                <div className={styles['push-state__actions']}>
                  <button
                    type="button"
                    className="btn btn--ghost btn--compact"
                    data-testid="push-settings-retry"
                    onClick={() => setSettingsAttempt((value) => value + 1)}
                  >
                    Повторить
                  </button>
                </div>
              </div>
            )}

            {!settingsLoading && !settingsError && settings && (
              <>
                <div className={styles['push-events-cols']} aria-hidden="true">
                  <span>Событие</span>
                  <span>Включено</span>
                  <span>Время</span>
                </div>
                <ul className={styles['push-events-list']} data-testid="push-events-list">
                  {settings.events.map((event) => {
                    const code = event.event_code;
                    const isSaving = saving[code] === true;
                    const rowError = rowErrors[code];
                    return (
                      <li
                        key={code}
                        className={styles['push-event']}
                        data-testid={`push-event-row-${code}`}
                        aria-busy={isSaving ? 'true' : undefined}
                      >
                        <div className={styles['push-event__main']}>
                          <p className={styles['push-event__title']}>{event.title}</p>
                          <p className={styles['push-event__desc']}>{event.description}</p>
                          {isSaving && <p className={styles['push-saving']}>Сохраняем…</p>}
                          {rowError && (
                            <p
                              className={styles['push-event__error']}
                              role="alert"
                              data-testid={`push-event-error-${code}`}
                            >
                              <WorkspaceIcon name="info" />
                              {rowError}
                            </p>
                          )}
                        </div>
                        <label className={styles['push-toggle']}>
                          <input
                            type="checkbox"
                            data-testid={`push-event-toggle-${code}`}
                            checked={event.is_enabled}
                            disabled={isSaving}
                            aria-label={`Включить событие «${event.title}»`}
                            onChange={(change) =>
                              void saveSetting(event, { is_enabled: change.target.checked })
                            }
                          />
                          <span>{event.is_enabled ? 'Вкл' : 'Выкл'}</span>
                        </label>
                        <input
                          type="time"
                          className={styles['push-time']}
                          data-testid={`push-event-time-${code}`}
                          value={event.notify_time}
                          disabled={isSaving}
                          aria-label={`Время отправки: «${event.title}»`}
                          onChange={(change) =>
                            void saveSetting(event, { notify_time: change.target.value })
                          }
                        />
                      </li>
                    );
                  })}
                </ul>
              </>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
