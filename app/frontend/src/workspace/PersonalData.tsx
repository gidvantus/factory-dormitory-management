import { useState } from 'react';
import type { FormEvent } from 'react';

import { api, ApiError } from '../api/client';
import { canEdit, useExchangePermissions } from '../auth/exchangePermissions';
import { useSession } from '../auth/SessionProvider';
import { BrowserPushNotifications } from './BrowserPushNotifications';
import { useSolutions } from './SolutionsProvider';
import { PUSH_NOTIFICATIONS_CODE } from './solutions';
import { userInitials } from './userInitials';
import { WorkspaceIcon } from './WorkspaceIcon';
import styles from './Workspace.module.css';

/**
 * «Личные данные»: учётная запись и подписка на браузерные пуши.
 *
 * Карточка «Браузерные пуши» нужна каждому сотруднику, чтобы его браузер
 * получил подписку; она показывается при действующем праве организации на
 * решение `push_notifications`. Владелец настраивает события сотрудников на
 * странице `/cabinet/notifications`.
 *
 * ФИО человек правит сам — это единственное поле профиля, которое ему
 * принадлежит. Email — логин: его смена требует отдельного потока с
 * подтверждением, поэтому он только для чтения.
 */
export function PersonalData(): JSX.Element {
  const { user, setUser } = useSession();
  const canEditProfile = canEdit(useExchangePermissions(), 'profile');
  const { ownedCodes } = useSolutions();
  const [editing, setEditing] = useState(false);
  const [fullName, setFullName] = useState(user?.full_name ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  function startEdit(): void {
    setFullName(user?.full_name ?? '');
    setError('');
    setSuccess('');
    setEditing(true);
  }

  function cancel(): void {
    setEditing(false);
    setFullName(user?.full_name ?? '');
    setError('');
  }

  async function save(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const normalized = fullName.trim().replace(/\s+/g, ' ');
    if (!normalized) {
      setError('ФИО не может быть пустым');
      return;
    }
    if (saving) return;
    setSaving(true);
    setError('');
    try {
      const profile = await api.updateMe({ full_name: normalized });
      setUser(profile);
      setEditing(false);
      setSuccess('ФИО сохранено.');
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught.message
          : 'Не удалось сохранить ФИО. Проверьте соединение и попробуйте ещё раз.',
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <section aria-labelledby="profile-title" data-testid="personal-data-page">
      <div className="page-head">
        <div>
          <p className={styles.eyebrow}>Учётная запись</p>
          <h1 id="profile-title" tabIndex={-1}>
            Личные данные
          </h1>
          <p className={styles.subtitle}>Данные, указанные при регистрации</p>
        </div>
      </div>
      <section className={styles['profile-card']} aria-labelledby="profile-card-title">
        <div className={styles['profile-intro']}>
          <span className={styles['profile-avatar']} aria-hidden="true">
            {userInitials(user?.full_name ?? '')}
          </span>
          <div>
            <h2 id="profile-card-title">{user?.full_name}</h2>
            <p>Ваша учётная запись</p>
          </div>
          {!editing && canEditProfile && (
            <button
              type="button"
              className="btn btn--outline btn--compact"
              data-testid="profile-edit-button"
              onClick={startEdit}
            >
              Редактировать
            </button>
          )}
        </div>
        {editing && canEditProfile ? (
          <form className="form" noValidate onSubmit={(event) => void save(event)}>
            <div className="field">
              <label className="field__label" htmlFor="profile-full-name">
                ФИО
              </label>
              <input
                className="field__input"
                id="profile-full-name"
                data-testid="profile-full-name-input"
                value={fullName}
                maxLength={255}
                disabled={saving}
                required
                onChange={(event) => setFullName(event.target.value)}
              />
            </div>
            <div className="field">
              <span className="field__label">Email</span>
              <p data-testid="profile-email-readonly">
                {user?.email} — меняется отдельно, через поддержку.
              </p>
            </div>
            {error && (
              <p className="alert alert--error" role="alert" data-testid="profile-error">
                {error}
              </p>
            )}
            <div className="dialog-actions">
              <button
                type="button"
                className="btn btn--outline"
                data-testid="profile-cancel"
                disabled={saving}
                onClick={cancel}
              >
                Отмена
              </button>
              <button
                type="submit"
                className="btn btn--primary"
                data-testid="profile-save"
                disabled={saving}
              >
                {saving ? 'Сохраняем…' : 'Сохранить'}
              </button>
            </div>
          </form>
        ) : (
          <>
            {success && (
              <p role="status" data-testid="profile-success">
                {success}
              </p>
            )}
            <dl className={styles['profile-details']}>
              <div className={styles['profile-row']}>
                <dt>ФИО</dt>
                <dd data-testid="cabinet-full-name">{user?.full_name}</dd>
              </div>
              <div className={styles['profile-row']}>
                <dt>Email</dt>
                <dd data-testid="cabinet-email">{user?.email}</dd>
              </div>
            </dl>
            <div className={styles['profile-security']}>
              <WorkspaceIcon name="lock" />
              <p>
                <strong>Пароль вашей учётной записи</strong>Пароль выдан при регистрации. В открытом
                виде он не хранится и повторно не показывается.
              </p>
            </div>
          </>
        )}
      </section>
      {ownedCodes.has(PUSH_NOTIFICATIONS_CODE) && <BrowserPushNotifications />}
    </section>
  );
}
