import { useEffect, useState } from 'react';
import { personnelApi } from '../../api/personnel';
import type { PersonnelData } from '../../api/personnel';
import { Modal, ModalCancelButton } from '../../components/Modal';
import { employeeListFields } from './employeeListFilters';
import type { EmployeeListField } from './employeeListFilters';
import { message } from './helpers';
import { PersonnelBlockIcon } from './PersonnelBlockIcon';
import { PersonnelCardColumnsSettings } from './PersonnelCardColumnsDialog';
import { PersonnelListColumnsSettings } from './PersonnelListColumnsSettings';
import type { PersonnelPageExtension } from './PersonnelPageExtension';
import personnelStyles from './Personnel.module.css';
import styles from './PersonnelSettingsDialog.module.css';

const pages = [
  ['tabs', 'Подвкладки'],
  ['cards', 'Карточки сотрудников'],
  ['columns', 'Столбцы списка'],
] as const;
type Page = (typeof pages)[number][0];
const idle = { dirty: false, busy: false };

export function PersonnelSettingsButton({
  onClick,
  disabled,
}: {
  onClick: () => void;
  disabled?: boolean;
}): JSX.Element {
  return (
    <button
      type="button"
      className="btn btn--outline btn--compact"
      onClick={onClick}
      disabled={disabled}
    >
      <PersonnelBlockIcon name="settings" /> Настройки
    </button>
  );
}

export function PersonnelSettingsDialog({
  initialPage,
  dormitory,
  tabs,
  columns,
  onCardsSaved,
  onClose,
}: {
  initialPage: Page;
  dormitory: number | null;
  tabs?: NonNullable<PersonnelPageExtension['settings']>['tabs'];
  columns?: {
    fields: EmployeeListField[];
    initial: readonly string[];
    onSave: (ids: string[]) => Promise<void>;
  };
  onCardsSaved: () => void;
  onClose: () => void;
}): JSX.Element {
  const [page, setPage] = useState(initialPage);
  const [state, setState] = useState(idle);
  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, []);

  return (
    <Modal
      title="Настройки персонала"
      testId="personnel-settings"
      panelClassName={`${personnelStyles.modal} ${styles.panel}`}
      initialFocus="panel"
      dirty={state.dirty}
      closeDisabled={state.busy}
      onClose={onClose}
    >
      <nav className={styles.pages} aria-label="Разделы настроек персонала">
        {pages
          .filter(([key]) => key !== 'tabs' || tabs)
          .map(([key, label]) => (
            <ModalCancelButton
              className="btn btn--tab btn--compact"
              aria-pressed={page === key}
              key={key}
              disabled={state.busy}
              when={page !== key}
              onClick={() => {
                if (page === key) return;
                setState(idle);
                setPage(key);
              }}
            >
              {label}
            </ModalCancelButton>
          ))}
      </nav>
      <div className={styles.content} key={page}>
        {page === 'tabs' && tabs?.(onClose)}
        {page === 'cards' && (
          <PersonnelCardColumnsSettings
            initialDormitory={dormitory}
            onSaved={onCardsSaved}
            onStateChange={setState}
          />
        )}
        {page === 'columns' &&
          (columns ? (
            <PersonnelListColumnsSettings {...columns} onStateChange={setState} />
          ) : (
            <LoadListColumnsSettings onStateChange={setState} />
          ))}
      </div>
    </Modal>
  );
}

function LoadListColumnsSettings({
  onStateChange,
}: {
  onStateChange: (state: typeof idle) => void;
}): JSX.Element {
  const [data, setData] = useState<PersonnelData | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void personnelApi.workspace(controller.signal, { employees: 'none' }).then(
      (workspace) => {
        if (!controller.signal.aborted) setData(workspace);
      },
      (caught: unknown) => {
        if (!controller.signal.aborted) setError(message(caught));
      },
    );
    return () => controller.abort();
  }, [attempt]);

  if (error)
    return (
      <p className={personnelStyles.error} role="alert">
        {error}{' '}
        <button
          className="link-button"
          type="button"
          onClick={() => {
            setError('');
            setAttempt((value) => value + 1);
          }}
        >
          Повторить
        </button>
      </p>
    );
  if (!data) return <p role="status">Загружаем настройки списка…</p>;
  return (
    <PersonnelListColumnsSettings
      fields={employeeListFields(data, { dormitory: null, scope: [] })}
      initial={data.preferences.employee_list_columns ?? ['residence']}
      onStateChange={onStateChange}
      onSave={async (ids) => {
        const preferences = await personnelApi.preferences({
          ...data.preferences,
          employee_list_columns: ids,
        });
        setData({ ...data, preferences });
      }}
    />
  );
}
