import { useEffect, useState } from 'react';
import {
  api,
  ApiError,
  type CrmDirectoryRole,
  type CrmFunnel,
  type CrmStatus,
} from '../api/client';
import { canEdit, useExchangePermissions } from '../auth/exchangePermissions';
import { errorMessage } from './cardApi';
import { Icon } from './cards/Shared';
import styles from './CrmSettings.module.css';

type FunnelForm = { id: number | null; name: string; statusIds: number[] };

export function CrmSettings(): JSX.Element {
  const permissions = useExchangePermissions();
  const editable = canEdit(permissions, 'crm_individual');
  const [statuses, setStatuses] = useState<CrmStatus[]>();
  const [funnels, setFunnels] = useState<CrmFunnel[]>();
  const [roles, setRoles] = useState<CrmDirectoryRole[]>();
  const [responsibleRole, setResponsibleRole] = useState<number | null>();
  const [roleSaving, setRoleSaving] = useState(false);
  const [roleSaved, setRoleSaved] = useState(false);
  const [roleError, setRoleError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [forbidden, setForbidden] = useState('');
  const [loadError, setLoadError] = useState('');
  const [statusError, setStatusError] = useState('');
  const [actionError, setActionError] = useState('');
  const [funnelError, setFunnelError] = useState('');
  const [newStatus, setNewStatus] = useState('');
  const [renaming, setRenaming] = useState<number | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [form, setForm] = useState<FunnelForm | null>(null);
  const [deleting, setDeleting] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setForbidden('');
    setLoadError('');
    void Promise.all([
      api.crmStatuses(signal),
      api.crmFunnels(signal),
      api.crmDirectoryRoles(signal),
      api.crmResponsibleRole(signal),
    ]).then(
      ([statusRows, funnelRows, roleRows, responsible]) => {
        if (signal.aborted) return;
        setStatuses(statusRows);
        setFunnels(funnelRows);
        setRoles(roleRows);
        setResponsibleRole(responsible.role_id);
      },
      (err: unknown) => {
        if (signal.aborted) return;
        if (err instanceof ApiError && err.status === 403) {
          setForbidden(errorMessage(err, 'Недостаточно прав для просмотра настроек CRM.'));
        } else {
          setLoadError(errorMessage(err, 'Не удалось загрузить настройки CRM.'));
        }
      },
    );
    return () => controller.abort();
  }, [attempt]);

  async function saveResponsibleRole() {
    if (roleSaving || responsibleRole === undefined) return;
    setRoleError('');
    setRoleSaved(false);
    setRoleSaving(true);
    try {
      const saved = await api.saveCrmResponsibleRole({ role_id: responsibleRole });
      setResponsibleRole(saved.role_id);
      setRoleSaved(true);
    } catch (err) {
      setRoleError(errorMessage(err, 'Не удалось сохранить роль. Попробуйте ещё раз.'));
    } finally {
      setRoleSaving(false);
    }
  }

  const nameById = new Map((statuses ?? []).map((status) => [status.id, status.name]));
  const roleMissing =
    typeof responsibleRole === 'number' &&
    !(roles ?? []).some((role) => role.id === responsibleRole);

  async function refreshStatuses() {
    const rows = await api.crmStatuses();
    setStatuses(rows);
  }

  async function refreshFunnels() {
    const rows = await api.crmFunnels();
    setFunnels(rows);
  }

  async function addStatus() {
    if (busy) return;
    setStatusError('');
    setActionError('');
    setBusy(true);
    try {
      await api.createCrmStatus({ name: newStatus });
      setNewStatus('');
      await refreshStatuses();
    } catch (err) {
      setStatusError(errorMessage(err, 'Не удалось добавить статус. Попробуйте ещё раз.'));
    } finally {
      setBusy(false);
    }
  }

  function startRename(status: CrmStatus) {
    setRenaming(status.id);
    setRenameValue(status.name);
    setStatusError('');
    setActionError('');
  }

  async function submitRename(statusId: number) {
    if (busy) return;
    setStatusError('');
    setActionError('');
    setBusy(true);
    try {
      await api.renameCrmStatus(statusId, { name: renameValue });
      setRenaming(null);
      await refreshStatuses();
    } catch (err) {
      setStatusError(errorMessage(err, 'Не удалось переименовать статус. Попробуйте ещё раз.'));
    } finally {
      setBusy(false);
    }
  }

  async function removeStatus(statusId: number) {
    if (busy) return;
    setStatusError('');
    setActionError('');
    setBusy(true);
    try {
      await api.deleteCrmStatus(statusId);
      setForm(
        (current) =>
          current && {
            ...current,
            statusIds: current.statusIds.filter((id) => id !== statusId),
          },
      );
      await refreshStatuses();
    } catch (err) {
      setActionError(errorMessage(err, 'Не удалось удалить статус. Попробуйте ещё раз.'));
    } finally {
      setBusy(false);
    }
  }

  function openCreateFunnel() {
    setForm({ id: null, name: '', statusIds: [] });
    setFunnelError('');
    setActionError('');
  }

  function openEditFunnel(funnel: CrmFunnel) {
    setForm({ id: funnel.id, name: funnel.name, statusIds: [...funnel.status_ids] });
    setFunnelError('');
    setActionError('');
  }

  function toggleFunnelStatus(statusId: number) {
    setForm((current) => {
      if (!current) return current;
      const statusIds = current.statusIds.includes(statusId)
        ? current.statusIds.filter((id) => id !== statusId)
        : [...current.statusIds, statusId];
      return { ...current, statusIds };
    });
    setFunnelError('');
  }

  function moveFunnelStatus(statusId: number, delta: number) {
    setForm((current) => {
      if (!current) return current;
      const index = current.statusIds.indexOf(statusId);
      const next = index + delta;
      if (index < 0 || next < 0 || next >= current.statusIds.length) return current;
      const statusIds = [...current.statusIds];
      [statusIds[index], statusIds[next]] = [statusIds[next], statusIds[index]];
      return { ...current, statusIds };
    });
  }

  async function saveFunnel() {
    if (!form || busy) return;
    setFunnelError('');
    setActionError('');
    setBusy(true);
    try {
      if (form.id === null) {
        await api.createCrmFunnel({ name: form.name, status_ids: form.statusIds });
      } else {
        await api.updateCrmFunnel(form.id, {
          name: form.name,
          status_ids: form.statusIds,
        });
      }
      setForm(null);
      await refreshFunnels();
    } catch (err) {
      setFunnelError(errorMessage(err, 'Не удалось сохранить воронку. Попробуйте ещё раз.'));
    } finally {
      setBusy(false);
    }
  }

  async function removeFunnel(funnelId: number) {
    if (busy) return;
    setFunnelError('');
    setActionError('');
    setBusy(true);
    try {
      await api.deleteCrmFunnel(funnelId);
      setDeleting(null);
      await refreshFunnels();
    } catch (err) {
      setActionError(errorMessage(err, 'Не удалось удалить воронку. Попробуйте ещё раз.'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className={styles.page}
      aria-labelledby="crm-settings-title"
      data-testid="crm-settings-page"
    >
      <div className={styles.intro}>
        <div>
          <h2 id="crm-settings-title">Статусы и воронки</h2>
          <p>Подстройте этапы работы с лидами под свою команду.</p>
        </div>
      </div>

      {forbidden ? (
        <p role="alert" className={styles.error} data-testid="crm-settings-forbidden">
          {forbidden}
        </p>
      ) : loadError ? (
        <div role="alert" className={styles.errorBox}>
          <p className={styles.errorText} data-testid="crm-settings-error">
            {loadError}
          </p>
          <button
            type="button"
            className="btn btn--ghost btn--compact"
            data-testid="crm-settings-retry"
            onClick={() => setAttempt((value) => value + 1)}
          >
            Повторить
          </button>
        </div>
      ) : !statuses || !funnels || !roles || responsibleRole === undefined ? (
        <p role="status" className={styles.loading} data-testid="crm-settings-status">
          Загружаем настройки…
        </p>
      ) : (
        <>
          {actionError && (
            <p role="alert" className={styles.error} data-testid="crm-settings-action-error">
              {actionError}
            </p>
          )}
          <div className={styles.grid}>
            <section className={styles.section} aria-labelledby="crm-statuses-title">
              <header className={styles.sectionHead}>
                <h3 id="crm-statuses-title">
                  Статусы
                  {statuses.length > 0 && <span className={styles.count}>{statuses.length}</span>}
                </h3>
              </header>
              {statuses.length === 0 ? (
                <div className={styles.empty} data-testid="crm-statuses-empty">
                  <p>Статусов пока нет</p>
                  <p>Добавьте первый статус, чтобы настроить этапы лидов.</p>
                </div>
              ) : (
                <div className={styles.rows} data-testid="crm-statuses">
                  {statuses.map((status) => (
                    <div
                      key={status.id}
                      className={styles.statusRow}
                      data-testid={`crm-status-row-${status.id}`}
                    >
                      {renaming === status.id ? (
                        <form
                          className={styles.renameForm}
                          onSubmit={(event) => {
                            event.preventDefault();
                            void submitRename(status.id);
                          }}
                        >
                          <input
                            type="text"
                            aria-label="Новое название статуса"
                            data-testid={`crm-status-rename-input-${status.id}`}
                            value={renameValue}
                            maxLength={80}
                            autoFocus
                            disabled={busy}
                            onChange={(event) => {
                              setRenameValue(event.target.value);
                              setStatusError('');
                            }}
                          />
                          <button
                            type="submit"
                            className="btn btn--primary btn--compact"
                            data-testid={`crm-status-rename-${status.id}`}
                            disabled={busy}
                          >
                            Сохранить
                          </button>
                          <button
                            type="button"
                            className="btn btn--ghost btn--compact"
                            data-testid={`crm-status-rename-cancel-${status.id}`}
                            disabled={busy}
                            onClick={() => {
                              setRenaming(null);
                              setStatusError('');
                            }}
                          >
                            Отмена
                          </button>
                        </form>
                      ) : (
                        <>
                          <span className={styles.statusDot} aria-hidden="true" />
                          <span
                            className={styles.statusName}
                            data-testid={`crm-status-name-${status.id}`}
                          >
                            {status.name}
                          </span>
                          {editable && (
                            <span className={styles.statusActions}>
                              <button
                                type="button"
                                className={styles.iconButton}
                                aria-label={`Переименовать ${status.name}`}
                                data-testid={`crm-status-rename-${status.id}`}
                                disabled={busy}
                                onClick={() => startRename(status)}
                              >
                                <Icon name="edit" size={15} />
                              </button>
                              <button
                                type="button"
                                className={`${styles.iconButton} ${styles.danger}`}
                                aria-label={`Удалить ${status.name}`}
                                data-testid={`crm-status-delete-${status.id}`}
                                disabled={busy}
                                onClick={() => void removeStatus(status.id)}
                              >
                                <Icon name="close" size={15} />
                              </button>
                            </span>
                          )}
                        </>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {editable && (
                <div className={styles.newStatus}>
                  <input
                    type="text"
                    aria-label="Новый статус"
                    placeholder="Например, «Ждём ответ»"
                    data-testid="crm-status-new"
                    value={newStatus}
                    maxLength={80}
                    disabled={busy}
                    onChange={(event) => {
                      setNewStatus(event.target.value);
                      setStatusError('');
                    }}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') {
                        event.preventDefault();
                        void addStatus();
                      }
                    }}
                  />
                  <button
                    type="button"
                    className="btn btn--primary btn--compact"
                    data-testid="crm-status-add"
                    disabled={busy}
                    onClick={() => void addStatus()}
                  >
                    <Icon name="plus" size={16} />
                    Добавить статус
                  </button>
                </div>
              )}
              {statusError && (
                <p role="alert" className={styles.inlineError} data-testid="crm-status-form-error">
                  {statusError}
                </p>
              )}
            </section>

            <section className={styles.section} aria-labelledby="crm-funnels-title">
              <header className={styles.sectionHead}>
                <h3 id="crm-funnels-title">
                  Воронки
                  {funnels.length > 0 && <span className={styles.count}>{funnels.length}</span>}
                </h3>
                {editable && (
                  <button
                    type="button"
                    className="btn btn--primary btn--compact"
                    data-testid="crm-funnel-add"
                    onClick={openCreateFunnel}
                  >
                    <Icon name="plus" size={16} />
                    Добавить воронку
                  </button>
                )}
              </header>
              {funnels.length === 0 ? (
                <div className={styles.empty} data-testid="crm-funnels-empty">
                  <p>Воронок пока нет</p>
                  <p>Создайте воронку и выберите статусы этапов.</p>
                </div>
              ) : (
                <div className={styles.funnels} data-testid="crm-funnels">
                  {funnels.map((funnel) => (
                    <article
                      key={funnel.id}
                      className={styles.funnel}
                      data-testid={`crm-funnel-row-${funnel.id}`}
                    >
                      <div className={styles.funnelTop}>
                        <strong data-testid={`crm-funnel-name-${funnel.id}`}>{funnel.name}</strong>
                        {editable && (
                          <span className={styles.rowActions}>
                            <button
                              type="button"
                              className="btn btn--ghost btn--compact"
                              data-testid={`crm-funnel-edit-${funnel.id}`}
                              disabled={busy}
                              onClick={() => openEditFunnel(funnel)}
                            >
                              Изменить
                            </button>
                            <button
                              type="button"
                              className="btn btn--ghost btn--compact"
                              data-testid={`crm-funnel-delete-${funnel.id}`}
                              disabled={busy}
                              onClick={() => setDeleting(funnel.id)}
                            >
                              Удалить
                            </button>
                          </span>
                        )}
                      </div>
                      <div className={styles.stageLine} aria-label="Этапы по порядку">
                        {funnel.status_ids.map((statusId) => (
                          <span key={statusId} className={styles.stageChip}>
                            {nameById.get(statusId) ?? `Статус ${statusId}`}
                          </span>
                        ))}
                      </div>
                      {deleting === funnel.id && (
                        <div role="group" className={styles.confirm}>
                          <p>Удалить воронку «{funnel.name}»? Карточки останутся без изменений.</p>
                          <div className={styles.confirmActions}>
                            <button
                              type="button"
                              className="btn btn--danger btn--compact"
                              data-testid="crm-funnel-delete-confirm"
                              disabled={busy}
                              onClick={() => void removeFunnel(funnel.id)}
                            >
                              Удалить воронку
                            </button>
                            <button
                              type="button"
                              className="btn btn--ghost btn--compact"
                              data-testid="crm-funnel-delete-cancel"
                              disabled={busy}
                              onClick={() => setDeleting(null)}
                            >
                              Отмена
                            </button>
                          </div>
                        </div>
                      )}
                    </article>
                  ))}
                </div>
              )}

              {form && (
                <form
                  className={styles.funnelForm}
                  data-testid="crm-funnel-form"
                  aria-label={form.id === null ? 'Новая воронка' : 'Форма редактирования воронки'}
                  onSubmit={(event) => {
                    event.preventDefault();
                    void saveFunnel();
                  }}
                >
                  <h4>{form.id === null ? 'Новая воронка' : 'Изменить воронку'}</h4>
                  <label className={styles.fieldLabel}>
                    Название
                    <input
                      type="text"
                      aria-label="Название воронки"
                      placeholder="Например, Основная воронка"
                      data-testid="crm-funnel-form-name"
                      value={form.name}
                      maxLength={100}
                      disabled={busy}
                      onChange={(event) => {
                        setForm({ ...form, name: event.target.value });
                        setFunnelError('');
                      }}
                    />
                  </label>
                  <fieldset className={styles.picks}>
                    <legend>Этапы воронки</legend>
                    {statuses.map((status) => (
                      <label key={status.id} className={styles.pick}>
                        <input
                          type="checkbox"
                          data-testid={`crm-funnel-form-status-${status.id}`}
                          checked={form.statusIds.includes(status.id)}
                          disabled={busy}
                          onChange={() => toggleFunnelStatus(status.id)}
                        />
                        <span>{status.name}</span>
                      </label>
                    ))}
                  </fieldset>
                  {form.statusIds.length > 0 && (
                    <div className={styles.order} aria-label="Порядок этапов">
                      {form.statusIds.map((statusId, index) => (
                        <div key={statusId} className={styles.orderRow}>
                          <span className={styles.orderIndex}>{index + 1}</span>
                          <span>{nameById.get(statusId) ?? `Статус ${statusId}`}</span>
                          <button
                            type="button"
                            className="btn btn--ghost btn--compact"
                            aria-label={`Поднять ${nameById.get(statusId) ?? statusId}`}
                            data-testid={`crm-funnel-form-order-up-${statusId}`}
                            disabled={busy || index === 0}
                            onClick={() => moveFunnelStatus(statusId, -1)}
                          >
                            ↑
                          </button>
                          <button
                            type="button"
                            className="btn btn--ghost btn--compact"
                            aria-label={`Опустить ${nameById.get(statusId) ?? statusId}`}
                            data-testid={`crm-funnel-form-order-down-${statusId}`}
                            disabled={busy || index === form.statusIds.length - 1}
                            onClick={() => moveFunnelStatus(statusId, 1)}
                          >
                            ↓
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                  {funnelError && (
                    <p
                      role="alert"
                      className={styles.inlineError}
                      data-testid="crm-funnel-form-error"
                    >
                      {funnelError}
                    </p>
                  )}
                  <div className={styles.formActions}>
                    <button
                      type="button"
                      className="btn btn--ghost btn--compact"
                      data-testid="crm-funnel-form-cancel"
                      disabled={busy}
                      onClick={() => {
                        setForm(null);
                        setFunnelError('');
                      }}
                    >
                      Отмена
                    </button>
                    <button
                      type="submit"
                      className="btn btn--primary btn--compact"
                      data-testid="crm-funnel-form-save"
                      disabled={busy}
                    >
                      Сохранить
                    </button>
                  </div>
                </form>
              )}
            </section>

            <section
              className={`${styles.section} ${styles.responsible}`}
              aria-labelledby="crm-responsible-title"
              data-testid="crm-responsible-section"
            >
              <header className={styles.sectionHead}>
                <h3 id="crm-responsible-title">Ответственный</h3>
              </header>
              <div className={styles.responsibleBody}>
                <p className={styles.responsibleNote}>
                  Сотрудники выбранной роли доступны в поле ответственного в карточке лида.
                </p>
                <label className={styles.fieldLabel} htmlFor="crm-responsible-role">
                  Роль ответственных
                </label>
                <select
                  id="crm-responsible-role"
                  className={styles.roleSelect}
                  data-testid="crm-responsible-role"
                  value={responsibleRole === null ? '' : String(responsibleRole)}
                  disabled={!editable || roleSaving}
                  onChange={(event) => {
                    const value = event.target.value;
                    setResponsibleRole(value === '' ? null : Number(value));
                    setRoleSaved(false);
                    setRoleError('');
                  }}
                >
                  <option value="">Не выбрано</option>
                  {roles.map((role) => (
                    <option key={role.id} value={role.id}>
                      {role.name}
                    </option>
                  ))}
                  {roleMissing && (
                    <option value={String(responsibleRole)}>
                      #{String(responsibleRole)} (роль удалена)
                    </option>
                  )}
                </select>
                <div className={styles.roleActions}>
                  {editable && (
                    <button
                      type="button"
                      className="btn btn--primary btn--compact"
                      data-testid="crm-responsible-role-save"
                      disabled={roleSaving}
                      onClick={() => void saveResponsibleRole()}
                    >
                      Сохранить
                    </button>
                  )}
                  {roleSaved && (
                    <span
                      role="status"
                      className={styles.saved}
                      data-testid="crm-responsible-role-saved"
                    >
                      Роль сохранена
                    </span>
                  )}
                </div>
                {roleError && (
                  <p
                    role="alert"
                    className={styles.inlineError}
                    data-testid="crm-responsible-role-error"
                  >
                    {roleError}
                  </p>
                )}
              </div>
            </section>
          </div>
        </>
      )}
    </section>
  );
}
