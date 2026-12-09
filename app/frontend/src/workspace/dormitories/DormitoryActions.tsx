import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { api, ApiError } from '../../api/client';
import type { CuratorCandidate, Dormitory } from '../../api/client';
import { useSession } from '../../auth/SessionProvider';
import { useExchangePermissions } from '../../auth/exchangePermissions';
import { Modal } from '../../components/Modal';
import styles from './Dormitories.module.css';

// Роли, которым открыто назначение куратора. Повторяет `CURATOR_EDIT_ROLES`
// сервера: селект виден только им, остальным — текст текущего коменданта.
const CURATOR_EDIT_ROLES = new Set(['owner', 'admin', 'manager']);

type CandidatesStatus = 'idle' | 'loading' | 'ready' | 'error';

export function DormitoryActions({
  dormitory,
  onUpdated,
}: {
  dormitory: Dormitory;
  onUpdated: (dormitory: Dormitory) => void;
}): JSX.Element {
  const { user } = useSession();
  const permissions = useExchangePermissions();
  const canManage = permissions.dormitory_manage_enabled !== false;
  const [dialog, setDialog] = useState<'edit' | 'archive' | null>(null);
  const [name, setName] = useState(dormitory.name);
  const [clientName, setClientName] = useState(dormitory.client_name);
  const [curatorId, setCuratorId] = useState<number | null>(dormitory.curator?.id ?? null);
  const [candidates, setCandidates] = useState<CuratorCandidate[]>([]);
  const [candidatesStatus, setCandidatesStatus] = useState<CandidatesStatus>('idle');
  const [candidatesError, setCandidatesError] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const inFlight = useRef(false);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const canEditCurator = user?.role ? CURATOR_EDIT_ROLES.has(user.role) : false;

  useEffect(() => {
    if (!dialog) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const button = trigger.current;
    return () => {
      document.body.style.overflow = previousOverflow;
      button?.focus({ preventScroll: true });
    };
  }, [dialog]);

  async function loadCandidates(): Promise<void> {
    setCandidatesStatus('loading');
    setCandidatesError('');
    try {
      const items = await api.curatorCandidates(String(dormitory.id));
      setCandidates(items);
      setCandidatesStatus('ready');
    } catch (caught) {
      setCandidatesStatus('error');
      setCandidatesError(
        caught instanceof ApiError
          ? caught.message
          : 'Не удалось загрузить кандидатов. Попробуйте ещё раз.',
      );
    }
  }

  async function update(input: {
    name?: string;
    client_name?: string;
    is_archived?: boolean;
  }): Promise<void> {
    if (inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      const updated = await api.updateDormitory(String(dormitory.id), input);
      onUpdated(updated);
      setDialog(null);
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught.message
          : 'Не удалось сохранить изменения. Попробуйте ещё раз.',
      );
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  // Названия сравниваются в нормализованном виде: лишние пробелы не считаются
  // изменением, поэтому «Сохранить» гаснет и при возврате к исходному значению.
  const normalizedName = name.trim().replace(/\s+/g, ' ');
  const normalizedClientName = clientName.trim().replace(/\s+/g, ' ');
  const curatorChanged = canEditCurator && curatorId !== (dormitory.curator?.id ?? null);
  const dirty =
    normalizedName !== dormitory.name ||
    normalizedClientName !== dormitory.client_name ||
    curatorChanged;

  async function saveEdit(): Promise<void> {
    if (!dirty) return;
    if (!normalizedName || !normalizedClientName) {
      setError('Заполните название общежития и название клиента.');
      return;
    }
    if (normalizedName.length > 255 || normalizedClientName.length > 255) {
      setError('Название должно содержать не более 255 символов.');
      return;
    }
    if (inFlight.current) return;

    const nameChanges: { name?: string; client_name?: string } = {};
    if (normalizedName !== dormitory.name) nameChanges.name = normalizedName;
    if (normalizedClientName !== dormitory.client_name)
      nameChanges.client_name = normalizedClientName;

    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      if (Object.keys(nameChanges).length > 0) {
        // Применяем названия сразу: если следующий `PUT` упадёт, карточка уже
        // покажет сохранённое название, а не разойдётся с базой.
        onUpdated(await api.updateDormitory(String(dormitory.id), nameChanges));
      }
      if (curatorChanged) {
        onUpdated(await api.putDormitoryCurator(String(dormitory.id), curatorId));
      }
      setDialog(null);
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught.message
          : 'Не удалось сохранить изменения. Попробуйте ещё раз.',
      );
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  const curatorOptions = (() => {
    const options = [...candidates];
    if (dormitory.curator && !options.some((item) => item.id === dormitory.curator?.id)) {
      options.unshift({ ...dormitory.curator, is_active: true });
    }
    return options;
  })();

  return (
    <>
      <div className={styles.dormitoryActions} aria-label={`Действия: ${dormitory.name}`}>
        {canManage && (
          <button
            type="button"
            data-testid="dormitory-edit-button"
            disabled={saving}
            onClick={(event) => {
              trigger.current = event.currentTarget;
              setName(dormitory.name);
              setClientName(dormitory.client_name);
              setCuratorId(dormitory.curator?.id ?? null);
              setCandidates([]);
              setCandidatesStatus('idle');
              setCandidatesError('');
              setError('');
              setDialog('edit');
              if (canEditCurator) void loadCandidates();
            }}
          >
            Редактировать
          </button>
        )}
        {canManage && (
          <button
            type="button"
            data-testid="dormitory-archive-button"
            disabled={saving}
            onClick={(event) => {
              trigger.current = event.currentTarget;
              setError('');
              if (dormitory.is_archived) void update({ is_archived: false });
              else setDialog('archive');
            }}
          >
            {saving && !dialog
              ? 'Восстанавливаем…'
              : dormitory.is_archived
                ? 'Восстановить'
                : 'В архив'}
          </button>
        )}
      </div>
      {error && !dialog && (
        <p role="alert" className={styles.actionError}>
          {error}
        </p>
      )}
      {dialog &&
        createPortal(
          <Modal
            title={
              dialog === 'edit'
                ? 'Редактировать общежитие'
                : `Перенести «${dormitory.name}» в архив?`
            }
            testId={`dormitory-${dialog}-modal-${dormitory.id}`}
            onClose={() => setDialog(null)}
            closeDisabled={saving}
          >
            {dialog === 'edit' ? (
              <form
                className="form"
                noValidate
                onSubmit={(event) => {
                  event.preventDefault();
                  void saveEdit();
                }}
              >
                <div className="field">
                  <label className="field__label" htmlFor={`edit-dormitory-name-${dormitory.id}`}>
                    Название общежития
                  </label>
                  <input
                    className="field__input"
                    id={`edit-dormitory-name-${dormitory.id}`}
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    maxLength={255}
                    disabled={saving}
                    required
                  />
                </div>
                <div className="field">
                  <label className="field__label" htmlFor={`edit-client-name-${dormitory.id}`}>
                    Название клиента
                  </label>
                  <input
                    className="field__input"
                    id={`edit-client-name-${dormitory.id}`}
                    value={clientName}
                    onChange={(event) => setClientName(event.target.value)}
                    maxLength={255}
                    disabled={saving}
                    required
                  />
                </div>
                {canEditCurator ? (
                  <div className="field">
                    <label className="field__label" htmlFor={`edit-curator-${dormitory.id}`}>
                      Комендант
                    </label>
                    <select
                      className="field__input"
                      id={`edit-curator-${dormitory.id}`}
                      data-testid="curator-select"
                      value={curatorId === null ? '' : String(curatorId)}
                      onChange={(event) =>
                        setCuratorId(event.target.value ? Number(event.target.value) : null)
                      }
                      disabled={saving || candidatesStatus === 'loading'}
                    >
                      <option value="">Не назначен</option>
                      {curatorOptions.map((item) => (
                        <option key={item.id} value={String(item.id)}>
                          {item.full_name}
                        </option>
                      ))}
                    </select>
                    {candidatesStatus === 'loading' && (
                      <p className={styles.templateHint}>Загружаем кандидатов…</p>
                    )}
                    {candidatesStatus === 'error' && (
                      <p className={styles.templateHint}>
                        {candidatesError}{' '}
                        <button
                          type="button"
                          className="link-button"
                          disabled={saving}
                          onClick={() => void loadCandidates()}
                        >
                          Повторить
                        </button>
                      </p>
                    )}
                    {candidatesStatus === 'ready' && candidates.length === 0 && (
                      <p className={styles.templateHint}>
                        Активных сотрудников с ролью «Комендант» пока нет.
                      </p>
                    )}
                  </div>
                ) : (
                  <div className="field">
                    <span className="field__label">Комендант</span>
                    <p className={styles.templateHint} data-testid="curator-readonly">
                      {dormitory.curator?.full_name ?? 'Комендант не назначен'}
                    </p>
                  </div>
                )}
                {error && (
                  <p className="alert alert--error" role="alert" data-testid="curator-error">
                    {error}
                  </p>
                )}
                <div className="dialog-actions">
                  <button
                    type="button"
                    className="btn btn--outline"
                    disabled={saving}
                    onClick={() => setDialog(null)}
                  >
                    Отмена
                  </button>
                  <button type="submit" className="btn btn--primary" disabled={saving || !dirty}>
                    {saving ? 'Сохраняем…' : 'Сохранить'}
                  </button>
                </div>
              </form>
            ) : (
              <>
                <p>
                  Общежитие уйдёт из основного списка в раздел «Архивные общежития». Все данные
                  сохранятся и продолжат учитываться на дашборде. Восстановить можно в любой момент.
                </p>
                {error && (
                  <p className="alert alert--error" role="alert">
                    {error}
                  </p>
                )}
                <div className="dialog-actions">
                  <button
                    type="button"
                    className="btn btn--outline"
                    disabled={saving}
                    onClick={() => setDialog(null)}
                  >
                    Отмена
                  </button>
                  <button
                    type="button"
                    className="btn btn--primary"
                    disabled={saving}
                    onClick={() => void update({ is_archived: true })}
                  >
                    {saving ? 'Переносим…' : 'Перенести в архив'}
                  </button>
                </div>
              </>
            )}
          </Modal>,
          document.body,
        )}
    </>
  );
}
