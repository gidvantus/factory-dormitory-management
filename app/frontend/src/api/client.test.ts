import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  MEMBER_LIMIT_HEADER,
  request,
  requestBlob,
  waitForDormitoryWrites,
} from './client';
import { mockFetch } from '../test/mockFetch';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function jsonResponse(
  status: number,
  body: unknown,
  headers: Record<string, string> = {},
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

function stubFetch(response: Response | (() => Promise<Response>)): ReturnType<typeof vi.fn> {
  const fake = vi.fn(
    typeof response === 'function' ? response : async () => response,
  ) as unknown as ReturnType<typeof vi.fn>;
  vi.stubGlobal('fetch', fake);
  return fake;
}

describe('request', () => {
  it('шлёт cookie, JSON-заголовок и возвращает разобранное тело', async () => {
    const fake = stubFetch(jsonResponse(200, { id: 3 }));

    await expect(request<{ id: number }>('/thing')).resolves.toEqual({ id: 3 });

    const [, init] = fake.mock.calls[0];
    expect(init.credentials).toBe('include');
    expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
  });

  it('не ставит Content-Type для FormData', async () => {
    const fake = stubFetch(jsonResponse(200, {}));
    const body = new FormData();

    await request('/upload', { method: 'POST', body });

    expect(fake.mock.calls[0][1].headers).toEqual({});
  });

  it('204 возвращает undefined, а не пытается читать JSON', async () => {
    stubFetch(new Response(null, { status: 204 }));

    await expect(request('/remove', { method: 'DELETE' })).resolves.toBeUndefined();
  });

  it('на не-JSON теле отдаёт общий текст с кодом', async () => {
    stubFetch(new Response('<html>502</html>', { status: 502 }));

    await expect(request('/broken')).rejects.toMatchObject({
      status: 502,
      message: 'Запрос не удался (502)',
    });
  });

  it('на 401 берёт detail как есть', async () => {
    stubFetch(jsonResponse(401, { detail: 'Требуется авторизация' }));

    await expect(request('/private')).rejects.toThrow('Требуется авторизация');
  });

  it('на 422 собирает текст валидации из списка detail', async () => {
    stubFetch(
      jsonResponse(422, {
        detail: [
          { loc: ['body', 'inn'], msg: 'Value error, ИНН должен состоять из 10 цифр' },
          { loc: ['body', 'name'], msg: 'обязательное поле' },
          { loc: ['body'], msg: '' },
          'мусор',
        ],
      }),
    );

    await expect(request('/org')).rejects.toThrow(
      'inn: ИНН должен состоять из 10 цифр; name: обязательное поле',
    );
  });

  it('на теле без detail отдаёт общий текст', async () => {
    stubFetch(jsonResponse(409, { message: 'не то поле' }));

    await expect(request('/conflict')).rejects.toThrow('Запрос не удался (409)');
  });

  it('помечает 409 по пределу мест заголовком', async () => {
    stubFetch(jsonResponse(409, { detail: 'Предел мест' }, { [MEMBER_LIMIT_HEADER]: 'seats' }));

    const error = (await request('/members').catch((reason: unknown) => reason)) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(409);
    expect(error.memberLimit).toBe(true);
    expect(error.name).toBe('ApiError');
  });

  it('пробрасывает сетевую ошибку', async () => {
    stubFetch(async () => {
      throw new TypeError('Failed to fetch');
    });

    await expect(request('/offline')).rejects.toThrow('Failed to fetch');
  });
});

describe('requestBlob', () => {
  it('возвращает двоичный ответ', async () => {
    stubFetch(
      new Response(new Blob(['pdf'], { type: 'application/pdf' }), {
        status: 200,
        headers: { 'Content-Type': 'application/pdf' },
      }),
    );

    const blob = await requestBlob('/file.pdf');

    expect(blob.type).toBe('application/pdf');
    expect(blob).toBeInstanceOf(Blob);
  });
});

describe('waitForDormitoryWrites', () => {
  it('ждёт незавершённую запись и пропускает успешную', async () => {
    stubFetch(jsonResponse(200, {}));

    const write = request('/dormitories/7/settings', { method: 'PUT', body: '{}' });
    await waitForDormitoryWrites('7');
    await write;
  });

  it('падает 409, если запись завершилась ошибкой', async () => {
    stubFetch(jsonResponse(500, { detail: 'сервер упал' }));

    const write = request('/dormitories/7/settings', { method: 'PUT', body: '{}' }).catch(
      () => undefined,
    );
    await expect(waitForDormitoryWrites('7')).rejects.toMatchObject({
      status: 409,
      message: 'Сначала исправьте ошибки сохранения данных.',
    });
    await write;
  });

  it('падает 409, если на странице есть несохранённая ошибка', async () => {
    stubFetch(jsonResponse(200, {}));
    const errorNode = document.createElement('div');
    errorNode.dataset.saveState = 'error';
    document.body.append(errorNode);

    await expect(waitForDormitoryWrites('7')).rejects.toMatchObject({
      status: 409,
    });

    errorNode.remove();
  });
});

describe('mockFetch', () => {
  it('подменяет fetch и возвращает ответ', async () => {
    const fake = mockFetch(() => ({ status: 200, body: { ok: true } }));

    const response = await request<{ ok: boolean }>('/ok');

    expect(response).toEqual({ ok: true });
    expect(fake).toHaveBeenCalledTimes(1);
  });
});
