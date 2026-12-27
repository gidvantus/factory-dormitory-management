import { useState } from 'react';
import type { ArrivalPersonAction, ArrivalPlan, PersonnelData } from '../../../api/personnel';
import { Modal, ModalCancelButton } from '../../../components/Modal';
import { dateLabel } from '../helpers';
import type { Person } from './data';
import s from './Arrivals.module.css';

export type PersonAction = {
  plan: ArrivalPlan;
  person: Person;
  action: ArrivalPersonAction;
};

const captions = {
  delete: ['Удалить человека из плана?', 'Удалить из плана'],
  cancel: ['Отметить отмену приезда?', 'Подтвердить отмену'],
  reschedule: ['Перенести приезд', 'Перенести приезд'],
};

export function PersonActionDialog({
  pending: { plan, person, action },
  dormitories,
  busy,
  error,
  onClose,
  onConfirm,
}: {
  pending: PersonAction;
  dormitories: PersonnelData['dormitories'];
  busy: boolean;
  error: string;
  onClose: () => void;
  onConfirm: (destination?: { date: string; dormitory_id: number }) => Promise<void>;
}): JSX.Element {
  const [day, setDay] = useState(plan.date);
  const [dorm, setDorm] = useState(plan.dormitory_id);
  const moving = action === 'reschedule';
  const unchanged = day === plan.date && dorm === plan.dormitory_id;
  const [title, confirm] = captions[action];
  const source = dormitories.find((item) => item.id === plan.dormitory_id);
  return (
    <Modal
      title={title}
      testId="arrival-person-action"
      onClose={onClose}
      closeDisabled={busy}
      protectChanges={false}
      initialFocus={moving ? 'first-input' : 'panel'}
      panelClassName={s.dialog}
    >
      <form
        className={s.formFields}
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy && (!moving || (day && !unchanged)))
            void onConfirm(moving ? { date: day, dormitory_id: dorm } : undefined);
        }}
      >
        <div>
          <strong>{person.name || 'Место без ФИО'}</strong>
          <p className={s.muted}>
            {source?.name} · {dateLabel(plan.date, true)}
          </p>
        </div>
        {moving ? (
          <>
            <label className={s.inputField}>
              Дата заезда
              <input
                type="date"
                required
                disabled={busy}
                value={day}
                onChange={(event) => setDay(event.target.value)}
              />
            </label>
            <label className={s.inputField}>
              Общежитие
              <select
                value={dorm}
                disabled={busy}
                onChange={(event) => setDorm(Number(event.target.value))}
              >
                {dormitories
                  .filter((item) => !item.is_archived)
                  .map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                      {item.client_name && item.client_name !== item.name
                        ? ` (${item.client_name})`
                        : ''}
                    </option>
                  ))}
              </select>
            </label>
            <p className={s.muted}>
              Измените дату или общежитие. В новом заезде сотрудник получит статус «Ожидается». Если
              на эту дату уже есть группа, сохранятся её общие сведения.
            </p>
          </>
        ) : action === 'delete' ? (
          <p>
            Строка исчезнет из плана и из списка заездов общежития. Карточка сотрудника сохранится.
          </p>
        ) : (
          <p>
            В общежитии появится статус «Отменил приезд». Сотрудник останется в списке, но больше не
            будет учитываться в числе ожидаемых.
          </p>
        )}
        {error && <p role="alert">{error}</p>}
        <div className={`dialog-actions ${s.dialogActions}`}>
          <ModalCancelButton className="btn btn--ghost btn--compact" disabled={busy}>
            Назад
          </ModalCancelButton>
          <button
            type="submit"
            className={`btn btn--compact ${action === 'delete' ? 'btn--danger' : 'btn--primary'}`}
            disabled={busy || (moving && (!day || unchanged))}
          >
            {busy ? 'Сохраняем…' : confirm}
          </button>
        </div>
      </form>
    </Modal>
  );
}
