/**
 * Unified HTTP client for API communication.
 *
 * Contract with the backend (Task 6 implements the server side):
 * - Requests go to `/api/v1` with `credentials: 'same-origin'`.
 * - Error bodies are the canonical `application/problem+json` envelope
 *   (`{type, title, status, detail, instance, code, request_id?, errors?}`
 *   plus the legacy `message`/`fields` aliases; see `app/errors.py`). They
 *   surface as a thrown `ApiError` carrying code/message/fields/status.
 * - Double-submit CSRF: mutating requests echo the `dispatch_csrf` cookie as
 *   the `X-CSRF-Token` header. On a `403` whose error code is `csrf_invalid`
 *   the server mints a fresh CSRF cookie on that response; the client then
 *   re-reads the cookie and retries the request exactly once. A second
 *   `csrf_invalid` (or any other failure) surfaces as an `ApiError`.
 */

import type { FieldError } from './types';

export const API_BASE_URL = '/api/v1';
export const CSRF_COOKIE = 'dispatch_csrf';
export const CSRF_HEADER = 'X-CSRF-Token';
export const CSRF_INVALID_CODE = 'csrf_invalid';

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export interface FetchOptions extends RequestInit {
  timeout?: number;
}

/**
 * Normalized error body: always `code` + `message`, plus the canonical
 * problem+json members and the legacy `fields` map when the server sent
 * them. `message` is the canonical `detail` when present, else the legacy
 * `message`/`title`/`detail`, so callers keep one string.
 */
export interface ApiErrorBody {
  code: string;
  message: string;
  type?: string;
  title?: string;
  request_id?: string;
  errors?: FieldError[];
  /** Deprecated server alias for `errors`, as a field -> messages map. */
  fields?: Record<string, string[]>;
}

/**
 * Error raised for a non-2xx response. `code` and `message` are always
 * set, `fields` on validation failures (the legacy alias or a map derived
 * from `errors`), plus the HTTP `status` and the canonical
 * `requestId`/`errors` so callers can branch and correlate without
 * matching message strings.
 */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly type?: string;
  readonly title?: string;
  readonly requestId?: string;
  readonly errors?: FieldError[];
  readonly fields?: Record<string, string[]>;

  constructor(body: ApiErrorBody, status: number) {
    super(body.message);
    this.name = 'ApiError';
    this.code = body.code;
    this.status = status;
    if (body.type !== undefined) this.type = body.type;
    if (body.title !== undefined) this.title = body.title;
    if (body.request_id !== undefined) this.requestId = body.request_id;
    if (body.errors !== undefined) this.errors = body.errors;
    if (body.fields !== undefined) this.fields = body.fields;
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

function nonEmptyString(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined;
}

/** Keep only well-formed entries of the canonical `errors` array. */
function parseFieldErrors(value: unknown): FieldError[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const errors: FieldError[] = [];
  for (const entry of value) {
    if (entry === null || typeof entry !== 'object') continue;
    const record = entry as Record<string, unknown>;
    if (typeof record.field !== 'string' || typeof record.detail !== 'string') continue;
    errors.push({
      field: record.field,
      code: nonEmptyString(record.code) ?? 'invalid',
      detail: record.detail,
    });
  }
  return errors.length > 0 ? errors : undefined;
}

/** The legacy `fields` map equivalent of a canonical `errors` array. */
function fieldsFromErrors(errors: FieldError[] | undefined): Record<string, string[]> | undefined {
  if (errors === undefined) return undefined;
  const fields: Record<string, string[]> = {};
  for (const error of errors) {
    const messages = fields[error.field] ?? [];
    messages.push(error.detail);
    fields[error.field] = messages;
  }
  return fields;
}

function parseErrorBody(data: unknown, status: number, statusText: string): ApiErrorBody {
  if (data !== null && typeof data === 'object' && !Array.isArray(data)) {
    const record = data as Record<string, unknown>;
    const errors = parseFieldErrors(record.errors);
    const legacyFields =
      record.fields !== null && typeof record.fields === 'object' && !Array.isArray(record.fields)
        ? (record.fields as Record<string, string[]>)
        : undefined;
    const body: ApiErrorBody = {
      code: nonEmptyString(record.code) ?? 'http_error',
      // Canonical `detail` is authoritative; the legacy `message` alias and
      // a bare FastAPI `detail` still parse during the migration.
      message:
        nonEmptyString(record.detail) ??
        nonEmptyString(record.message) ??
        nonEmptyString(record.title) ??
        (statusText || `HTTP ${status}`),
    };
    const type = nonEmptyString(record.type);
    if (type !== undefined) body.type = type;
    const title = nonEmptyString(record.title);
    if (title !== undefined) body.title = title;
    const requestId = nonEmptyString(record.request_id);
    if (requestId !== undefined) body.request_id = requestId;
    const fields = legacyFields ?? fieldsFromErrors(errors);
    if (fields !== undefined) body.fields = fields;
    if (errors !== undefined) body.errors = errors;
    return body;
  }
  return { code: 'http_error', message: statusText || `HTTP ${status}` };
}

/**
 * Build the thrown `ApiError` from a raw error body. Shared by the fetch
 * client and the XHR upload transport so both parse the same envelope.
 */
export function apiErrorFromBody(data: unknown, status: number, statusText = ''): ApiError {
  return new ApiError(parseErrorBody(data, status, statusText), status);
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
        const error = apiErrorFromBody(errorData, response.status, response.statusText);
        if (
          response.status === 403 &&
          attempt === 0 &&
          isMutating &&
          error.code === CSRF_INVALID_CODE
        ) {
          continue;
        }
        throw error;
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
