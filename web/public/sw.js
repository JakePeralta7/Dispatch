/*
 * Dispatch service worker.
 *
 * Served verbatim from web/public/sw.js (no bundler step), so it stays a
 * classic worker with no imports. Responsibilities:
 * - app-shell precache: index HTML, manifest, theme bootstrap, offline page;
 * - navigation: network-first, falling back to the cached shell (offline
 *   boot) and finally the standalone offline page;
 * - hashed static assets: cache-first (immutable filenames);
 * - safe API GETs: network-first with a cached fallback, restricted to an
 *   allowlist of read-only resource paths. Auth, CSRF, settings, admin,
 *   search/export/attachment endpoints and every non-GET request are never
 *   cached - mutations pass through untouched;
 * - cache versioning: bump CACHE_VERSION to invalidate everything; old
 *   `dispatch-*` caches are deleted on activate.
 *
 * Cached API responses carry X-Dispatch-Cached-At; when one is served the
 * page hears `dispatch:api-cache-served` so the offline banner can show how
 * old the data may be. Background Sync (`dispatch-offline-queue`) only wakes
 * open clients: the queue lives in page storage and replays there.
 */
'use strict';

const CACHE_VERSION = '1';
const CACHE_PREFIX = 'dispatch-';
const SHELL_CACHE = `${CACHE_PREFIX}shell-v${CACHE_VERSION}`;
const STATIC_CACHE = `${CACHE_PREFIX}static-v${CACHE_VERSION}`;
const API_CACHE = `${CACHE_PREFIX}api-v${CACHE_VERSION}`;
const CURRENT_CACHES = new Set([SHELL_CACHE, STATIC_CACHE, API_CACHE]);
const CACHED_AT_HEADER = 'X-Dispatch-Cached-At';

const SHELL_URLS = ['/', '/manifest.json', '/theme-init.js', '/offline.html'];
const OFFLINE_FALLBACK_URL = '/offline.html';

// Read-only resources that are useful offline: recently viewed projects and
// tasks, My Tasks fan-out, inbox, saved filters and workspaces. Everything
// else under /api/v1 stays network-only.
const CACHEABLE_API_PREFIXES = [
  '/api/v1/projects',
  '/api/v1/tasks',
  '/api/v1/inbox',
  '/api/v1/saved-filters',
  '/api/v1/workspaces',
];
// Never cached even under an allowed prefix: downloads, binaries, cursors.
const EXCLUDED_API_SEGMENTS = ['/export', '/attachments', '/activity'];
const API_CACHE_MAX_ENTRIES = 100;

const STATIC_DESTINATIONS = ['script', 'style', 'font', 'image'];

function matchesPrefix(path, prefix) {
  return path === prefix || path.startsWith(`${prefix}/`);
}

function isApiRequest(url) {
  return url.pathname === '/api/v1' || url.pathname.startsWith('/api/v1/');
}

/**
 * Whether a GET may be stored. Mutations are excluded by the method check;
 * auth/CSRF/session, WebSocket tickets, settings, admin and setup never enter
 * the cache.
 */
function isCacheableApiGet(request) {
  if (request.method !== 'GET') return false;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return false;
  const path = url.pathname;
  if (!isApiRequest(url)) return false;
  if (
    matchesPrefix(path, '/api/v1/auth') ||
    matchesPrefix(path, '/api/v1/ws') ||
    matchesPrefix(path, '/api/v1/settings') ||
    matchesPrefix(path, '/api/v1/admin') ||
    matchesPrefix(path, '/api/v1/setup')
  ) {
    return false;
  }
  if (EXCLUDED_API_SEGMENTS.some((segment) => path.includes(segment))) return false;
  return CACHEABLE_API_PREFIXES.some((prefix) => matchesPrefix(path, prefix));
}

function isStaticAsset(url, request) {
  return url.pathname.startsWith('/assets/') || STATIC_DESTINATIONS.includes(request.destination);
}

async function notifyClients(message) {
  const clientList = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  for (const client of clientList) {
    try {
      client.postMessage(message);
    } catch {
      // A closed client must not break the others.
    }
  }
}

async function stampResponse(response) {
  const headers = new Headers(response.headers);
  headers.set(CACHED_AT_HEADER, String(Date.now()));
  const body = await response.arrayBuffer();
  return new Response(body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

async function pruneApiCache(cache) {
  const requests = await cache.keys();
  if (requests.length <= API_CACHE_MAX_ENTRIES) return;
  const entries = [];
  for (const request of requests) {
    const response = await cache.match(request);
    const cachedAt = response ? Number(response.headers.get(CACHED_AT_HEADER)) || 0 : 0;
    entries.push({ request, cachedAt });
  }
  entries.sort((a, b) => a.cachedAt - b.cachedAt);
  const excess = entries.length - API_CACHE_MAX_ENTRIES;
  for (let index = 0; index < excess; index += 1) {
    await cache.delete(entries[index].request);
  }
}

async function handleNavigation(request) {
  try {
    const response = await fetch(request);
    if (response.ok) {
      const cache = await caches.open(SHELL_CACHE);
      await cache.put('/', response.clone());
    }
    return response;
  } catch (error) {
    const cache = await caches.open(SHELL_CACHE);
    const shell = await cache.match('/');
    if (shell) return shell;
    const offline = await cache.match(OFFLINE_FALLBACK_URL);
    if (offline) return offline;
    throw error;
  }
}

async function handleStaticAsset(request) {
  const cache = await caches.open(STATIC_CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  // Same-origin only (checked by the caller); an opaque response has
  // status 0 and is never cacheable anyway.
  if (response.ok) {
    await cache.put(request, response.clone());
  }
  return response;
}

async function handleApiGet(request) {
  const cache = await caches.open(API_CACHE);
  try {
    const response = await fetch(request);
    const contentType = response.headers.get('Content-Type') || '';
    const cacheControl = response.headers.get('Cache-Control') || '';
    if (
      response.ok &&
      response.status === 200 &&
      contentType.includes('application/json') &&
      !/no-store/i.test(cacheControl)
    ) {
      await cache.put(request, await stampResponse(response.clone()));
      await pruneApiCache(cache);
    }
    return response;
  } catch (error) {
    const cached = await cache.match(request);
    if (!cached) throw error;
    const cachedAt = Number(cached.headers.get(CACHED_AT_HEADER)) || 0;
    await notifyClients({
      type: 'dispatch:api-cache-served',
      url: request.url,
      cachedAt,
    });
    return cached;
  }
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      // One missing optional shell file must not fail the whole install.
      await Promise.allSettled(
        SHELL_URLS.map((url) =>
          // Absolute URL: Request refuses relative URLs outside a document.
          cache.add(new Request(new URL(url, self.location.origin).href, { cache: 'reload' })),
        ),
      );
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(
        names
          .filter((name) => name.startsWith(CACHE_PREFIX) && !CURRENT_CACHES.has(name))
          .map((name) => caches.delete(name)),
      );
      await self.clients.claim();
    })(),
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return; // Mutations are never intercepted.
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.mode === 'navigate') {
    event.respondWith(handleNavigation(request));
    return;
  }
  if (isApiRequest(url)) {
    if (isCacheableApiGet(request)) event.respondWith(handleApiGet(request));
    return;
  }
  if (isStaticAsset(url, request)) {
    event.respondWith(handleStaticAsset(request));
  }
});

self.addEventListener('message', (event) => {
  const data = event.data;
  if (data && data.type === 'SKIP_WAITING') {
    void self.skipWaiting();
  }
});

self.addEventListener('sync', (event) => {
  if (event.tag === 'dispatch-offline-queue') {
    event.waitUntil(notifyClients({ type: 'dispatch:replay-queue' }));
  }
});