import {
  describeHttpClientContract,
  type HttpConformanceFetchMock,
} from '@jakeperalta7/ui-components/test/http-conformance';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiGet, apiPost, apiRequest, CSRF_COOKIE } from './client';

const fetchMock = vi.fn();

function jsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as Response;
}

function errorBody(code: string, detail: string) {
  return { code, detail };
}

const setCsrfCookie = (value: string) => {
  // biome-ignore lint/suspicious/noDocumentCookie: test sets the CSRF cookie the client reads
  document.cookie = `${CSRF_COOKIE}=${value}`;
};
const clearCsrfCookie = () => {
  // biome-ignore lint/suspicious/noDocumentCookie: test clears the cookie set above
  document.cookie = `${CSRF_COOKIE}=; expires=Thu, 01 Jan 1970 00:00:00 GMT`;
};

describe('apiRequest', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    clearCsrfCookie();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    clearCsrfCookie();
  });

  it('sends API requests to /api/v1 with same-origin credentials and a JSON content type', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ value: 42 }));

    await expect(apiGet<{ value: number }>('/thing')).resolves.toEqual({ value: 42 });

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/thing',
      expect.objectContaining({ method: 'GET', credentials: 'same-origin' }),
    );
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json');
  });

  it('maps the canonical {code, detail, errors} error body onto ApiError', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        {
          code: 'validation_error',
          detail: 'Request validation failed.',
          errors: [{ field: 'name', code: 'missing', detail: 'Field required' }],
        },
        422,
        'Unprocessable Entity',
      ),
    );

    const error = await apiGet('/thing').catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.name).toBe('ApiError');
    expect(apiError.code).toBe('validation_error');
    expect(apiError.status).toBe(422);
    expect(apiError.message).toBe('Request validation failed.');
    expect(apiError.fields).toEqual({ name: ['Field required'] });
  });

  it('maps the canonical problem+json envelope onto ApiError', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        {
          type: 'about:blank',
          title: 'Validation error',
          status: 422,
          detail: 'Request validation failed.',
          instance: '/api/v1/projects/1/tasks',
          code: 'validation_error',
          request_id: 'req-123',
          errors: [
            { field: 'title', code: 'missing', detail: 'Field required' },
            { field: 'title', code: 'string_type', detail: 'Input should be a string' },
          ],
        },
        422,
        'Unprocessable Entity',
      ),
    );

    const error = (await apiGet('/thing').catch((e: unknown) => e)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe('validation_error');
    expect(error.status).toBe(422);
    // Canonical detail is the message.
    expect(error.message).toBe('Request validation failed.');
    // The shared ApiError exposes title/detail/requestId; the raw problem
    // envelope (including `type`) stays available on `body`.
    expect((error.body as { type?: string }).type).toBe('about:blank');
    expect(error.title).toBe('Validation error');
    expect(error.requestId).toBe('req-123');
    expect(error.errors).toEqual([
      { field: 'title', code: 'missing', detail: 'Field required' },
      { field: 'title', code: 'string_type', detail: 'Input should be a string' },
    ]);
    // The fields view is derived from the canonical errors array.
    expect(error.fields).toEqual({
      title: ['Field required', 'Input should be a string'],
    });
  });

  it('prefers canonical detail over title', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { code: 'not_found', detail: 'canonical', title: 'Not found' },
        404,
        'Not Found',
      ),
    );

    const error = (await apiGet('/thing').catch((e: unknown) => e)) as ApiError;

    expect(error.code).toBe('not_found');
    expect(error.message).toBe('canonical');
  });

  it('no longer reads the legacy message alias', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ code: 'not_found', message: 'legacy' }, 404, 'Not Found'),
    );

    const error = (await apiGet('/thing').catch((e: unknown) => e)) as ApiError;

    expect(error.code).toBe('not_found');
    expect(error.message).toBe('Not Found');
  });

  it('accepts a bare detail body (FastAPI HTTPException shape)', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'nope' }, 409, 'Conflict'));

    const error = (await apiGet('/thing').catch((e: unknown) => e)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe('http_error');
    expect(error.status).toBe(409);
    expect(error.message).toBe('nope');
  });

  it('falls back to http_error and statusText for an unrecognized body', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ unexpected: true }, 409, 'Conflict'));

    const error = (await apiGet('/thing').catch((e: unknown) => e)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe('http_error');
    expect(error.status).toBe(409);
    expect(error.message).toBe('Conflict');
  });

  it('echoes the CSRF cookie on mutating requests only', async () => {
    setCsrfCookie('token-123');
    fetchMock.mockResolvedValue(jsonResponse({ ok: true }));

    await apiGet('/read');
    const readInit = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(readInit.headers).get('X-CSRF-Token')).toBeNull();

    await apiPost('/write', { value: 1 });
    const writeInit = fetchMock.mock.calls[1][1] as RequestInit;
    expect(new Headers(writeInit.headers).get('X-CSRF-Token')).toBe('token-123');
  });

  it('primes the CSRF cookie before a mutating request when it is absent', async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url === '/api/v1/auth/csrf') {
        setCsrfCookie('primed-token');
        return jsonResponse({ csrf_token: 'primed-token' });
      }
      return jsonResponse({ ok: true });
    });

    await expect(apiPost('/write', { value: 1 })).resolves.toEqual({ ok: true });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/auth/csrf');
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe('GET');
    const writeInit = fetchMock.mock.calls[1][1] as RequestInit;
    expect(new Headers(writeInit.headers).get('X-CSRF-Token')).toBe('primed-token');
  });

  it('does not prime again when the CSRF cookie is already present', async () => {
    setCsrfCookie('token-123');
    fetchMock.mockResolvedValue(jsonResponse({ ok: true }));

    await apiPost('/write', { value: 1 });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/write');
  });

  it('still sends the mutation when the priming GET fails', async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url === '/api/v1/auth/csrf') {
        return jsonResponse(errorBody('server_error', 'boom'), 500, 'Server Error');
      }
      return jsonResponse({ ok: true });
    });

    await expect(apiPost('/write', { value: 1 })).resolves.toEqual({ ok: true });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/write');
  });

  it('retries exactly once on a csrf_invalid 403, carrying the refreshed cookie', async () => {
    setCsrfCookie('stale-token');
    fetchMock
      .mockImplementationOnce(async () => {
        // Simulate the server minting a fresh CSRF cookie on the 403 response.
        setCsrfCookie('fresh-token');
        return jsonResponse(errorBody('csrf_invalid', 'CSRF token missing or invalid.'), 403);
      })
      .mockResolvedValueOnce(jsonResponse({ updated: true }));

    await expect(apiPost('/write', { value: 1 })).resolves.toEqual({ updated: true });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    const retryInit = fetchMock.mock.calls[1][1] as RequestInit;
    expect(new Headers(retryInit.headers).get('X-CSRF-Token')).toBe('fresh-token');
  });

  it('surfaces a second csrf_invalid 403 as an ApiError after exactly one retry', async () => {
    setCsrfCookie('stale-token');
    fetchMock
      .mockImplementationOnce(async () => {
        setCsrfCookie('fresh-token');
        return jsonResponse(errorBody('csrf_invalid', 'CSRF token missing or invalid.'), 403);
      })
      .mockResolvedValueOnce(
        jsonResponse(errorBody('csrf_invalid', 'CSRF token missing or invalid.'), 403),
      );

    const error = await apiPost('/write', { value: 1 }).catch((e: unknown) => e);

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe('csrf_invalid');
    expect((error as ApiError).status).toBe(403);
    expect((error as ApiError).message).toBe('CSRF token missing or invalid.');
  });

  it('does not retry a genuine authorization 403', async () => {
    setCsrfCookie('token-123');
    fetchMock.mockResolvedValue(
      jsonResponse(errorBody('forbidden', 'You do not have permission to edit this task.'), 403),
    );

    const error = await apiPost('/write', { value: 1 }).catch((e: unknown) => e);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect((error as ApiError).code).toBe('forbidden');
  });

  it('maps a request timeout to the Dispatch timeout error', async () => {
    vi.useFakeTimers();
    try {
      fetchMock.mockImplementation(
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener('abort', () => reject(init.signal?.reason), {
              once: true,
            });
          }),
      );

      const request = apiGet('/slow', { timeout: 5000 });
      const assertion = expect(request).rejects.toThrow('Request timed out after 5s');
      await vi.advanceTimersByTimeAsync(5000);
      await assertion;
    } finally {
      vi.useRealTimers();
    }
  });

  it('normalizes a network failure to ApiError status 0', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));

    const error = (await apiGet('/thing').catch((e: unknown) => e)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(0);
    expect(error.code).toBe('network_error');
    expect(error.message).toBe('Failed to fetch');
  });

  it('surfaces a 401 as an ApiError with status and code', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(errorBody('unauthorized', 'Sign in required.'), 401, 'Unauthorized'),
    );

    const error = (await apiGet('/me').catch((e: unknown) => e)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(401);
    expect(error.code).toBe('unauthorized');
    expect(error.message).toBe('Sign in required.');
  });

  it('does not retry a csrf_invalid 403 on a non-mutating request', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(errorBody('csrf_invalid', 'CSRF token missing or invalid.'), 403),
    );

    const error = (await apiGet('/read').catch((e: unknown) => e)) as ApiError;

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(error.code).toBe('csrf_invalid');
  });

  it('forwards caller aborts to the request signal', async () => {
    const caller = new AbortController();
    let internalSignal: AbortSignal | undefined;
    fetchMock.mockImplementation((_url: string, init: RequestInit) => {
      internalSignal = init.signal ?? undefined;
      return new Promise((_resolve, reject) => {
        internalSignal?.addEventListener(
          'abort',
          () => reject(internalSignal?.reason ?? new DOMException('Aborted', 'AbortError')),
          { once: true },
        );
      });
    });

    const reason = new Error('cancelled');
    const request = apiGet('/thing', { signal: caller.signal });
    caller.abort(reason);

    await expect(request).rejects.toBe(reason);
    expect(internalSignal).toBeInstanceOf(AbortSignal);
    expect(internalSignal).not.toBe(caller.signal);
    expect(internalSignal?.aborted).toBe(true);
  });

  // Shared HTTP client contract (EAB-48): the generic transport cases
  // (204, canonical/legacy envelopes, network, abort, timeout, CSRF retry)
  // run from ui-components against this host's real request function. The
  // cases above stay host-specific: API prefix/credentials, Dispatch error
  // message/fields policy, CSRF cookie rotation and non-mutating policy.
  describeHttpClientContract({
    request: (input, init) => apiRequest(input, init),
    setCsrfToken: (token) => {
      if (token === null) clearCsrfCookie();
      else setCsrfCookie(token);
    },
    fetchMock: fetchMock as unknown as HttpConformanceFetchMock,
    timeoutMs: 30_000,
    csrf: {},
  });
});
