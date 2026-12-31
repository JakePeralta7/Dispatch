import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, CSRF_COOKIE } from './client';
import { xhrUploadAttachment } from './upload';

type XhrHandler = (xhr: MockXhr) => void;

class MockXhr {
  static queue: XhrHandler[] = [];
  static requests: MockXhr[] = [];

  method = '';
  url = '';
  headers: Record<string, string> = {};
  body: unknown;
  withCredentials = false;
  status = 0;
  statusText = '';
  responseText = '';
  upload: { onprogress: ((event: ProgressEvent) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;

  open(method: string, url: string): void {
    this.method = method;
    this.url = url;
  }

  setRequestHeader(name: string, value: string): void {
    this.headers[name] = value;
  }

  send(body: unknown): void {
    this.body = body;
    MockXhr.requests.push(this);
    const handler = MockXhr.queue.shift();
    if (handler) handler(this);
  }

  abort(): void {
    this.onabort?.();
  }

  respond(status: number, body: unknown, statusText = ''): void {
    this.status = status;
    this.statusText = statusText;
    this.responseText = JSON.stringify(body);
    this.onload?.();
  }
}

const setCsrfCookie = (value: string) => {
  // biome-ignore lint/suspicious/noDocumentCookie: test sets the CSRF cookie the client reads
  document.cookie = `${CSRF_COOKIE}=${value}`;
};
const clearCsrfCookie = () => {
  // biome-ignore lint/suspicious/noDocumentCookie: test clears the cookie set above
  document.cookie = `${CSRF_COOKIE}=; expires=Thu, 01 Jan 1970 00:00:00 GMT`;
};

describe('xhrUploadAttachment CSRF retry', () => {
  beforeEach(() => {
    MockXhr.queue = [];
    MockXhr.requests = [];
    vi.stubGlobal('XMLHttpRequest', MockXhr);
    clearCsrfCookie();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    clearCsrfCookie();
  });

  it('retries exactly once on csrf_invalid 403 with refreshed cookie', async () => {
    setCsrfCookie('stale-token');
    MockXhr.queue.push((xhr) => {
      setCsrfCookie('fresh-token');
      xhr.respond(403, { code: 'csrf_invalid', detail: 'CSRF token missing or invalid.' });
    });
    MockXhr.queue.push((xhr) => {
      xhr.respond(200, { id: 7, filename: 'a.txt' });
    });

    await expect(
      xhrUploadAttachment({ taskId: 1, file: new File(['hi'], 'a.txt') }),
    ).resolves.toEqual({ id: 7, filename: 'a.txt' });

    expect(MockXhr.requests).toHaveLength(2);
    expect(MockXhr.requests[0]?.headers['X-CSRF-Token']).toBe('stale-token');
    expect(MockXhr.requests[1]?.headers['X-CSRF-Token']).toBe('fresh-token');
  });

  it('does not retry a non-csrf_invalid CSRF-shaped 403', async () => {
    setCsrfCookie('token-123');
    MockXhr.queue.push((xhr) => {
      xhr.respond(403, { code: 'forbidden', detail: 'csrf marker in detail but wrong code' });
    });

    const error = await xhrUploadAttachment({
      taskId: 1,
      file: new File(['hi'], 'a.txt'),
    }).catch((e: unknown) => e);

    expect(MockXhr.requests).toHaveLength(1);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(403);
    expect((error as ApiError).code).toBe('forbidden');
  });
});
