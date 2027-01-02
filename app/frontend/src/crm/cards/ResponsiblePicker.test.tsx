import { useState } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mockFetch as mockApi } from '../../test/mockFetch';
import { ResponsiblePicker, type ResponsibleValue } from './ResponsiblePicker';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const EMPLOYEES = [
  { id: 11, full_name: 'Анна Смирнова', email: 'anna@example.com' },
  { id: 12, full_name: 'Пётр Иванов', email: 'petr@example.com' },
  { id: 13, full_name: 'Иван Кузнецов', email: 'ivan@example.com' },
];

function Harness({
  roleId,
  initial = { userId: null, name: null },
  edit = false,
}: {
  roleId: number | null;
  initial?: ResponsibleValue;
  edit?: boolean;
}) {
  const [value, setValue] = useState(initial);
  return (
    <div>
      <ResponsiblePicker roleId={roleId} value={value} onChange={setValue} edit={edit} />
      <output data-testid="responsible-value">{JSON.stringify(value)}</output>
    </div>
  );
}

describe('комбобокс ответственного', () => {
  it('без выбранной роли неактивен, показывает подсказку и текущее имя', () => {
    const fetchMock = mockApi(() => ({ status: 200, body: EMPLOYEES }));

    render(<Harness roleId={null} initial={{ userId: 99, name: 'Снимок Сотрудника' }} />);

    expect(screen.getByTestId('crm-responsible-hint')).toHaveTextContent(
      'Выберите роль ответственных в настройках',
    );
    const input = screen.getByTestId('crm-responsible-search');
    expect(input).toBeDisabled();
    expect(input).toHaveValue('Снимок Сотрудника');
    expect(screen.getByTestId('crm-responsible-clear')).toBeDisabled();
    expect(
      fetchMock.mock.calls.some((call) => String(call[0]).includes('/crm/directory/employees')),
    ).toBe(false);
  });

  it('загружает сотрудников, ищет по ФИО и email, выбирает кликом и Enter, очищает и слушает Esc', async () => {
    const fetchMock = mockApi((url) =>
      url.includes('/api/crm/directory/employees')
        ? { status: 200, body: EMPLOYEES }
        : { status: 404, body: {} },
    );
    const user = userEvent.setup();
    render(<Harness roleId={7} edit />);

    expect(await screen.findByTestId('crm-responsible-loading')).toHaveTextContent(
      'Загружаем сотрудников…',
    );
    await waitFor(() => expect(screen.queryByTestId('crm-responsible-loading')).toBeNull());
    expect(String(fetchMock.mock.calls[0][0])).toContain('/api/crm/directory/employees?role_id=7');

    const input = screen.getByTestId('crm-edit-responsible-search');
    expect(input).toBeEnabled();
    await user.click(input);
    expect(screen.getByTestId('crm-responsible-option-11')).toBeInTheDocument();
    expect(screen.getByTestId('crm-responsible-option-12')).toBeInTheDocument();
    expect(screen.getByTestId('crm-responsible-option-13')).toBeInTheDocument();

    await user.type(input, 'пётр');
    expect(screen.queryByTestId('crm-responsible-option-11')).toBeNull();
    expect(screen.getByTestId('crm-responsible-option-12')).toBeInTheDocument();
    await user.clear(input);
    await user.type(input, 'ANNA@EXAMPLE.COM');
    expect(screen.getByTestId('crm-responsible-option-11')).toBeInTheDocument();
    expect(screen.queryByTestId('crm-responsible-option-12')).toBeNull();
    await user.clear(input);
    await user.type(input, 'нет такого');
    expect(screen.getByTestId('crm-responsible-empty')).toHaveTextContent('Сотрудники не найдены');

    await user.clear(input);
    await user.click(screen.getByTestId('crm-responsible-option-12'));
    expect(screen.getByTestId('responsible-value')).toHaveTextContent(
      JSON.stringify({ userId: 12, name: 'Пётр Иванов' }),
    );
    expect(input).toHaveValue('Пётр Иванов');
    expect(screen.queryByTestId('crm-responsible-option-12')).toBeNull();

    await user.click(input);
    await user.type(input, 'Анна');
    await user.keyboard('{Enter}');
    expect(screen.getByTestId('responsible-value')).toHaveTextContent(
      JSON.stringify({ userId: 11, name: 'Анна Смирнова' }),
    );
    expect(input).toHaveValue('Анна Смирнова');

    await user.click(input);
    await user.keyboard('{Escape}');
    expect(screen.queryByTestId('crm-responsible-option-11')).toBeNull();
    expect(input).toHaveFocus();

    await user.click(screen.getByTestId('crm-edit-responsible-clear'));
    expect(screen.getByTestId('responsible-value')).toHaveTextContent(
      JSON.stringify({ userId: null, name: null }),
    );
    expect(input).toHaveValue('');
  });

  it('показывает снимок имени, даже если сотрудника нет в списке', async () => {
    mockApi(() => ({ status: 200, body: EMPLOYEES }));
    const user = userEvent.setup();
    render(<Harness roleId={7} initial={{ userId: 99, name: 'Уволенный Сотрудник' }} />);

    await waitFor(() => expect(screen.queryByTestId('crm-responsible-loading')).toBeNull());
    const input = screen.getByTestId('crm-responsible-search');
    expect(input).toHaveValue('Уволенный Сотрудник');
    await user.click(input);
    expect(screen.queryByTestId('crm-responsible-option-99')).toBeNull();
    expect(screen.getByTestId('crm-responsible-option-11')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(input).toHaveValue('Уволенный Сотрудник');
    expect(screen.getByTestId('crm-responsible-clear')).toBeInTheDocument();
  });

  it('показывает ошибку загрузки и повторяет запрос', async () => {
    let calls = 0;
    mockApi((url) => {
      if (!url.includes('/api/crm/directory/employees')) return { status: 404, body: {} };
      calls += 1;
      return calls === 1 ? { status: 500, body: {} } : { status: 200, body: EMPLOYEES };
    });
    const user = userEvent.setup();
    render(<Harness roleId={7} />);

    expect(await screen.findByTestId('crm-responsible-error')).toHaveTextContent(
      'Не удалось загрузить сотрудников. Попробуйте ещё раз.',
    );
    await user.click(screen.getByTestId('crm-responsible-retry'));
    await waitFor(() => expect(screen.queryByTestId('crm-responsible-error')).toBeNull());
    await user.click(screen.getByTestId('crm-responsible-search'));
    expect(await screen.findByTestId('crm-responsible-option-11')).toBeInTheDocument();
    expect(calls).toBe(2);
  });
});
