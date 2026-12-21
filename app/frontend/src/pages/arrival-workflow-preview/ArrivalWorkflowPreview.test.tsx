import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { ArrivalWorkflowPreview } from './ArrivalWorkflowPreview';

it('для каждой даты показывает результаты из общежитий без действий', async () => {
  const user = userEvent.setup();
  render(<ArrivalWorkflowPreview />);
  const list = within(screen.getByRole('list', { name: 'Люди: Северное' }));
  expect(list.getByText('Приехал')).toBeInTheDocument();
  expect(list.getByText('Не приехал')).toBeInTheDocument();
  expect(list.getAllByText('Ожидается')).toHaveLength(2);
  expect(list.getAllByRole('button')).toHaveLength(4);
  await user.click(screen.getByRole('button', { name: /29 окт/ }));
  const next = within(screen.getByRole('list', { name: 'Люди: Северное' }));
  expect(next.getByText('Павел Ильин')).toBeInTheDocument();
  expect(next.getByText('Ожидается')).toBeInTheDocument();
  expect(next.getAllByRole('button')).toHaveLength(1);
});

it('в полной информации доступны скрытые поля и история отметок', async () => {
  const user = userEvent.setup();
  render(<ArrivalWorkflowPreview />);
  expect(screen.queryByText(/Встреча у проходной/)).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Полная информация ↗' }));
  const modal = within(screen.getByRole('dialog'));
  expect(modal.getByText(/Встреча у проходной/)).toBeInTheDocument();
  const person = within(modal.getByTestId('workflow-person-mikhail'));
  expect(person.getByText('Не приехал')).toBeInTheDocument();
  await user.click(person.getByText('История отметок · 1'));
  expect(person.getByText(/Не приехал · 2026/)).toBeVisible();
  expect(
    modal.queryByRole('button', { name: /Прибыл|Приехал|Не приехал|Перенести|Изменить статус/ }),
  ).not.toBeInTheDocument();
});
