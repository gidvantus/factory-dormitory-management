import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';

import { api, ApiError } from '../api/client';
import type { PermissionCatalogItem, PermissionLevel, Role, RoleListResponse } from '../api/client';
import styles from './AccessRights.module.css';

type Levels = Record<string, PermissionLevel>;

interface RoleDraft {
  mode: 'create' | 'edit';
  roleId?: number;
  name: string;
  description: string;
  onlyOwnDormitories: boolean;
  levels: Levels;
}

function emptyLevels(catalog: PermissionCatalogItem[]): Levels {
  return Object.fromEntries(catalog.map((item) => [item.key, 'none' as PermissionLevel]));
}

function draftFromRole(role: Role): RoleDraft {
  return {
    mode: 'edit',
    roleId: role.id,
    name: role.name,
    description: role.description ?? '',
    onlyOwnDormitories: role.only_own_dormitories,
    levels: { ...role.permissions },
  };
}

function buildPermissions(
  catalog: PermissionCatalogItem[],
  levels: Levels,
): Record<string, PermissionLevel> {
  return Object.fromEntries(
    catalog.map((item) => {
      const level = levels[item.key] ?? 'none';
      if (!item.levels.includes('view') && level === 'view') {
        return [item.key, 'none'];
      }
      return [item.key, level];
    }),
  );
}

function hasView(levels: Levels, key: string): boolean {
  const level = levels[key];
  return level === 'view' || level === 'edit';
}

function parentLabel(catalog: PermissionCatalogItem[], item: PermissionCatalogItem): string {
  const parent = catalog.find((entry) => entry.key === item.parent);
  return parent?.group ?? item.parent ?? '';
}

export function AccessRights(): JSX.Element {
  const [data, setData] = useState<RoleListResponse | null>(null);
  const [loadError, setLoadError] = useState('');
  const [forbidden, setForbidden] = useState('');
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [form, setForm] = useState<RoleDraft | null>(null);
  const [formError, setFormError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<Role | null>(null);
  const [deleting, setDeleting] = useState(false);
  const inFlight = useRef(false);
  const formRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setLoadError('');
    setForbidden('');
    setActionError('');
    setNotice('');
    setForm(null);
    setDeleteTarget(null);
    void api.roles().then(
      (result) => {
        if (!cancelled) setData(result);
      },
      (caught: unknown) => {
        if (cancelled) return;
        if (caught instanceof ApiError && caught.status === 403) {
          setForbidden(caught.message || 'Недостаточно прав');
          return;
        }
        setLoadError(
          caught instanceof ApiError && caught.message
            ? caught.message
            : 'Не удалось загрузить роли организации',
        );
      },
    );
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  function openCreate(): void {
    if (!data) return;
    setActionError('');
    setNotice('');
    setFormError('');
    setDeleteTarget(null);
    setForm({
      mode: 'create',
      name: '',
      description: '',
      onlyOwnDormitories: false,
      levels: emptyLevels(data.catalog),
    });
  }

  function openEdit(role: Role): void {
    setActionError('');
    setNotice('');
    setFormError('');
    setDeleteTarget(null);
    setForm(draftFromRole(role));
    window.requestAnimationFrame(() => {
      formRef.current?.querySelector<HTMLInputElement>('input')?.focus();
    });
  }

  function closeForm(): void {
    if (saving) return;
    setForm(null);
    setFormError('');
  }

  function updateLevel(item: PermissionCatalogItem, level: PermissionLevel): void {
    if (!form) return;
    const next: Levels = { ...form.levels };
    const hasViewLevel = item.levels.includes('view');
    if (level === 'none') {
      next[item.key] = 'none';
      // Снятие просмотра родителя снимает дочерние действия, зависящие от него.
      if (hasViewLevel) {
        for (const child of data?.catalog ?? []) {
          if (child.parent === item.key) next[child.key] = 'none';
        }
      }
    } else if (level === 'view') {
      next[item.key] = 'view';
    } else {
      next[item.key] = 'edit';
    }
    setForm({ ...form, levels: next });
  }

  async function saveRole(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!form || !data || inFlight.current) return;
    if (!form.name.trim()) {
      setFormError('Укажите название роли');
      return;
    }
    inFlight.current = true;
    setSaving(true);
    setFormError('');
    setActionError('');
    setNotice('');
    try {
      const permissions = buildPermissions(data.catalog, form.levels);
      if (form.mode === 'create') {
        const created = await api.createRole({
          name: form.name,
          description: form.description.trim() || undefined,
          only_own_dormitories: form.onlyOwnDormitories,
          permissions,
        });
        setData({ ...data, roles: [...data.roles, created] });
      } else if (form.roleId !== undefined) {
        const updated = await api.updateRole(form.roleId, {
          name: form.name,
          description: form.description.trim() || null,
          only_own_dormitories: form.onlyOwnDormitories,
          permissions,
        });
        setData({
          ...data,
          roles: data.roles.map((role) => (role.id === updated.id ? updated : role)),
        });
      }
      setForm(null);
      setNotice('Изменения сохранены');
    } catch (caught) {
      setFormError(
        caught instanceof ApiError && caught.message
          ? caught.message
          : 'Не удалось сохранить роль. Попробуйте ещё раз.',
      );
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  async function confirmDelete(): Promise<void> {
    if (!deleteTarget || !data || inFlight.current) return;
    inFlight.current = true;
    setDeleting(true);
    setActionError('');
    setNotice('');
    try {
      await api.deleteRole(deleteTarget.id);
      setData({ ...data, roles: data.roles.filter((role) => role.id !== deleteTarget.id) });
      setDeleteTarget(null);
      setNotice('Изменения сохранены');
    } catch (caught) {
      setDeleteTarget(null);
      setActionError(
        caught instanceof ApiError && caught.message
          ? caught.message
          : 'Не удалось удалить роль. Попробуйте ещё раз.',
      );
    } finally {
      inFlight.current = false;
      setDeleting(false);
    }
  }

  return (
    <div className={styles.page} data-testid="access-rights-page">
      <header className={styles.head}>
        <h1 className={styles.title}>Права и доступы</h1>
        <p className={styles.subtitle}>Роли организации и состав прав каждой роли</p>
        <p className={styles.description}>
          Настройки действуют только для вашей организации. Роль можно изменить или удалить, пока
          она не назначена сотрудникам. Владелец сохраняет полный доступ.
        </p>
      </header>

      {forbidden ? (
        <p className={styles.error} role="alert" data-testid="access-rights-forbidden">
          {forbidden}
        </p>
      ) : loadError ? (
        <div className={styles.errorBlock}>
          <p className={styles.error} role="alert" data-testid="access-rights-error">
            {loadError}
          </p>
          <button
            className={styles.retry}
            type="button"
            data-testid="access-rights-retry"
            onClick={() => setAttempt((value) => value + 1)}
          >
            Повторить
          </button>
        </div>
      ) : data === null ? (
        <p className={styles.state} role="status" data-testid="access-rights-loading">
          Загружаем роли организации…
        </p>
      ) : (
        <section aria-label="Роли организации">
          {actionError && (
            <p className={styles.error} role="alert" data-testid="access-rights-error">
              {actionError}
            </p>
          )}
          {form === null && (
            <>
              <div className={styles.toolbar}>
                <button
                  className={styles.addButton}
                  type="button"
                  data-testid="role-add"
                  disabled={saving}
                  onClick={openCreate}
                >
                  Добавить роль
                </button>
              </div>
              <div className={styles.card}>
                <ul className={styles.roles} data-testid="access-rights-table" aria-busy={saving}>
                  {data.roles.map((role) => (
                    <li className={styles.roleRow} key={role.id}>
                      <div className={styles.roleInfo}>
                        <strong>{role.name}</strong>
                        {role.description && <p>{role.description}</p>}
                        {role.only_own_dormitories && (
                          <span className={styles.scope}>Только свои общежития</span>
                        )}
                      </div>
                      {role.is_owner ? (
                        <span className={styles.ownerNote}>Системная роль · неизменяемая</span>
                      ) : (
                        <div className={styles.roleActions}>
                          <button
                            className="link-button"
                            type="button"
                            data-testid={`role-edit-${role.id}`}
                            disabled={saving}
                            onClick={() => openEdit(role)}
                          >
                            Редактировать
                          </button>
                          <button
                            className="link-button"
                            type="button"
                            data-testid={`role-delete-${role.id}`}
                            disabled={saving}
                            onClick={() => {
                              setActionError('');
                              setNotice('');
                              setDeleteTarget(role);
                            }}
                          >
                            Удалить
                          </button>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
                <p className={styles.note}>
                  Владелец организации сохраняет полный доступ. Состав прав роли открывается в
                  редактировании.
                </p>
              </div>
              {deleteTarget && (
                <div className={styles.deletePanel} role="alertdialog" aria-label="Удаление роли">
                  <p>Удалить роль «{deleteTarget.name}»? Это действие нельзя отменить.</p>
                  <div className={styles.deleteActions}>
                    <button
                      className="btn btn--ghost btn--compact"
                      type="button"
                      data-testid="role-delete-cancel"
                      disabled={deleting}
                      onClick={() => setDeleteTarget(null)}
                    >
                      Отмена
                    </button>
                    <button
                      className="btn btn--primary btn--compact"
                      type="button"
                      data-testid="role-delete-confirm"
                      aria-busy={deleting}
                      disabled={deleting}
                      onClick={() => void confirmDelete()}
                    >
                      {deleting ? 'Удаляем…' : 'Удалить роль'}
                    </button>
                  </div>
                </div>
              )}
            </>
          )}

          {form !== null && (
            <form
              className={styles.formCard}
              data-testid="role-form"
              ref={formRef}
              aria-busy={saving}
              onSubmit={(event) => void saveRole(event)}
              noValidate
            >
              <header className={styles.formHead}>
                <h2>{form.mode === 'create' ? 'Новая роль' : 'Редактирование роли'}</h2>
                <p>Опишите роль и отметьте доступные уровни прав.</p>
              </header>
              <div className={styles.fieldGrid}>
                <label className={styles.field} htmlFor="role-form-name">
                  <span>Название роли</span>
                  <input
                    id="role-form-name"
                    className="field__input"
                    data-testid="role-form-name"
                    value={form.name}
                    maxLength={100}
                    disabled={saving}
                    onChange={(event) => setForm({ ...form, name: event.target.value })}
                  />
                </label>
                <label className={styles.field} htmlFor="role-form-description">
                  <span>Описание</span>
                  <textarea
                    id="role-form-description"
                    className="field__input"
                    data-testid="role-form-description"
                    rows={2}
                    value={form.description}
                    maxLength={500}
                    disabled={saving}
                    onChange={(event) => setForm({ ...form, description: event.target.value })}
                  />
                </label>
              </div>
              <label className={styles.scopeControl}>
                <input
                  type="checkbox"
                  data-testid="role-form-own-dormitories"
                  checked={form.onlyOwnDormitories}
                  disabled={saving}
                  onChange={(event) =>
                    setForm({ ...form, onlyOwnDormitories: event.target.checked })
                  }
                />
                <span>
                  <strong>Только свои общежития</strong>
                  <small>Сотрудник видит только общежития, где он назначен куратором.</small>
                </span>
              </label>

              <div className={styles.permissionList} role="group" aria-label="Права роли">
                {data.catalog.map((item) => {
                  const level = form.levels[item.key] ?? 'none';
                  const viewActive = level === 'view' || level === 'edit';
                  const editActive = level === 'edit';
                  const parentOk = item.parent === null || hasView(form.levels, item.parent);
                  const baseTestId = `access-right-${form.roleId ?? 'new'}-${item.key}`;
                  const hasViewLevel = item.levels.includes('view');
                  return (
                    <div className={styles.permissionRow} key={item.key}>
                      <div className={styles.permissionName}>
                        <span>{item.group}</span>
                        {item.parent && (
                          <small>
                            Требует просмотра раздела «{parentLabel(data.catalog, item)}»
                          </small>
                        )}
                      </div>
                      <div className={styles.permissionLevels}>
                        {hasViewLevel && (
                          <label className={styles.levelControl}>
                            <input
                              type="checkbox"
                              data-testid={baseTestId}
                              checked={viewActive}
                              disabled={saving || editActive}
                              aria-label={`${item.view_label ?? item.group}: просмотр`}
                              onChange={(event) =>
                                updateLevel(item, event.target.checked ? 'view' : 'none')
                              }
                            />
                            <span>Просмотр</span>
                          </label>
                        )}
                        <label className={styles.levelControl}>
                          <input
                            type="checkbox"
                            data-testid={hasViewLevel ? `${baseTestId}-edit` : baseTestId}
                            checked={editActive}
                            disabled={saving || !parentOk}
                            aria-label={`${item.edit_label}: изменение`}
                            onChange={(event) =>
                              updateLevel(
                                item,
                                event.target.checked ? 'edit' : hasViewLevel ? 'view' : 'none',
                              )
                            }
                          />
                          <span>Изменение</span>
                        </label>
                      </div>
                    </div>
                  );
                })}
              </div>

              {formError && (
                <p className={styles.error} role="alert" data-testid="role-form-error">
                  {formError}
                </p>
              )}

              <footer className={styles.formActions}>
                <button
                  className="btn btn--ghost btn--compact"
                  type="button"
                  data-testid="role-form-cancel"
                  disabled={saving}
                  onClick={closeForm}
                >
                  Отмена
                </button>
                <button
                  className="btn btn--primary btn--compact"
                  type="submit"
                  data-testid="role-form-save"
                  aria-busy={saving}
                  disabled={saving}
                >
                  {saving ? 'Сохраняем…' : 'Сохранить'}
                </button>
              </footer>
            </form>
          )}
        </section>
      )}

      {data !== null && (
        <p
          className={styles.status}
          role="status"
          aria-live="polite"
          data-testid="access-rights-status"
        >
          {saving ? 'Сохраняем…' : notice}
        </p>
      )}
    </div>
  );
}
