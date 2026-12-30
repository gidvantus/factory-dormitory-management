import { useEffect, useRef, useState } from 'react';

import { api, ApiError } from '../api/client';
import type { AccessRole, RolePermission } from '../api/client';
import styles from './AccessRights.module.css';

const ROLES: Record<AccessRole, string> = {
  manager: 'Менеджер',
  admin: 'Администратор',
  commandant: 'Комендант',
};

const RIGHTS = [
  { key: 'import_enabled', label: 'Импорт' },
  { key: 'export_enabled', label: 'Экспорт' },
  { key: 'overview_enabled', label: 'Обзор' },
  { key: 'dormitories_enabled', label: 'Общежития' },
  { key: 'personnel_enabled', label: 'Персонал' },
  { key: 'crm_individual_enabled', label: 'CRM — физические лица' },
  { key: 'crm_legal_entity_enabled', label: 'CRM — юридические лица' },
  { key: 'statistics_enabled', label: 'Статистика' },
  { key: 'documents_enabled', label: 'Документы' },
  { key: 'shop_enabled', label: 'Магазин улучшений' },
  { key: 'organization_enabled', label: 'Организация' },
  { key: 'members_enabled', label: 'Сотрудники' },
  { key: 'profile_enabled', label: 'Личные данные' },
  { key: 'dormitory_manage_enabled', label: 'Управление общежитием' },
  { key: 'hostel_manage_enabled', label: 'Управление хостелами' },
  { key: 'table_settings_enabled', label: 'Настройки таблиц' },
  { key: 'overview_edit_enabled', label: 'Обзор — изменение' },
  { key: 'personnel_edit_enabled', label: 'Персонал — изменение' },
  { key: 'statistics_edit_enabled', label: 'Статистика — изменение' },
  { key: 'personnel_card_edit_enabled', label: 'Карточка сотрудника — изменение' },
  { key: 'report_structure_enabled', label: 'Структура общего отчёта' },
] as const;

type RightKey = (typeof RIGHTS)[number]['key'];

export function AccessRights(): JSX.Element {
  const [rows, setRows] = useState<RolePermission[] | null>(null);
  const [loadError, setLoadError] = useState('');
  const [forbidden, setForbidden] = useState('');
  const [saveError, setSaveError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const inFlight = useRef(false);

  useEffect(() => {
    let cancelled = false;
    setRows(null);
    setLoadError('');
    setForbidden('');
    setSaveError('');
    setNotice('');
    void api.accessRights().then(
      (data) => {
        if (!cancelled) setRows(data);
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
            : 'Не удалось загрузить права доступа',
        );
      },
    );
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  async function toggle(row: RolePermission, key: RightKey, checked: boolean): Promise<void> {
    if (inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setSaveError('');
    setNotice('');
    setRows(
      (current) =>
        current?.map((item) => (item.role === row.role ? { ...row, [key]: checked } : item)) ??
        null,
    );
    try {
      const saved = await api.updateAccessRights(row.role, { [key]: checked });
      setRows(
        (current) => current?.map((item) => (item.role === saved.role ? saved : item)) ?? null,
      );
      setNotice('Изменения сохранены');
    } catch (caught) {
      setRows((current) => current?.map((item) => (item.role === row.role ? row : item)) ?? null);
      setSaveError(
        caught instanceof ApiError && caught.message
          ? caught.message
          : 'Не удалось сохранить права доступа',
      );
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  return (
    <div className={styles.page} data-testid="access-rights-page">
      <header className={styles.head}>
        <h1 className={styles.title}>Права и доступы</h1>
        <p className={styles.subtitle}>
          Что доступно менеджеру, администратору и коменданту в вашей организации
        </p>
        <p className={styles.description}>
          Настройки действуют только для вашей организации. Отметьте доступные разделы, импорт и
          экспорт для каждой должности. Изменения сохраняются автоматически.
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
      ) : rows === null ? (
        <p className={styles.state} role="status" data-testid="access-rights-loading">
          Загружаем права доступа…
        </p>
      ) : (
        <section aria-label="Права должностей">
          {saveError && (
            <p className={styles.error} role="alert" data-testid="access-rights-save-error">
              {saveError}
            </p>
          )}
          <div className={styles.card}>
            <table className={styles.table} data-testid="access-rights-table" aria-busy={saving}>
              <caption className="visually-hidden">
                Права должностей на разделы кабинета, импорт и экспорт данных
              </caption>
              <thead>
                <tr>
                  <th scope="col">Раздел или действие</th>
                  {Object.entries(ROLES).map(([role, label]) => (
                    <th scope="col" key={role}>
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {RIGHTS.map((right) => (
                  <tr key={right.key}>
                    <th scope="row">{right.label}</th>
                    {rows.map((row) => (
                      <td key={row.role} data-role-short={ROLES[row.role]}>
                        <label className={styles.control}>
                          <input
                            type="checkbox"
                            aria-label={`${ROLES[row.role]}: ${right.label.toLowerCase()}`}
                            data-testid={`access-right-${row.role}-${right.key}`}
                            checked={row[right.key]}
                            disabled={saving}
                            onChange={(event) => void toggle(row, right.key, event.target.checked)}
                          />
                        </label>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            <p className={styles.note}>
              Владелец организации сохраняет полный доступ. Отключённые разделы скрыты и недоступны
              по прямой ссылке. Разрешения отдельных таблиц также учитываются.
            </p>
          </div>
        </section>
      )}

      {rows !== null && (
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
