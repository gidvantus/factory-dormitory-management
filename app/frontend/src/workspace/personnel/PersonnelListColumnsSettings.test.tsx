import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { EmployeeListField } from './employeeListFilters';
import { PersonnelListColumnsSettings } from './PersonnelListColumnsSettings';

it('сохраняет выбранные столбцы и отражает состояние изменений', async () => {
  const user = userEvent.setup();
  const onSave = vi.fn(async () => {});
  const onStateChange = vi.fn();
  const fields: EmployeeListField[] = [
    { id: 'full_name', label: 'Сотрудник / ФИО', kind: 'text' },
    { id: 'phone', label: 'Телефон', kind: 'text' },
  ];
  render(
    <PersonnelListColumnsSettings
      fields={fields}
      initial={['residence', 'source:custom_3:тип:text']}
      onSave={onSave}
      onStateChange={onStateChange}
    />,
  );

  expect(screen.queryByRole('checkbox', { name: 'Сотрудник / ФИО' })).not.toBeInTheDocument();
  expect(screen.getByRole('checkbox', { name: 'Проживание' })).toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'Телефон' })).not.toBeChecked();
  expect(onStateChange).toHaveBeenLastCalledWith({ dirty: false, busy: false });
  await user.click(screen.getByRole('checkbox', { name: 'Телефон' }));
  await user.click(screen.getByRole('checkbox', { name: 'Проживание' }));
  expect(onStateChange).toHaveBeenLastCalledWith({ dirty: true, busy: false });
  await user.click(screen.getByRole('button', { name: 'Сохранить столбцы' }));
  expect(onSave).toHaveBeenCalledWith(['source:custom_3:тип:text', 'phone']);
  expect(await screen.findByRole('status')).toHaveTextContent('Столбцы сохранены.');
  expect(onStateChange).toHaveBeenLastCalledWith({ dirty: false, busy: false });
});
