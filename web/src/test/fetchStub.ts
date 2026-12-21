import { vi } from 'vitest';
import type { User } from '../api/hooks';

export interface StubResult {
  status?: number;
  body?: unknown;
}

export type StubHandler = (init: RequestInit, url: string) => StubResult;

export function jsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as Response;
}

export function errorBody(
  code: string,
  detail: string,
  fields?: Record<string, string[]>,
): { code: string; detail: string; errors?: { field: string; code: string; detail: string }[] } {
  const body: {
    code: string;
    detail: string;
    errors?: { field: string; code: string; detail: string }[];
  } = { code, detail };
  if (fields !== undefined) {
    body.errors = Object.entries(fields).flatMap(([field, messages]) =>
      messages.map((message) => ({ field, code, detail: message })),
    );
  }
  return body;
}

/** Set (or clear) the CSRF cookie the API client reads for mutations. */
export function setCsrfCookie(value: string | null) {
  // biome-ignore lint/suspicious/noDocumentCookie: test mirrors the cookie the client echoes
  document.cookie =
    value === null
      ? 'dispatch_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
      : `dispatch_csrf=${value}`;
}

/**
 * Install a route-based fetch stub (MSW-free, matching client.test.ts style).
 * Keys are URL suffixes such as '/auth/me'; the first matching key wins.
 * Unmatched requests answer a JSON 404 in the backend error shape.
 */
export function installFetchStub(routes: Record<string, StubHandler>) {
  const fetchMock = vi.fn(async (url: string, init: RequestInit = {}) => {
    for (const [suffix, handler] of Object.entries(routes)) {
      if (String(url).includes(suffix)) {
        const result = handler(init, String(url));
        return jsonResponse(result.body ?? {}, result.status ?? 200);
      }
    }
    return jsonResponse(errorBody('not_found', 'Not Found'), 404, 'Not Found');
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

/** Parse a JSON request body captured by a stub handler. */
export function parseBody(init: RequestInit): Record<string, unknown> {
  return JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>;
}

export function makeUser(overrides: Partial<User> = {}): User {
  return {
    id: 1,
    username: 'alice',
    email: 'alice@example.com',
    display_name: 'Alice Admin',
    is_instance_admin: true,
    is_disabled: false,
    has_password: true,
    last_login_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

/** Standard auth routes: completed setup, a CSRF issuer, and a me handler. */
export function authRoutes(meHandler: StubHandler): Record<string, StubHandler> {
  return {
    '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': meHandler,
    '/auth/oidc/config': () => ({ body: { enabled: false } }),
    // AppShell polls the inbox badge on every authenticated screen.
    '/inbox/unread-count': () => ({ body: { unread: 0 } }),
  };
}
