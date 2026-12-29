import { afterEach, expect, it, vi } from 'vitest';
import { subscribeToAccessDisabled } from '../auth/accessDisabled';
import { ApiError, request } from './client';
import { mockFetch } from '../test/mockFetch';

afterEach(() => vi.unstubAllGlobals());

/** Ошибка ответа: текст и разобранный `detail` важнее самого промиса. */
async function failure(): Promise<ApiError> {
  try {
    await request('/personnel/employees', { method: 'POST', body: '{}' });
  } catch (caught) {
    if (caught instanceof ApiError) return caught;
    throw caught;
  }
  throw new Error('Запрос не должен был завершиться успешно');
}

it('отдаёт объектный detail 409 вместе с текстом сервера', async () => {
  mockFetch(() => ({
    status: 409,
    body: {
      detail: {
        message: 'Сотрудник с таким табельным номером уже есть',
        employee: { id: 'employee-1', personnel_number: '00417' },
      },
    },
  }));

  const error = await failure();

  expect(error.status).toBe(409);
  expect(error.message).toBe('Сотрудник с таким табельным номером уже есть');
  expect(error.detail).toEqual({
    message: 'Сотрудник с таким табельным номером уже есть',
    employee: { id: 'employee-1', personnel_number: '00417' },
  });
});

it('собирает текст ошибки валидации 422 из списка FastAPI', async () => {
  mockFetch(() => ({
    status: 422,
    body: {
      detail: [
        {
          type: 'value_error',
          loc: ['body', 'file'],
          msg: 'Value error, Файл содержит 12000 строк — предел 10 000 строк.',
        },
      ],
    },
  }));

  const error = await failure();

  expect(error.status).toBe(422);
  expect(error.message).toBe('file: Файл содержит 12000 строк — предел 10 000 строк.');
});

it('не выдумывает текст, если сервер не объяснил отказ', async () => {
  mockFetch(() => ({ status: 500, body: {} }));

  const error = await failure();

  expect(error.status).toBe(500);
  expect(error.message).toBe('Запрос не удался (500)');
});

it('403 «Доступ отключён» уведомляет подписчиков экрана закрытого доступа', async () => {
  let notified = 0;
  const unsubscribe = subscribeToAccessDisabled(() => {
    notified += 1;
  });
  try {
    mockFetch(() => ({ status: 403, body: { detail: 'Доступ отключён' } }));

    const error = await failure();

    expect(error.status).toBe(403);
    expect(error.message).toBe('Доступ отключён');
    expect(notified).toBe(1);
  } finally {
    unsubscribe();
  }
});
