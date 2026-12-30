import { useState, type ReactNode } from 'react';
import { type Values, type Field, type Contact, contactName, changedFields, isCore } from './model';
import { History } from './History';
import { WindowFrame, Icon } from './Shared';
import s from './Cards.module.css';

export function CardForm({
  fields,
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
}: {
  protectChanges?: boolean;
  busy?: boolean;
  error?: string;
  archived?: boolean;
  readOnly?: boolean;
  archiveAction?: ReactNode;
  legacyInn?: string | null;
  testId?: string;
  onSend?: (text: string) => Promise<boolean> | void;
  historyNotice?: ReactNode;
  fields: Field[];
  author: string;
  person?: Contact;
  onClose: () => void;
  onSave: (values: Values) => Promise<Values | undefined> | Values | void;
}) {
  const [values, setValues] = useState<Record<string, string>>(person?.values ?? {});
  const saved = Object.fromEntries(fields.map(({ id }) => [id, values[id]?.trim() ?? '']));
  const changes = person ? changedFields(fields, person.values, saved).length : 0;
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
        ) : person?.values.stage ? (
          <span className={s.tag} data-stage={person.values.stage}>
            {person.values.stage}
          </span>
        ) : undefined
      }
    >
      <form
        className={s.createForm}
        onSubmit={async (event) => {
          event.preventDefault();
          if (busy || archived || (person && !changes)) return;
          const updated = await onSave(saved);
          if (updated) setValues(updated);
        }}
      >
        {person ? (
          <div className={s.content} data-testid="crm-card">
            <section className={s.data} aria-label="Данные карточки">
              <h3>Данные карточки</h3>
              <div className={s.inlineFields}>{fields.map(input)}</div>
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
            <div className={s.formGrid}>{fields.filter(isCore).map(input)}</div>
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
              onClick={() => setValues(person.values)}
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
