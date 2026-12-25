import { useEffect, useRef } from 'react';
import { EmployeeCardLink } from '../EmployeeCardLink';
import type { ArrivalManager, Employee } from '../../../api/personnel';
import { WorkingTable } from '../../../components/WorkingTable';
import { FieldControl } from './ArrivalFields';
import type { Field, Person } from './data';
import { MAX_PEOPLE, PEOPLE_PAGE_SIZE } from './data';
import s from './Arrivals.module.css';

export function PeopleEditor({
  people,
  count,
  fields,
  showNames = true,
  currentManager,
  managers = [],
  focusRow,
  onAddRow,
  page,
  onPage,
  onChange,
  onPick,
  onEmployeeChange,
  zoomKey,
}: {
  people: Person[];
  count: number;
  fields: Field[];
  showNames?: boolean;
  currentManager?: string;
  managers?: ArrivalManager[];
  focusRow?: number;
  onAddRow?: () => void;
  page: number;
  onPage: (page: number) => void;
  onChange: (index: number, person: Person) => void;
  onPick?: (index: number) => void;
  onEmployeeChange?: (employee: Employee) => void;
  zoomKey?: string;
}): JSX.Element {
  const pages = Math.max(1, Math.ceil(count / PEOPLE_PAGE_SIZE));
  const currentPage = Math.min(page, pages - 1);
  const offset = currentPage * PEOPLE_PAGE_SIZE;
  const end = Math.min(count, offset + PEOPLE_PAGE_SIZE);
  const nameLabel = showNames ? 'ФИО' : 'Сотрудник';
  const pickButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (focusRow === undefined) return;
    const frame = requestAnimationFrame(() => pickButton.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [focusRow]);
  return (
    <section className={s.peopleEditor} aria-label="Приезжающие">
      <div className={s.sectionHeading}>
        <div>
          <h3>Приезжающие</h3>
          <p className={s.muted}>
            Выберите сотрудника для каждой строки. ФИО, Т/н и телефон можно изменить только в
            карточке сотрудника.
          </p>
        </div>
        <span className={s.peopleCount}>Строк: {count}</span>
      </div>
      {count ? (
        <div
          className={s.peopleEditScroll}
          role="region"
          aria-label="ФИО и поля каждого человека"
          tabIndex={0}
        >
          <WorkingTable
            className={s.peopleEditTable}
            zoomKey={zoomKey}
            pasteCells
            columns={[
              { id: 'number', label: '№' },
              { id: 'name', label: nameLabel, minWidth: 224 },
              ...fields.map((field) => ({
                id: field.id,
                label: field.label,
                kind: field.type,
                minWidth:
                  field.type === 'date' || field.employeeField === 'phone' ? 164 : undefined,
              })),
              {
                id: 'system:manager',
                label: 'Менеджер',
                kind: 'text',
                minWidth: 220,
                fixedEnd: true,
              },
            ]}
          >
            <thead>
              <tr>
                <th scope="col">№</th>
                <th scope="col">{nameLabel}</th>
                {fields.map((field) => (
                  <th scope="col" key={field.id}>
                    {field.label}
                    {field.required && <span className={s.required}> *</span>}
                  </th>
                ))}
                <th scope="col">Менеджер</th>
              </tr>
            </thead>
            <tbody>
              {people.slice(offset, end).map((person, index) => {
                const number = offset + index;
                const selected = Boolean(person.name.trim() || person.employeeId);
                const original =
                  person.savedRow && person.savedRow.employeeId === person.employeeId
                    ? person.savedRow
                    : undefined;
                const manager = original ? original.managerName : currentManager;
                const name = showNames
                  ? person.name.trim() || 'ФИО не указано'
                  : 'Сотрудник выбран';
                return (
                  <tr
                    key={person.id}
                    data-testid="arrival-person-row"
                    data-person-number={number + 1}
                  >
                    <th scope="row">{number + 1}</th>
                    <td>
                      <div className={s.personSlot}>
                        {person.employeeId ? (
                          <EmployeeCardLink
                            employeeId={person.employeeId}
                            name={showNames ? name : 'Карточка'}
                            onEmployeeChange={onEmployeeChange}
                            linkTestId={`arrival-person-link-${number}`}
                            textTestId={`arrival-person-name-${number}`}
                            className={s.personSlotName}
                          />
                        ) : (
                          <span
                            className={selected ? s.personSlotName : s.personSlotEmpty}
                            title={selected ? name : undefined}
                          >
                            {selected ? name : 'Сотрудник не выбран'}
                          </span>
                        )}
                        <button
                          type="button"
                          className={
                            selected
                              ? `link-button ${s.personSlotAction}`
                              : `btn btn--ghost btn--compact ${s.personSlotAction}`
                          }
                          data-testid={`arrival-person-pick-${number}`}
                          ref={focusRow === number ? pickButton : undefined}
                          disabled={!onPick}
                          onClick={() => onPick?.(number)}
                        >
                          {selected ? 'Заменить' : 'Выбрать сотрудника'}
                        </button>
                      </div>
                    </td>
                    {fields.map((field) => (
                      <td key={field.id}>
                        <FieldControl
                          compact
                          field={field}
                          accessibleLabel={`${field.label}, человек ${number + 1}`}
                          value={person.values[field.id]}
                          onChange={(value) =>
                            onChange(number, {
                              ...person,
                              values: { ...person.values, [field.id]: value },
                            })
                          }
                        />
                      </td>
                    ))}
                    <td className={s.managerName}>
                      {managers.length ? (
                        <select
                          aria-label={`Менеджер, человек ${number + 1}`}
                          value={person.managerId ?? ''}
                          onChange={(event) =>
                            onChange(number, {
                              ...person,
                              managerId: Number(event.target.value) || undefined,
                            })
                          }
                        >
                          <option value="">
                            {manager || 'Выберите менеджера'}
                            {!original && manager && ' (вы)'}
                          </option>
                          {managers
                            .filter(
                              (item) =>
                                item.id !== original?.managerId || item.id === person.managerId,
                            )
                            .map((item) => (
                              <option key={item.id} value={item.id}>
                                {item.full_name}
                              </option>
                            ))}
                        </select>
                      ) : (
                        manager || '—'
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </WorkingTable>
        </div>
      ) : (
        <p className={s.empty}>Укажите целое количество человек от 1 до 10 000.</p>
      )}
      {(onAddRow || pages > 1) && (
        <div className={s.peopleFooter}>
          {onAddRow && (
            <button
              type="button"
              className="btn btn--ghost btn--compact"
              onClick={onAddRow}
              disabled={!count || count >= MAX_PEOPLE}
              aria-label="Добавить строку"
            >
              + Добавить строку
            </button>
          )}
          {pages > 1 && (
            <div className={s.peoplePagination}>
              <button
                type="button"
                className="btn btn--ghost btn--compact"
                disabled={currentPage === 0}
                onClick={() => onPage(currentPage - 1)}
              >
                Назад
              </button>
              <span>
                Строки {offset + 1}–{end} из {count}
              </span>
              <button
                type="button"
                className="btn btn--ghost btn--compact"
                disabled={currentPage === pages - 1}
                onClick={() => onPage(currentPage + 1)}
              >
                Далее
              </button>
            </div>
          )}
        </div>
      )}
      {!fields.length && (
        <p className={s.previewNote}>
          В «Настроить поля» выберите для нужного поля «Напротив каждого ФИО», чтобы добавить
          столбец в этот список.
        </p>
      )}
    </section>
  );
}
