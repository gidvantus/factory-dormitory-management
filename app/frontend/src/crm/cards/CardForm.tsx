import { useState, type ReactNode } from 'react';
import type { CrmStatus } from '../../api/client';
import {
  type CardDraft,
  type Field,
  type Contact,
  contactName,
  changedFields,
  isCore,
} from './model';
import { History } from './History';
import { ResponsiblePicker } from './ResponsiblePicker';
import { WindowFrame, Icon } from './Shared';
import s from './Cards.module.css';

export function CardForm({
  fields,
  statuses = [],
  author,
  person,
  onClose,
  onSave,
  onSend,
  historyNotice,
  busy = false,
  error,
  archived = false,
  readOnly = false,
  archiveAction,
  legacyInn,
  testId,
  protectChanges = false,
  responsibleRoleId = null,
  showResponsible = true,
}: {
  protectChanges?: boolean;
  busy?: boolean;
  error?: string;
  archived?: boolean;
  readOnly?: boolean;
  archiveAction?: ReactNode;
  legacyInn?: string | null;
  testId?: string;
  statuses?: CrmStatus[];
  responsibleRoleId?: number | null;
  showResponsible?: boolean;
  onSend?: (text: string) => Promise<boolean> | void;
  historyNotice?: ReactNode;
  fields: Field[];
  author: string;
  person?: Contact;
  onClose: () => void;
  onSave: (draft: CardDraft) => Promise<CardDraft | undefined> | CardDraft | void;
}) {
  const [values, setValues] = useState<Record<string, string>>(person?.values ?? {});
  const [statusId, setStatusId] = useState<number | null>(person?.statusId ?? null);
  const [responsibleUserId, setResponsibleUserId] = useState<number | null>(
    person?.responsibleUserId ?? null,
  );
  const [responsibleName, setResponsibleName] = useState<string | null>(
    person?.responsibleName ?? null,
  );
  const saved = Object.fromEntries(fields.map(({ id }) => [id, values[id]?.trim() ?? '']));
  const responsibleChanged = person
    ? responsibleUserId !== (person.responsibleUserId ?? null) ||
      responsibleName !== (person.responsibleName ?? null)
    : false;
  const changes = person
    ? changedFields(fields, person.values, saved).length +
      (statusId !== (person.statusId ?? null) ? 1 : 0) +
      (responsibleChanged ? 1 : 0)
    : 0;
  function close() {
    if (busy) return;
    if (
      protectChanges &&
      changes &&
      !window.confirm('Есть несохранённые изменения. Закрыть карточку без сохранения?')
    )
      return;
    onClose();
  }
  function input(field: Field) {
    const value = values[field.id] ?? '';
    const update = (next: string) => setValues({ ...values, [field.id]: next });
    const required = field.id === 'name' || (field.id === 'phone' && !legacyInn);
    const props = {
      value,
      required,
      disabled: busy || archived || readOnly,
      'data-testid': (person ? 'crm-edit-' : 'crm-') + field.id,
      maxLength:
        field.id === 'name' ? 255 : field.id === 'phone' ? 30 : field.id === 'email' ? 320 : 10000,
      onChange: (e: { target: { value: string } }) => update(e.target.value),
    };
    return (
      <label
        key={field.id}
        className={s.inputField}
        data-wide={field.id === 'name' || field.format === 'textarea'}
      >
        <span>
          {field.title}
          {required && <b aria-hidden="true"> *</b>}
        </span>
        {field.format === 'select' ? (
          <select {...props}>
            <option value="">Не выбрано</option>
            {field.options?.map((option) => (
              <option key={option}>{option}</option>
            ))}
          </select>
        ) : field.format === 'textarea' ? (
          <textarea rows={3} {...props} />
        ) : field.format === 'checkbox' ? (
          <span className={s.tick}>
            <input
              type="checkbox"
              disabled={busy || archived || readOnly}
              checked={value === 'yes'}
              onChange={(event) =>
                update(
                  event.target.checked ? 'yes' : person?.values[field.id] || !person ? 'no' : '',
                )
              }
            />
            {value === 'yes' ? 'Да' : 'Нет'}
          </span>
        ) : (
          <input
            {...props}
            type={field.format}
            step={field.format === 'number' ? 'any' : undefined}
            pattern={required ? '.*\\S.*' : undefined}
          />
        )}
      </label>
    );
  }
  function statusInput() {
    const current = statusId === null ? '' : String(statusId);
    const known = statusId !== null && statuses.some((status) => status.id === statusId);
    return (
      <label className={s.inputField} key="status">
        <span>Статус</span>
        <select
          value={current}
          disabled={busy || archived || readOnly}
          data-testid={(person ? 'crm-edit-' : 'crm-') + 'status'}
          onChange={(event) =>
            setStatusId(event.target.value === '' ? null : Number(event.target.value))
          }
        >
          <option value="">Не выбрано</option>
          {statusId !== null && !known && (
            <option value={current}>{person?.statusName ?? 'Статус'}</option>
          )}
          {statuses.map((status) => (
            <option key={status.id} value={status.id}>
              {status.name}
            </option>
          ))}
        </select>
      </label>
    );
  }

  return (
    <WindowFrame
      title={person ? contactName(person) : 'Создать карточку'}
      onClose={close}
      testId={testId}
      busy={busy}
      variant={person ? 'detail' : 'form'}
      actions={
        archived ? (
          <span className={s.tag} data-testid="crm-card-archive-badge">
            Архив
          </span>
        ) : person ? (
          <span className={s.tag} data-stage={person.statusName || ''}>
            {person.statusName || 'Без статуса'}
          </span>
        ) : undefined
      }
    >
      <form
        className={s.createForm}
        onSubmit={async (event) => {
          event.preventDefault();
          if (busy || archived || (person && !changes)) return;
          const updated = await onSave({
            values: saved,
            statusId,
            responsibleUserId,
            responsibleName,
          });
          if (updated) {
            setValues(updated.values);
            setStatusId(updated.statusId);
            setResponsibleUserId(updated.responsibleUserId);
            setResponsibleName(updated.responsibleName);
          }
        }}
      >
        {person ? (
          <div className={s.content} data-testid="crm-card">
            <section className={s.data} aria-label="Данные карточки">
              <h3>Данные карточки</h3>
              <div className={s.inlineFields}>
                {fields.map(input)}
                {statusInput()}
                {showResponsible && (
                  <ResponsiblePicker
                    roleId={responsibleRoleId}
                    value={{ userId: responsibleUserId, name: responsibleName }}
                    onChange={(next) => {
                      setResponsibleUserId(next.userId);
                      setResponsibleName(next.name);
                    }}
                    disabled={busy || archived || readOnly}
                    edit
                  />
                )}
              </div>
              {legacyInn && (
                <p className={s.legacyInn}>
                  ИНН <span data-testid="crm-card-inn">{legacyInn}</span>
                </p>
              )}
            </section>
            <History
              entries={person.history}
              author={author}
              onSend={archived || readOnly ? undefined : onSend}
              busy={busy}
              notice={historyNotice}
            />
            <aside className={s.cardActions} aria-labelledby="card-actions-title">
              <h3 id="card-actions-title">Действия</h3>
              <button
                type="button"
                className="btn btn--ghost btn--compact"
                disabled
                title="Добавление в план заезда пока недоступно"
              >
                <Icon name="date" size={17} />В план заезда
              </button>
              {archiveAction && (
                <div className={s.archiveActions}>
                  {changes ? 'Сохраните или отмените правки перед архивацией.' : archiveAction}
                </div>
              )}
            </aside>
          </div>
        ) : (
          <div className={s.formScroll}>
            <div className={s.formGrid}>
              {fields.filter(isCore).map(input)}
              {statusInput()}
              {showResponsible && (
                <ResponsiblePicker
                  roleId={responsibleRoleId}
                  value={{ userId: responsibleUserId, name: responsibleName }}
                  onChange={(next) => {
                    setResponsibleUserId(next.userId);
                    setResponsibleName(next.name);
                  }}
                  disabled={busy || archived || readOnly}
                />
              )}
            </div>
            <h3>Дополнительные поля</h3>
            <div className={s.formGrid}>{fields.filter((field) => !isCore(field)).map(input)}</div>
          </div>
        )}
        {error && (
          <p role="alert" data-testid={person ? 'crm-edit-error' : 'crm-error'} className={s.alert}>
            {error}
          </p>
        )}
        <footer className={s.bottom}>
          <span className={s.note} role="status">
            {person ? (
              changes ? (
                'Есть несохранённые изменения'
              ) : (
                <>
                  <Icon name="check" />
                  Все изменения сохранены
                </>
              )
            ) : (
              '* Обязательные поля'
            )}
          </span>
          {person && changes ? (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              disabled={busy}
              data-testid="crm-edit-cancel"
              onClick={() => {
                setValues(person.values);
                setStatusId(person.statusId ?? null);
                setResponsibleUserId(person.responsibleUserId ?? null);
                setResponsibleName(person.responsibleName ?? null);
              }}
            >
              Отменить правки
            </button>
          ) : (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              disabled={busy}
              data-testid={person ? undefined : 'crm-cancel'}
              onClick={close}
            >
              {person ? 'Готово' : 'Отмена'}
            </button>
          )}
          {!archived && !readOnly && (
            <button
              type="submit"
              data-testid={person ? 'crm-edit-submit' : 'crm-submit'}
              className="btn btn--primary btn--compact"
              disabled={busy || (!!person && !changes)}
            >
              {person ? 'Сохранить изменения' : 'Создать карточку'}
            </button>
          )}
        </footer>
      </form>
    </WindowFrame>
  );
}
