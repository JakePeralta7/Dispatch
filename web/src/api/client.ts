/**
 * Unified HTTP client for API communication.
 *
 * Transport lives in ui-components (`@jakeperalta7/ui-components/lib/http`):
 * `fetchJson` composes the timeout signal, resolves empty bodies as
 * `undefined` and rejects with one shared `ApiError`. This module keeps only
 * the Dispatch policy on top of it:
 * - Requests go to `/api/v1` with `credentials: 'same-origin'`.
 * - Error bodies are the canonical `application/problem+json` envelope
 *   (`{type, title, status, detail, instance, code, request_id?, errors?}`;
 *   see `app/errors.py`). The shared parser is canonical-only (it reads
 *   `title`, a string `detail`, `code`, `request_id` and `errors`); on top
 *   of it Dispatch keeps its `detail > title` message precedence and
 *   `http_error` fallback code, and `fields` is derived from `errors`.
 * - Double-submit CSRF: mutating requests echo the `dispatch_csrf` cookie as
 *   the `X-CSRF-Token` header. If the cookie is absent the client first
 *   primes it with `GET /auth/csrf` (forgivingly; see `ensureCsrfCookie`).
 *   On a `403` whose error code is `csrf_invalid` the server mints a fresh
 *   CSRF cookie on that response; the retry hook re-reads the cookie and
 *   retries the request exactly once. A second `csrf_invalid` (or any other
 *   failure) surfaces as an `ApiError`.
 */

import {
  ApiError,
  fetchJson,
  parseApiErrorBody,
  type RetryContext,
  TimeoutError,
} from '@jakeperalta7/ui-components/lib/http';

// One error class for the whole app: the shared HTTP layer's ApiError.
export { ApiError } from '@jakeperalta7/ui-components/lib/http';

export const API_BASE_URL = '/api/v1';
export const CSRF_COOKIE = 'dispatch_csrf';
export const CSRF_HEADER = 'X-CSRF-Token';
export const CSRF_INVALID_CODE = 'csrf_invalid';

const DEFAULT_TIMEOUT_MS = 30_000;

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export interface FetchOptions extends RequestInit {
  timeout?: number;
}

function readCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

/** The current CSRF cookie value, for the one XHR upload path (upload.ts). */
export function readCsrfToken(): string | null {
  return readCookie(CSRF_COOKIE);
}

function nonEmptyString(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined;
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

/**
 * Build the thrown `ApiError` from a raw error body. The shared parser
 * normalizes the canonical `errors` array (exposing the derived `fields`
 * view); the code and message keep Dispatch's historical fallbacks so
 * existing call sites and copy do not change.
 */
export function apiErrorFromBody(
  data: unknown,
  status: number,
  statusText = '',
  url?: string,
): ApiError {
  const parsed = parseApiErrorBody(data, {
    status,
    statusText,
    ...(url === undefined ? {} : { url }),
  });
  const record = asRecord(data);
  return new ApiError({
    status,
    code: (record ? nonEmptyString(record.code) : undefined) ?? 'http_error',
    message:
      (record ? nonEmptyString(record.detail) : undefined) ??
      (record ? nonEmptyString(record.title) : undefined) ??
      (statusText || `HTTP ${status}`),
    title: parsed.title,
    detail: parsed.detail,
    errors: parsed.errors,
    requestId: parsed.requestId,
    body: data,
    url,
  });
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

/** Headers for one attempt: JSON content type plus the current CSRF cookie. */
function buildHeaders(
  base: HeadersInit | undefined,
  isMutating: boolean,
  body: BodyInit | null | undefined,
): Headers {
  const headers = new Headers(base);
  if (!(body instanceof FormData)) {
    headers.set('Content-Type', headers.get('Content-Type') ?? 'application/json');
  }
  const csrfToken = isMutating ? readCookie(CSRF_COOKIE) : null;
  if (csrfToken && !headers.has(CSRF_HEADER)) {
    headers.set(CSRF_HEADER, csrfToken);
  }
  return headers;
}

let csrfPrime: Promise<void> | null = null;

/**
 * Ensure the dispatch_csrf cookie exists before a mutating request. The GET
 * mints a fresh cookie; failures are swallowed because the mutation's own
 * csrf_invalid retry recovers and surfaces a genuine failure as an ApiError.
 * Concurrent callers share one in-flight prime. The prime goes through
 * `sendRequest` (not `apiRequest`), so it cannot recurse.
 */
export async function ensureCsrfCookie(): Promise<void> {
  if (typeof document === 'undefined' || readCookie(CSRF_COOKIE) !== null) return;
  if (csrfPrime === null) {
    csrfPrime = sendRequest<unknown>('/auth/csrf', { method: 'GET' }, false)
      .then(() => undefined)
      .catch(() => undefined)
      .finally(() => {
        csrfPrime = null;
      });
  }
  await csrfPrime;
}

async function sendRequest<T>(
  endpoint: string,
  options: FetchOptions,
  isMutating: boolean,
): Promise<T> {
  const { timeout = DEFAULT_TIMEOUT_MS, ...fetchOptions } = options;
  const url = resolveUrl(endpoint);
  const init: RequestInit = {
    ...fetchOptions,
    credentials: 'same-origin',
    headers: buildHeaders(fetchOptions.headers, isMutating, fetchOptions.body),
  };

  // One-shot retry: a csrf_invalid 403 carries a freshly minted cookie, so
  // re-reading it and retrying exactly once recovers from a rotated/expired
  // token. Any other failure (including a second csrf_invalid) is terminal.
  const retry = isMutating
    ? ({ error, init: failedInit }: RetryContext): RequestInit | false => {
        if (error.status === 403 && error.code === CSRF_INVALID_CODE) {
          return {
            ...failedInit,
            headers: buildHeaders(fetchOptions.headers, true, fetchOptions.body),
          };
        }
        return false;
      }
    : undefined;

  try {
    const result = await fetchJson<T>(url, init, {
      timeoutMs: timeout,
      parseError: (response, body) =>
        apiErrorFromBody(body, response.status, response.statusText, response.url || url),
      ...(retry === undefined ? {} : { retry }),
    });
    return result as T;
  } catch (error) {
    // Keep the historical Dispatch timeout/abort contract on top of the
    // shared transport (TimeoutError and caller abort reasons respectively).
    if (error instanceof TimeoutError) {
      throw new Error(`Request timed out after ${Math.round(error.timeoutMs / 1000)}s`);
    }
    if (isAbortError(error)) {
      throw new Error('Request cancelled');
    }
    throw error;
  }
}

/**
 * Performs one API request through the shared `fetchJson` and resolves with
 * the parsed JSON body (`undefined` for empty bodies such as 204 responses).
 * Mutating requests first ensure the CSRF cookie is present.
 *
 * @param endpoint - API path relative to `/api/v1` (leading slash optional)
 * @param options - fetch options plus an optional request timeout in ms
 */
export async function apiRequest<T = unknown>(
  endpoint: string,
  options: FetchOptions = {},
): Promise<T> {
  const method = (options.method ?? 'GET').toUpperCase();
  const isMutating = MUTATING_METHODS.has(method);
  if (isMutating) {
    await ensureCsrfCookie();
  }
  return sendRequest<T>(endpoint, options, isMutating);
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
