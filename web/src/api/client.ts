/**
 * Unified HTTP client for API communication.
 *
 * Contract with the backend (Task 6 implements the server side):
 * - Requests go to `/api/v1` with `credentials: 'same-origin'`.
 * - Error bodies are `{code, message, fields?}` (see `app/errors.py`); they
 *   surface as a thrown `ApiError` carrying code/message/fields/status.
 * - Double-submit CSRF: mutating requests echo the `dispatch_csrf` cookie as
 *   the `X-CSRF-Token` header. On a `403` whose error code is `csrf_invalid`
 *   the server mints a fresh CSRF cookie on that response; the client then
 *   re-reads the cookie and retries the request exactly once. A second
 *   `csrf_invalid` (or any other failure) surfaces as an `ApiError`.
 */

export const API_BASE_URL = '/api/v1';
export const CSRF_COOKIE = 'dispatch_csrf';
export const CSRF_HEADER = 'X-CSRF-Token';
export const CSRF_INVALID_CODE = 'csrf_invalid';

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export interface FetchOptions extends RequestInit {
  timeout?: number;
}

export interface ApiErrorBody {
  code: string;
  message: string;
  fields?: Record<string, string[]>;
}

/**
 * Error raised for a non-2xx response, mirroring the backend error body:
 * `code` and `message` always, `fields` on validation failures, plus the
 * HTTP `status` so callers can branch without matching message strings.
 */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly fields?: Record<string, string[]>;

  constructor(body: ApiErrorBody, status: number) {
    super(body.message);
    this.name = 'ApiError';
    this.code = body.code;
    this.status = status;
    if (body.fields !== undefined) {
      this.fields = body.fields;
    }
  }
}

function readCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

/** The current CSRF cookie value, for the one XHR upload path (upload.ts). */
export function readCsrfToken(): string | null {
  return readCookie(CSRF_COOKIE);
}

function parseErrorBody(data: unknown, status: number, statusText: string): ApiErrorBody {
  if (data !== null && typeof data === 'object') {
    const record = data as Record<string, unknown>;
    const code = typeof record.code === 'string' && record.code ? record.code : 'http_error';
    const message =
      typeof record.message === 'string' && record.message
        ? record.message
        : statusText || `HTTP ${status}`;
    const fields =
      record.fields !== null && typeof record.fields === 'object'
        ? (record.fields as Record<string, string[]>)
        : undefined;
    return fields === undefined ? { code, message } : { code, message, fields };
  }
  return { code: 'http_error', message: statusText || `HTTP ${status}` };
}

/**
 * True for the DOMException browsers throw when an AbortController fires.
 * A DOMException is not an `instanceof Error` in every browser, which used
 * to turn every timeout into "Unknown API error occurred".
 */
function isAbortError(error: unknown): boolean {
  if (typeof DOMException !== 'undefined' && error instanceof DOMException) {
    return error.name === 'AbortError' || error.name === 'TimeoutError';
  }
  return error instanceof Error && error.name === 'AbortError';
}

function resolveUrl(endpoint: string): string {
  if (/^https?:\/\//.test(endpoint)) return endpoint;
  return `${API_BASE_URL}${endpoint.startsWith('/') ? endpoint : `/${endpoint}`}`;
}

/**
 * Performs one API request and resolves with the parsed JSON body
 * (`undefined` for empty bodies such as 204 responses).
 *
 * @param endpoint - API path relative to `/api/v1` (leading slash optional)
 * @param options - fetch options plus an optional request timeout in ms
 */
export async function apiRequest<T = unknown>(
  endpoint: string,
  options: FetchOptions = {},
): Promise<T> {
  const { timeout = 30000, ...fetchOptions } = options;
  const method = (fetchOptions.method ?? 'GET').toUpperCase();
  const isMutating = MUTATING_METHODS.has(method);
  const externalSignal = fetchOptions.signal;
  const url = resolveUrl(endpoint);
  const controller = new AbortController();
  const abortFromCaller = () => controller.abort(externalSignal?.reason);

  if (externalSignal?.aborted) {
    controller.abort(externalSignal.reason);
  } else {
    externalSignal?.addEventListener('abort', abortFromCaller, { once: true });
  }
  let timedOut = false;
  const timeoutId = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeout);

  try {
    // The loop runs at most twice: a `csrf_invalid` 403 carries a freshly
    // minted CSRF cookie, so re-reading it and retrying exactly once recovers
    // from a rotated/expired cookie. Any other failure — including a second
    // `csrf_invalid` — surfaces as an ApiError.
    for (let attempt = 0; ; attempt++) {
      const csrfToken = isMutating ? readCookie(CSRF_COOKIE) : null;
      const headers = new Headers(fetchOptions.headers);
      if (!(fetchOptions.body instanceof FormData)) {
        headers.set('Content-Type', headers.get('Content-Type') ?? 'application/json');
      }
      if (csrfToken && !headers.has(CSRF_HEADER)) {
        headers.set(CSRF_HEADER, csrfToken);
      }
      const response = await fetch(url, {
        ...fetchOptions,
        signal: controller.signal,
        credentials: 'same-origin',
        headers,
      });

      if (!response.ok) {
        const errorData: unknown = await response.json().catch(() => null);
        const body = parseErrorBody(errorData, response.status, response.statusText);
        if (
          response.status === 403 &&
          attempt === 0 &&
          isMutating &&
          body.code === CSRF_INVALID_CODE
        ) {
          continue;
        }
        throw new ApiError(body, response.status);
      }

      const text = await response.text();
      return (text ? JSON.parse(text) : undefined) as T;
    }
  } catch (error) {
    if (isAbortError(error)) {
      throw new Error(
        timedOut ? `Request timed out after ${Math.round(timeout / 1000)}s` : 'Request cancelled',
      );
    }
    if (error instanceof Error) {
      throw error;
    }
    throw new Error('Unknown API error occurred');
  } finally {
    clearTimeout(timeoutId);
    externalSignal?.removeEventListener('abort', abortFromCaller);
  }
}

/** Convenience GET request helper. */
export async function apiGet<T = unknown>(endpoint: string, options?: FetchOptions): Promise<T> {
  return apiRequest<T>(endpoint, { ...options, method: 'GET' });
}

/** Convenience POST request helper. */
export async function apiPost<T = unknown>(
  endpoint: string,
  data?: unknown,
  options?: FetchOptions,
): Promise<T> {
  return apiRequest<T>(endpoint, {
    ...options,
    method: 'POST',
    body: data === undefined ? undefined : JSON.stringify(data),
  });
}

/** Convenience PUT request helper. */
export async function apiPut<T = unknown>(
  endpoint: string,
  data?: unknown,
  options?: FetchOptions,
): Promise<T> {
  return apiRequest<T>(endpoint, {
    ...options,
    method: 'PUT',
    body: data === undefined ? undefined : JSON.stringify(data),
  });
}

/** Convenience PATCH request helper. */
export async function apiPatch<T = unknown>(
  endpoint: string,
  data?: unknown,
  options?: FetchOptions,
): Promise<T> {
  return apiRequest<T>(endpoint, {
    ...options,
    method: 'PATCH',
    body: data === undefined ? undefined : JSON.stringify(data),
  });
}

/** Convenience DELETE request helper. */
export async function apiDelete<T = unknown>(endpoint: string, options?: FetchOptions): Promise<T> {
  return apiRequest<T>(endpoint, { ...options, method: 'DELETE' });
}
