import { useEffect, useState } from 'react';
import { api, ApiError } from '../../api/client';
import type { CellValue, InflowEntryForm } from '../../api/client';
import type { EmployeeLookup } from '../../api/personnel';
import { Modal } from '../../components/Modal';
import { EmployeePicker } from '../personnel/EmployeePicker';
import { identityKey } from './entryIdentity';
import { ResidentEntryFields } from './ResidentEntryFields';

export function InflowEntryDialog({
  dormitoryId,
  month,
  onClose,
  onSaved,
}: {
  dormitoryId: string;
  month: string;
  onClose: () => void;
  onSaved: () => void;
}): JSX.Element {
  const [form, setForm] = useState<InflowEntryForm | null>(null);
  const [values, setValues] = useState<Record<string, CellValue>>({});
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void api
      .inflowEntryForm(dormitoryId, month, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) {
          setForm(result);
          setError('');
        }
      })
      .catch((caught) => {
        if (!controller.signal.aborted)
          setError(caught instanceof ApiError ? caught.message : 'Не удалось загрузить форму.');
      });
    return () => controller.abort();
  }, [dormitoryId, month, attempt]);

  async function save(employee: EmployeeLookup): Promise<void> {
    if (!form) throw new Error('Форма ещё загружается');
    const identity = {
      full_name: employee.full_name,
      personnel_number: employee.personnel_number,
      phone: employee.phone,
    };
    const cells = Object.fromEntries(
      form.columns.map((column) => {
        const field = identityKey(column, form.identity_columns);
        return [
          String(column.id),
          field
            ? identity[field]
            : (values[String(column.id)] ?? (column.kind === 'checkbox' ? false : null)),
        ];
      }),
    );
    try {
      await api.createInflowEntry(dormitoryId, {
        employee_id: employee.id,
        month: form.month,
        schema_token: form.schema_token,
        values: cells,
      });
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        const updated = await api.inflowEntryForm(dormitoryId, month);
        setValues((current) =>
          Object.fromEntries(
            updated.columns
              .filter((column) =>
                form.columns.some((old) => old.id === column.id && old.kind === column.kind),
              )
              .map((column) => [String(column.id), current[String(column.id)] ?? null]),
          ),
        );
        setForm(updated);
      }
      throw caught;
    }
  }

  if (!form)
    return (
      <Modal title="Добавить в приток" testId="inflow-entry-loading" onClose={onClose}>
        {error ? (
          <>
            <p role="alert">{error}</p>
            <button className="link-button" type="button" onClick={() => setAttempt((n) => n + 1)}>
              Повторить
            </button>
          </>
        ) : (
          <p role="status">Загружаем поля…</p>
        )}
      </Modal>
    );

  return (
    <EmployeePicker
      dormitoryId={dormitoryId}
      tableKey="inflow"
      title="Добавить в приток"
      onClose={onClose}
      onSaved={onSaved}
      save={save}
      renderExtra={(employee) => (
        <ResidentEntryFields
          form={form}
          values={values}
          identity={{
            full_name: employee.full_name,
            personnel_number: employee.personnel_number,
            phone: employee.phone,
          }}
          identityReadOnly
          disabled={false}
          onChange={(key, value) => setValues((current) => ({ ...current, [key]: value }))}
          onIdentity={() => undefined}
        />
      )}
    />
  );
}
