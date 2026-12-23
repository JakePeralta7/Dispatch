import { readFileSync } from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { describe, expect, it, vi } from 'vitest';
import { webRoot } from '../../test/webRoot';

const ORIGIN = 'http://localhost';
const source = readFileSync(path.join(webRoot(), 'public', 'sw.js'), 'utf8');

type FetchLike = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

function keyOf(request: RequestInfo | URL): string {
  if (typeof request === 'string') return new URL(request, ORIGIN).href;
  if (request instanceof URL) return request.href;
  return request.url;
}

class FakeCache {
  readonly entries = new Map<string, Response>();

  constructor(private readonly fetchImpl: FetchLike) {}

  async put(request: RequestInfo | URL, response: Response): Promise<void> {
    this.entries.set(keyOf(request), response.clone());
  }

  async match(request: RequestInfo | URL): Promise<Response | undefined> {
    return this.entries.get(keyOf(request))?.clone();
  }

  async add(request: RequestInfo | URL): Promise<void> {
    const response = await this.fetchImpl(request);
    if (!response.ok) throw new Error(`could not cache ${keyOf(request)}`);
    this.entries.set(keyOf(request), response.clone());
  }

  async keys(): Promise<Request[]> {
    return [...this.entries.keys()].map((url) => new Request(url));
  }

  async delete(request: RequestInfo | URL): Promise<boolean> {
    return this.entries.delete(keyOf(request));
  }
}

class FakeCacheStorage {
  readonly stores = new Map<string, FakeCache>();

  constructor(private readonly fetchImpl: FetchLike) {}

  async open(name: string): Promise<FakeCache> {
    let cache = this.stores.get(name);
    if (cache === undefined) {
      cache = new FakeCache(this.fetchImpl);
      this.stores.set(name, cache);
    }
    return cache;
  }

  async keys(): Promise<string[]> {
    return [...this.stores.keys()];
  }

  async delete(name: string): Promise<boolean> {
    return this.stores.delete(name);
  }
}

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

interface FakeClient {
  focus?: () => Promise<void>;
  postMessage?: (message: unknown) => void;
}

interface HarnessOptions {
  fetchImpl?: FetchLike;
  clients?: FakeClient[];
}

function createHarness(options: HarnessOptions = {}) {
  const listeners = new Map<string, ((event: unknown) => void)[]>();
  const posted: unknown[] = [];
  const fetchImpl =
    options.fetchImpl ?? ((async () => jsonResponse({ items: [] })) as unknown as FetchLike);
  const fetchSpy = vi.fn(fetchImpl);
  const skipWaiting = vi.fn(async () => {});
  const showNotification = vi.fn(async () => {});
  const openWindow = vi.fn(async () => {});
  const clients = options.clients ?? [{ postMessage: (message: unknown) => posted.push(message) }];
  const self = {
    location: new URL(ORIGIN + '/'),
    addEventListener: (type: string, handler: (event: unknown) => void) => {
      const list = listeners.get(type) ?? [];
      list.push(handler);
      listeners.set(type, list);
    },
    skipWaiting,
    registration: { showNotification },
    clients: {
      claim: vi.fn(async () => {}),
      matchAll: vi.fn(async () => clients),
      openWindow,
    },
  };
  const caches = new FakeCacheStorage(fetchSpy);
  const context = vm.createContext({
    self,
    caches,
    fetch: fetchSpy,
    Headers,
    Response,
    Request,
    URL,
    Promise,
    console,
  });
  vm.runInContext(source, context);

  const dispatch = (type: string, event: unknown) => {
    for (const handler of listeners.get(type) ?? []) handler(event);
  };

  const dispatchFetch = (request: unknown): Promise<Response> | undefined => {
    let responded: Promise<Response> | undefined;
    dispatch('fetch', {
      request,
      respondWith: (promise: Promise<Response>) => {
        responded = promise;
      },
    });
    return responded;
  };

  const dispatchExtendable = async (type: string, event: Record<string, unknown>) => {
    const waits: Promise<unknown>[] = [];
    dispatch(type, {
      ...event,
      waitUntil: (promise: Promise<unknown>) => waits.push(promise),
    });
    await Promise.allSettled(waits);
  };

  return {
    caches,
    dispatch,
    dispatchExtendable,
    dispatchFetch,
    fetchSpy,
    openWindow,
    posted,
    showNotification,
    skipWaiting,
  };
}

function getRequest(path: string): Request {
  return new Request(ORIGIN + path);
}

function navigationRequest(path: string) {
  return { url: ORIGIN + path, method: 'GET', mode: 'navigate', destination: 'document' };
}

describe('service worker', () => {
  it('precaches the app shell on install', async () => {
    const harness = createHarness({
      fetchImpl: async () => new Response('<html>shell</html>', { status: 200 }),
    });

    await harness.dispatchExtendable('install', {});

    const shell = harness.caches.stores.get('dispatch-shell-v3');
    expect(shell).toBeDefined();
    expect([...(shell?.entries.keys() ?? [])].sort()).toEqual(
      expect.arrayContaining([`${ORIGIN}/`, `${ORIGIN}/manifest.json`]),
    );
    expect(harness.skipWaiting).toHaveBeenCalled();
  });

  it('deletes stale dispatch caches on activate but keeps unrelated ones', async () => {
    const harness = createHarness();
    await harness.caches.open('dispatch-shell-v0');
    await harness.caches.open('dispatch-api-v0');
    await harness.caches.open('unrelated-cache');

    await harness.dispatchExtendable('activate', {});

    const names = await harness.caches.keys();
    expect(names).not.toContain('dispatch-shell-v0');
    expect(names).not.toContain('dispatch-api-v0');
    expect(names).toContain('unrelated-cache');
  });

  it('intercepts only cacheable API GETs', () => {
    const harness = createHarness();

    expect(
      harness.dispatchFetch(new Request(ORIGIN + '/api/v1/projects', { method: 'POST' })),
    ).toBeUndefined();
    expect(harness.dispatchFetch(getRequest('/api/v1/auth/me'))).toBeUndefined();
    expect(harness.dispatchFetch(getRequest('/api/v1/ws/tickets'))).toBeUndefined();
    expect(harness.dispatchFetch(getRequest('/api/v1/settings'))).toBeUndefined();
    expect(harness.dispatchFetch(getRequest('/api/v1/admin/users'))).toBeUndefined();
    expect(harness.dispatchFetch(getRequest('/api/v1/search?q=login'))).toBeUndefined();
    expect(
      harness.dispatchFetch(getRequest('/api/v1/projects/1/export?format=json')),
    ).toBeUndefined();
    expect(harness.dispatchFetch(getRequest('/api/v1/attachments/3/download'))).toBeUndefined();
    expect(harness.dispatchFetch(getRequest('/api/v1/projects/1/tasks?limit=500'))).toBeDefined();
  });

  it('serves a cached API GET offline and tells the page how old it is', async () => {
    let online = true;
    const harness = createHarness({
      fetchImpl: async () => {
        if (!online) throw new TypeError('Failed to fetch');
        return jsonResponse({ items: [{ id: 1 }] });
      },
    });
    const path = '/api/v1/projects/1/tasks?limit=500';

    const live = await harness.dispatchFetch(getRequest(path));
    expect(await live?.json()).toEqual({ items: [{ id: 1 }] });
    const apiCache = harness.caches.stores.get('dispatch-api-v3');
    const stored = await apiCache?.match(new Request(ORIGIN + path));
    expect(Number(stored?.headers.get('X-Dispatch-Cached-At'))).toBeGreaterThan(0);

    online = false;
    const cached = await harness.dispatchFetch(getRequest(path));
    expect(cached?.status).toBe(200);
    expect(await cached?.json()).toEqual({ items: [{ id: 1 }] });
    expect(harness.posted).toEqual([
      expect.objectContaining({
        type: 'dispatch:api-cache-served',
        url: ORIGIN + path,
        cachedAt: expect.any(Number),
      }),
    ]);
  });

  it('rejects an uncached API GET offline instead of fabricating a response', async () => {
    const harness = createHarness({
      fetchImpl: async () => {
        throw new TypeError('Failed to fetch');
      },
    });

    await expect(harness.dispatchFetch(getRequest('/api/v1/projects/9'))).rejects.toThrow(
      'Failed to fetch',
    );
  });

  it('serves the cached shell for navigations when offline', async () => {
    const harness = createHarness({
      fetchImpl: async () => new Response('<html>shell</html>', { status: 200 }),
    });
    await harness.dispatchExtendable('install', {});

    const response = await harness.dispatchFetch(navigationRequest('/projects/1'));

    expect(await response?.text()).toBe('<html>shell</html>');
  });

  it('falls back to the offline page when no shell is cached', async () => {
    let online = true;
    const harness = createHarness({
      fetchImpl: async (input) => {
        if (!online) throw new TypeError('Failed to fetch');
        return new Response(`cached ${keyOf(input as RequestInfo)}`, { status: 200 });
      },
    });
    await harness.dispatchExtendable('install', {});
    const shell = harness.caches.stores.get('dispatch-shell-v3');
    await shell?.delete('/');
    online = false;

    const navigation = await harness.dispatchFetch(navigationRequest('/projects/2'));

    expect(await navigation?.text()).toContain('/offline.html');
  });

  it('caches hashed static assets and serves them without the network', async () => {
    const harness = createHarness({
      fetchImpl: async () => new Response('console.log(1)', { status: 200 }),
    });
    const asset = getRequest('/assets/index-abc123.js');

    await harness.dispatchFetch(asset);
    const callsAfterFirst = harness.fetchSpy.mock.calls.length;
    const second = await harness.dispatchFetch(getRequest('/assets/index-abc123.js'));

    expect(await second?.text()).toBe('console.log(1)');
    expect(harness.fetchSpy.mock.calls.length).toBe(callsAfterFirst);
  });

  it('wakes open clients for a background sync', async () => {
    const harness = createHarness();

    await harness.dispatchExtendable('sync', { tag: 'dispatch-offline-queue' });

    expect(harness.posted).toContainEqual({ type: 'dispatch:replay-queue' });
  });

  it('clears every API cache on request but keeps the shell', async () => {
    const harness = createHarness();
    await harness.dispatchFetch(getRequest('/api/v1/projects'));
    expect(harness.caches.stores.has('dispatch-api-v3')).toBe(true);
    await harness.dispatchExtendable('install', {});

    await harness.dispatchExtendable('message', { data: { type: 'dispatch:clear-api-cache' } });

    expect(harness.caches.stores.has('dispatch-api-v3')).toBe(false);
    expect(harness.caches.stores.has('dispatch-shell-v3')).toBe(true);
  });

  it('never stores non-SPA navigation documents as the app shell', async () => {
    let online = true;
    const harness = createHarness({
      fetchImpl: async (input) => {
        if (!online) throw new TypeError('Failed to fetch');
        const url = keyOf(input as RequestInfo);
        if (url.includes('/api/')) return jsonResponse({ items: [] });
        if (url.endsWith('/docs')) {
          return new Response('<html>swagger</html>', {
            headers: { 'Content-Type': 'text/html' },
          });
        }
        return new Response('<html>shell</html>', {
          headers: { 'Content-Type': 'text/html' },
        });
      },
    });
    await harness.dispatchExtendable('install', {});

    await harness.dispatchFetch(navigationRequest('/api/v1/projects'));
    await harness.dispatchFetch(navigationRequest('/docs'));
    const shell = harness.caches.stores.get('dispatch-shell-v3');
    expect(await (await shell?.match('/'))?.text()).toBe('<html>shell</html>');

    online = false;
    const response = await harness.dispatchFetch(navigationRequest('/projects/1'));
    expect(await response?.text()).toBe('<html>shell</html>');
  });

  it('shows the generic push payload and keeps only the deep link', async () => {
    const harness = createHarness();

    await harness.dispatchExtendable('push', {
      data: {
        json: () => ({
          title: 'Dispatch',
          body: 'You have a new task assignment.',
          tag: 'dispatch-notification-1',
          url: '/projects/1?task=2',
          data: { notification_id: 1, task_id: 2 },
        }),
      },
    });

    expect(harness.showNotification).toHaveBeenCalledWith(
      'Dispatch',
      expect.objectContaining({
        body: 'You have a new task assignment.',
        tag: 'dispatch-notification-1',
        data: { notification_id: 1, task_id: 2, url: '/projects/1?task=2' },
      }),
    );
  });

  it('sanitizes an unsafe deep link and survives a malformed payload', async () => {
    const harness = createHarness();

    await harness.dispatchExtendable('push', {
      data: {
        json: () => ({ url: 'https://evil.example/steal', body: 42 }),
      },
    });
    expect(harness.showNotification).toHaveBeenCalledWith(
      'Dispatch',
      expect.objectContaining({
        body: 'You have new activity in Dispatch.',
        data: { url: '/inbox' },
      }),
    );

    // Dot segments normalize to `//evil.example`, which is another origin.
    await harness.dispatchExtendable('push', {
      data: { json: () => ({ url: '/..//evil.example' }) },
    });
    expect(harness.showNotification).toHaveBeenLastCalledWith(
      'Dispatch',
      expect.objectContaining({ data: { url: '/inbox' } }),
    );

    await harness.dispatchExtendable('push', {
      data: {
        json: () => {
          throw new SyntaxError('not json');
        },
      },
    });
    expect(harness.showNotification).toHaveBeenLastCalledWith(
      'Dispatch',
      expect.objectContaining({ data: { url: '/inbox' } }),
    );
  });

  it('focuses an open window and forwards the notification deep link', async () => {
    const focus = vi.fn(async () => {});
    const postMessage = vi.fn();
    const harness = createHarness({ clients: [{ focus, postMessage }] });

    await harness.dispatchExtendable('notificationclick', {
      notification: { close: vi.fn(), data: { url: '/projects/1?task=2' } },
    });

    expect(focus).toHaveBeenCalled();
    expect(postMessage).toHaveBeenCalledWith({
      type: 'dispatch:notification-navigate',
      url: '/projects/1?task=2',
    });
    expect(harness.openWindow).not.toHaveBeenCalled();
  });

  it('opens the sanitized deep link when no window is open', async () => {
    const harness = createHarness({ clients: [] });

    await harness.dispatchExtendable('notificationclick', {
      notification: { close: vi.fn(), data: { url: '//evil.example/x' } },
    });

    expect(harness.openWindow).toHaveBeenCalledWith('/inbox');
  });

  it('drops expired API cache entries instead of serving them offline', async () => {
    let online = true;
    const harness = createHarness({
      fetchImpl: async () => {
        if (!online) throw new TypeError('Failed to fetch');
        return jsonResponse({ items: [{ id: 1 }] });
      },
    });
    const path = '/api/v1/projects/1';
    await harness.dispatchFetch(getRequest(path));
    const cache = harness.caches.stores.get('dispatch-api-v3');
    const key = ORIGIN + path;
    const stored = await cache?.match(key);
    const stale = new Response(await stored?.text(), {
      status: 200,
      headers: {
        'Content-Type': 'application/json',
        'X-Dispatch-Cached-At': String(Date.now() - 8 * 24 * 60 * 60 * 1000),
      },
    });
    await cache?.put(new Request(key), stale);

    online = false;

    await expect(harness.dispatchFetch(getRequest(path))).rejects.toThrow('Failed to fetch');
    expect(await cache?.match(key)).toBeUndefined();
  });
});
