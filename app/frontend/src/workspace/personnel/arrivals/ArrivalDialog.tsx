import { useState } from 'react';
import type { FormEvent } from 'react';
import type { ArrivalManager, Employee } from '../../../api/personnel';
import { Modal, ModalCancelButton } from '../../../components/Modal';
import { EmployeePicker } from '../EmployeePicker';
import { PersonnelBlockIcon as Icon } from '../PersonnelBlockIcon';
import { FieldControl } from './ArrivalFields';
import { PeopleEditor } from './PeopleEditor';
import type { Field, Settings, Value } from './data';
import type { ArrivalDraft } from './adapter';
import { withEmployee } from './adapter';
import {
  cardFields,
  hasPersonData,
  isEmpty,
  MAX_PEOPLE,
  PEOPLE_PAGE_SIZE,
  personCount,
} from './data';
import s from './Arrivals.module.css';

export function ArrivalDialog({
  draft,
  currentManager,
  managers,
  settings,
  dormitories,
  busy,
  error,
  onChange,
  onEmployeeChange,
  onClose,
  onSettings,
  onSave,
  onDelete,
}: {
  draft: ArrivalDraft;
  currentManager?: string;
  managers?: ArrivalManager[];
  settings: Settings;
  dormitories: { id: number; name: string }[];
  busy: boolean;
  error: string;
  onChange: (values: Partial<ArrivalDraft>) => void;
  onEmployeeChange?: (employee: Employee) => void;
  onClose: () => void;
  onSettings: () => void;
  onSave: () => Promise<void>;
  onDelete: () => Promise<void>;
}): JSX.Element {
  const appending = draft.appendFrom !== undefined;
  const [page, setPage] = useState(Math.floor((draft.appendFrom ?? 0) / PEOPLE_PAGE_SIZE));
  const [focusRow, setFocusRow] = useState(draft.appendFrom);
  const [allowTrim, setAllowTrim] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [validation, setValidation] = useState('');
  const [pickerRow, setPickerRow] = useState<number | null>(null);
  const count = personCount(draft.count);
  const personal = [
    ...cardFields(settings.fields).filter((field) => field.inForm),
    ...settings.fields.filter(
      (field) => !field.employeeField && field.inForm && field.scope === 'person',
    ),
  ].map((field) =>
    field.label.trim().toLowerCase() === 'менеджер'
      ? { ...field, label: 'Менеджер (доп.)' }
      : field,
  );
  const shared = settings.fields.filter((field) => field.inForm && field.scope === 'arrival');
  const extra = count ? draft.people.slice(count).filter(hasPersonData).length : 0;
  function change(values: Partial<ArrivalDraft>): void {
    setValidation('');
    if (values.count !== undefined) {
      setAllowTrim(false);
      setFocusRow(undefined);
    }
    onChange(values);
  }
  function addRow(): void {
    if (!count || count >= MAX_PEOPLE) return;
    change({ count: String(count + 1) });
    setPage(Math.floor(count / PEOPLE_PAGE_SIZE));
    setFocusRow(count);
  }
  function missing(field: Field, value: Value | undefined): boolean {
    return field.type === 'checkbox'
      ? value !== true
      : isEmpty(value) || (typeof value === 'string' && !value.trim());
  }
  async function submit(event: FormEvent): Promise<void> {
    event.preventDefault();
    if (busy) return;
    if (!count) {
      setValidation('Укажите целое количество человек от 1 до 10 000.');
      return;
    }
    if (extra && !allowTrim) {
      setValidation(
        'Подтвердите удаление заполненных строк за пределами нового количества или увеличьте количество человек.',
      );
      return;
    }
    for (let index = 0; index < count; index++) {
      const person = draft.people[index];
      const field = personal.find(
        (item) => item.required && !item.employeeField && missing(item, person.values[item.id]),
      );
      if (field) {
        setPage(Math.floor(index / PEOPLE_PAGE_SIZE));
        setValidation(`Заполните поле «${field.label}» у человека № ${index + 1}.`);
        return;
      }
    }
    await onSave();
  }
  return (
    <Modal
      title={
        appending ? 'Добавить сотрудников в заезд' : draft.id ? 'Изменить заезд' : 'Добавить заезд'
      }
      testId="arrival-dialog"
      onClose={onClose}
      closeDisabled={busy}
      protectChanges={false}
      panelClassName={`${s.dialog} ${s.arrivalDialog}`}
      containerClassName={s.dialogOverlay}
    >
      <form onSubmit={(event) => void submit(event)}>
        <fieldset disabled={busy} className={s.disabledFields}>
          <div className={s.formIntro}>
            <span>
              {appending
                ? 'Новая строка добавлена в конец списка приезжающих.'
                : 'Заполните сведения о заезде.'}
            </span>
            <button type="button" className="btn btn--ghost btn--compact" onClick={onSettings}>
              <Icon name="settings" />
              Настроить поля
            </button>
          </div>
          <div className={s.formFields}>
            <div className={s.arrivalCore}>
              <label className={s.inputField}>
                Общежитие
                <select
                  required
                  disabled={appending}
                  value={draft.dormitory_id}
                  onChange={(event) => {
                    const dorm = dormitories.find((item) => item.id === Number(event.target.value));
                    if (dorm) change({ dormitory_id: dorm.id, dorm: dorm.name });
                  }}
                >
                  {dormitories.map((dorm) => (
                    <option key={dorm.id} value={dorm.id}>
                      {dorm.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className={s.inputField}>
                Дата заезда
                <input
                  type="date"
                  required
                  disabled={appending}
                  value={draft.date}
                  onChange={(event) => change({ date: event.target.value })}
                />
              </label>
              <label className={s.inputField}>
                Количество человек
                <input
                  type="number"
                  required
                  min={(draft.appendFrom ?? 0) + 1}
                  max={MAX_PEOPLE}
                  step={1}
                  value={draft.count}
                  onChange={(event) => change({ count: event.target.value })}
                />
              </label>
            </div>
            <PeopleEditor
              zoomKey="personnel/table-views/arrival-people-editor"
              people={draft.people}
              count={count}
              fields={personal}
              currentManager={currentManager}
              managers={managers}
              onAddRow={addRow}
              focusRow={focusRow}
              showNames={settings.display.namesInForm !== false}
              onEmployeeChange={onEmployeeChange}
              page={page}
              onPage={setPage}
              onChange={(index, person) =>
                change({ people: draft.people.map((old, i) => (i === index ? person : old)) })
              }
              onPick={setPickerRow}
            />
            {extra > 0 && (
              <div className={s.trimNotice}>
                <p>
                  Количество уменьшено. За пределами списка осталось заполненных строк: {extra}. При
                  увеличении количества они снова появятся.
                </p>
                <label className={s.checkField}>
                  <input
                    type="checkbox"
                    checked={allowTrim}
                    onChange={(event) => setAllowTrim(event.target.checked)}
                  />
                  Убрать эти строки при сохранении заезда
                </label>
              </div>
            )}
            {shared.length > 0 && (
              <div className={s.extraFieldsHeading}>
                <h3>Общие сведения о заезде</h3>
                <span className={s.muted}>Заполняются один раз для всей группы</span>
              </div>
            )}
            <div className={s.customFields}>
              {shared.map((field) => (
                <div key={field.id} data-wide={field.type === 'textarea'}>
                  <FieldControl
                    field={field}
                    value={draft.values[field.id]}
                    onChange={(value) => change({ values: { ...draft.values, [field.id]: value } })}
                  />
                </div>
              ))}
            </div>
          </div>
          {(validation || error) && (
            <p role="alert" className={s.error}>
              {validation || error}
            </p>
          )}
          <div className={`dialog-actions ${s.dialogActions}`}>
            {draft.id && !appending && (
              <button
                type="button"
                className="btn btn--ghost btn--compact"
                onClick={() => setDeleting(true)}
              >
                Удалить заезд
              </button>
            )}
            <ModalCancelButton
              onClick={onClose}
              type="button"
              className="btn btn--ghost btn--compact"
            >
              Отмена
            </ModalCancelButton>
            <button type="submit" className="btn btn--primary btn--compact">
              {busy ? 'Сохраняем…' : 'Сохранить заезд'}
            </button>
          </div>
          {deleting && (
            <div className={s.trimNotice}>
              <p>Удалить этот заезд? Его количество перестанет учитываться в отчёте.</p>
              <div className={s.actions}>
                <button
                  type="button"
                  className="btn btn--danger btn--compact"
                  onClick={() => void onDelete()}
                >
                  Да, удалить
                </button>
                <button
                  type="button"
                  className="btn btn--ghost btn--compact"
                  onClick={() => setDeleting(false)}
                >
                  Оставить запись
                </button>
              </div>
            </div>
          )}
        </fieldset>
      </form>
      {pickerRow !== null && (
        <EmployeePicker
          dormitoryId={String(draft.dormitory_id)}
          title="Выбрать сотрудника"
          intro={
            <>
              Человек № {pickerRow + 1}. Найдите сотрудника по ФИО, табельному номеру или телефону.
              Карточки создаются в разделе «Персонал».
            </>
          }
          onClose={() => setPickerRow(null)}
          onSaved={() => setPickerRow(null)}
          onSelect={(employee) => {
            change({
              people: draft.people.map((old, index) =>
                index === pickerRow ? withEmployee(old, employee, settings) : old,
              ),
            });
          }}
        />
      )}
    </Modal>
  );
}
