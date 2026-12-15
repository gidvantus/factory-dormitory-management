import { useState } from 'react';
import { ApiError } from '../../api/client';
import { personnelApi } from '../../api/personnel';
import type { Employee, EmployeeBrief } from '../../api/personnel';
import { Modal, ModalCancelButton } from '../../components/Modal';
import { message } from './helpers';
import s from './Personnel.module.css';
import styles from './PersonnelExchange.module.css';

/** `detail` ответа `409`: текст и найденная карточка (#339). */
function conflictOf(error: unknown): EmployeeBrief | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail;
  if (!detail || typeof detail !== 'object' || !('employee' in detail)) return null;
  const employee = (detail as { employee: unknown }).employee;
  if (!employee || typeof employee !== 'object' || !('id' in employee)) return null;
  return employee as EmployeeBrief;
}

/**
 * «Новый сотрудник»: ФИО, табельный номер и телефон (#339).
 *
 * Номер обязателен, ФИО и телефон — нет. Совпадение номера в организации
 * возвращает `409` с найденной карточкой: форма показывает её и предлагает
 * открыть, новой карточки при этом не появляется.
 */
export function PersonnelCreateDialog({
  onClose,
  onCreated,
  onOpen,
}: {
  onClose: () => void;
  /** Карточка создана или найдена: страница обновляет список. */
  onCreated: () => void;
  onOpen: (id: string) => void;
}): JSX.Element {
  const [fullName, setFullName] = useState('');
  const [number, setNumber] = useState('');
  const [phone, setPhone] = useState('');
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [conflict, setConflict] = useState<EmployeeBrief | null>(null);
  const [conflictMessage, setConflictMessage] = useState('');
  const [created, setCreated] = useState<Employee | null>(null);

  const emptyNumber = !number.trim();

  function reset(): void {
    setFullName('');
    setNumber('');
    setPhone('');
    setTouched(false);
    setConflict(null);
    setConflictMessage('');
    setCreated(null);
    setError('');
  }

  async function submit(): Promise<void> {
    setTouched(true);
    if (emptyNumber || busy || conflict) return;
    setBusy(true);
    setError('');
    setConflict(null);
    setConflictMessage('');
    try {
      const result = await personnelApi.createEmployee({
        full_name: fullName.trim() || null,
        personnel_number: number.trim(),
        phone: phone.trim() || null,
      });
      const card =
        result.employee ??
        ({
          id: result.employee_id,
          full_name: fullName.trim() || null,
          personnel_number: number.trim(),
          phone: phone.trim() || null,
        } as Employee);
      setCreated(card);
      onCreated();
    } catch (caught) {
      const found = conflictOf(caught);
      if (found) {
        setConflict(found);
        // Текст занятого номера — дословно с сервера, данные карточки — оттуда же.
        setConflictMessage(caught instanceof ApiError ? caught.message : '');
      } else setError(message(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      title="Новый сотрудник"
      testId="personnel-create-modal"
      panelClassName={s.modal}
      onClose={onClose}
      closeDisabled={busy}
      // Открытие найденной карточки — не уход с формы: не спрашиваем о черновике.
      guardSearch={false}
    >
      {created ? (
        <div className={styles.success} data-testid="personnel-create-success" role="status">
          <strong>Карточка создана</strong>
          <p>
            {created.full_name || 'ФИО не указано'} · табельный номер{' '}
            {created.personnel_number || number.trim()}
          </p>
          <div className="dialog-actions">
            <button
              type="button"
              className="btn btn--outline btn--compact"
              onClick={reset}
              disabled={busy}
            >
              Добавить ещё
            </button>
            <button
              type="button"
              className="btn btn--primary btn--compact"
              onClick={() => onOpen(created.id)}
            >
              Открыть карточку
            </button>
          </div>
        </div>
      ) : (
        <form
          className={s.form}
          data-testid="personnel-create-form"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <label>
            ФИО
            <input
              value={fullName}
              maxLength={255}
              autoComplete="off"
              data-testid="personnel-create-name"
              onChange={(event) => setFullName(event.target.value)}
            />
          </label>
          <label>
            Табельный номер · обязательно
            <input
              value={number}
              maxLength={40}
              autoComplete="off"
              inputMode="text"
              required
              aria-invalid={touched && emptyNumber}
              data-testid="personnel-create-number"
              onChange={(event) => {
                setNumber(event.target.value);
                // Занятый номер блокирует сохранение до правки: новый номер снимает конфликт.
                setConflict(null);
                setConflictMessage('');
              }}
              onBlur={() => setTouched(true)}
            />
            <small className={styles.hint}>Уникален в пределах организации.</small>
          </label>
          {touched && emptyNumber && (
            <p className={styles.fieldError} data-testid="personnel-create-number-error">
              Укажите табельный номер — без него карточку не создать.
            </p>
          )}
          <label>
            Телефон
            <input
              value={phone}
              maxLength={30}
              autoComplete="off"
              data-testid="personnel-create-phone"
              onChange={(event) => setPhone(event.target.value)}
            />
          </label>

          {conflict && (
            <div className={styles.conflict} data-testid="personnel-create-conflict" role="alert">
              <strong>
                {conflictMessage ||
                  `Табельный номер ${conflict.personnel_number || number.trim()} уже занят`}
              </strong>
              <p>Карточка не создана. Откройте существующую или введите другой номер.</p>
              <dl>
                <div>
                  <dt>ФИО</dt>
                  <dd>{conflict.full_name || 'Не указано'}</dd>
                </div>
                <div>
                  <dt>Табельный номер</dt>
                  <dd>{conflict.personnel_number || '—'}</dd>
                </div>
                <div>
                  <dt>Телефон</dt>
                  <dd>{conflict.phone || 'Не указан'}</dd>
                </div>
                <div>
                  <dt>Общежития</dt>
                  <dd>
                    {conflict.dormitories.length
                      ? conflict.dormitories.join(', ')
                      : 'Вне общежитий'}
                  </dd>
                </div>
              </dl>
              <button
                type="button"
                className="btn btn--primary btn--compact"
                data-testid="personnel-create-open-card"
                onClick={() => onOpen(conflict.id)}
              >
                Открыть карточку
              </button>
            </div>
          )}

          {error && (
            <p className={styles.error} role="alert">
              {error}
            </p>
          )}

          <div className="dialog-actions">
            <ModalCancelButton className="btn btn--ghost btn--compact" disabled={busy}>
              Отмена
            </ModalCancelButton>
            <button
              type="submit"
              className="btn btn--primary btn--compact"
              data-testid="personnel-create-submit"
              disabled={busy || emptyNumber || conflict !== null}
              aria-busy={busy}
            >
              Создать карточку
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
