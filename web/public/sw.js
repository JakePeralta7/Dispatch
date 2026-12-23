/*
 * Dispatch service worker.
 *
 * Served verbatim from web/public/sw.js (no bundler step), so it stays a
 * classic worker with no imports. Responsibilities:
 * - app-shell precache: index HTML, manifest, theme bootstrap, offline page;
 * - navigation: network-first, falling back to the cached shell (offline
 *   boot) and finally the standalone offline page. Only real SPA documents
 *   (same-origin, extensionless, non-API, HTML) may refresh the shell;
 * - hashed static assets: cache-first (immutable filenames), bounded;
 * - safe API GETs: network-first with a cached fallback, restricted to an
 *   allowlist of read-only resource paths. Auth, CSRF, settings, admin,
 *   search/export/attachment endpoints and every non-GET request are never
 *   cached - mutations pass through untouched. Cached entries expire;
 * - cache versioning: bump CACHE_VERSION to invalidate everything; old
 *   `dispatch-*` caches are deleted on activate;
 * - `dispatch:clear-api-cache` deletes every API cache (sent by the page on
 *   logout/login and user switch, so one account's private JSON can never be
 *   served to the next);
 * - Web Push: `push` shows the (already generic, server-encrypted) payload
 *   and `notificationclick` focuses an open window -- telling the SPA to
 *   navigate to the deep link -- or opens the URL. Only same-origin absolute
 *   paths are ever opened; anything else falls back to the inbox.
 *
 * Cached API responses carry X-Dispatch-Cached-At; when one is served the
 * page hears `dispatch:api-cache-served` so the offline banner can show how
 * old the data may be. Background Sync (`dispatch-offline-queue`) only wakes
 * open clients: the queue lives in page storage and replays there.
 */
'use strict';

const CACHE_VERSION = '3';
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
const API_CACHE_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;
const STATIC_CACHE_MAX_ENTRIES = 200;

const STATIC_DESTINATIONS = ['script', 'style', 'font', 'image'];

// Non-SPA surfaces that must never be stored as the app shell.
const SHELL_EXCLUDED_PREFIXES = [
  '/api',
  '/docs',
  '/redoc',
  '/openapi.json',
  '/metrics',
  '/healthz',
  '/readyz',
];

function matchesPrefix(path, prefix) {
  return path === prefix || path.startsWith(`${prefix}/`);
}

function isApiRequest(url) {
  return url.pathname === '/api/v1' || url.pathname.startsWith('/api/v1/');
}

/**
 * Whether a navigation URL is an app route the SPA shell can answer.
 * Extensionless, same-origin, and not an API/docs/metrics surface.
 */
function isAppNavigationPath(url) {
  if (url.origin !== self.location.origin) return false;
  const path = url.pathname;
  if (SHELL_EXCLUDED_PREFIXES.some((prefix) => matchesPrefix(path, prefix))) return false;
  const finalSegment = path.split('/').pop() || '';
  return !finalSegment.includes('.');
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

async function trimCache(cache, maxEntries) {
  const keys = await cache.keys();
  for (let index = 0; index < keys.length - maxEntries; index += 1) {
    await cache.delete(keys[index]);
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
  const url = new URL(request.url);
  try {
    const response = await fetch(request);
    const contentType = response.headers.get('Content-Type') || '';
    // Only a real SPA document may refresh the shell: a navigation to
    // /api/..., /metrics, /docs or a file would otherwise poison '/' and be
    // served as the app offline.
    if (isAppNavigationPath(url) && response.ok && contentType.includes('text/html')) {
      const cache = await caches.open(SHELL_CACHE);
      await cache.put('/', response.clone());
    }
    return response;
  } catch (error) {
    const cache = await caches.open(SHELL_CACHE);
    if (isAppNavigationPath(url)) {
      const shell = await cache.match('/');
      if (shell) return shell;
    }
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
    await trimCache(cache, STATIC_CACHE_MAX_ENTRIES);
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
    // Unknown or expired age is not safe to present as "recently viewed".
    if (cachedAt === 0 || Date.now() - cachedAt > API_CACHE_MAX_AGE_MS) {
      await cache.delete(request);
      throw error;
    }
    await notifyClients({
      type: 'dispatch:api-cache-served',
      url: request.url,
      cachedAt,
    });
    return cached;
  }
}

async function clearApiCaches() {
  const names = await caches.keys();
  await Promise.all(
    names
      .filter((name) => name.startsWith(`${CACHE_PREFIX}api-`))
      .map((name) => caches.delete(name)),
  );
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
  if (data && data.type === 'dispatch:clear-api-cache') {
    event.waitUntil(clearApiCaches());
  }
});

self.addEventListener('sync', (event) => {
  if (event.tag === 'dispatch-offline-queue') {
    event.waitUntil(notifyClients({ type: 'dispatch:replay-queue' }));
  }
});

// --- Web Push ---------------------------------------------------------------

const DEFAULT_NOTIFICATION_URL = '/inbox';
const DEFAULT_NOTIFICATION_BODY = 'You have new activity in Dispatch.';
const NOTIFICATION_ICON = '/icons/pwa-192.png';

/**
 * Only a same-origin absolute path may be opened from a notification; a
 * forged payload could otherwise send the app to another origin or scheme.
 */
function safeNotificationUrl(raw) {
  if (typeof raw !== 'string' || !raw.startsWith('/') || raw.startsWith('//')) {
    return DEFAULT_NOTIFICATION_URL;
  }
  if (raw.includes('\\')) return DEFAULT_NOTIFICATION_URL;
  for (const char of raw) {
    if (char.charCodeAt(0) < 0x20) return DEFAULT_NOTIFICATION_URL;
  }
  try {
    const url = new URL(raw, self.location.origin);
    if (url.origin !== self.location.origin) return DEFAULT_NOTIFICATION_URL;
    // Dot segments normalize during parsing: `/..//evil.com` yields the
    // pathname `//evil.com`, which a browser treats as another origin.
    if (!url.pathname.startsWith('/') || url.pathname.startsWith('//')) {
      return DEFAULT_NOTIFICATION_URL;
    }
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return DEFAULT_NOTIFICATION_URL;
  }
}

/** Defensive coercion of the push payload into notification options. */
function notificationFromPayload(data) {
  const source = data && typeof data === 'object' ? data : {};
  const extra = source.data && typeof source.data === 'object' ? source.data : {};
  return {
    title: typeof source.title === 'string' && source.title ? source.title : 'Dispatch',
    options: {
      body:
        typeof source.body === 'string' && source.body
          ? source.body
          : DEFAULT_NOTIFICATION_BODY,
      tag: typeof source.tag === 'string' ? source.tag : undefined,
      icon: NOTIFICATION_ICON,
      badge: NOTIFICATION_ICON,
      data: { ...extra, url: safeNotificationUrl(source.url) },
    },
  };
}

self.addEventListener('push', (event) => {
  let data = null;
  try {
    data = event.data ? event.data.json() : null;
  } catch {
    data = null;
  }
  const { title, options } = notificationFromPayload(data);
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = event.notification.data;
  const url = safeNotificationUrl(data && data.url);
  event.waitUntil(
    (async () => {
      const clientList = await self.clients.matchAll({
        type: 'window',
        includeUncontrolled: true,
      });
      for (const client of clientList) {
        if ('focus' in client) {
          await client.focus();
          client.postMessage({ type: 'dispatch:notification-navigate', url });
          return;
        }
      }
      if (self.clients.openWindow) await self.clients.openWindow(url);
    })(),
  );
});