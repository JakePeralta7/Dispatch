# Installable app and offline use (PWA)

Dispatch ships as an installable Progressive Web App and keeps working
through short network drops: recently viewed data stays readable, the app
reopens offline for read-only use, and writes made offline are queued and
replayed. There is no native app and no web push yet (push waits for the
email/notification foundation, E06).

## What ships

| Piece | Location | Notes |
| --- | --- | --- |
| Web app manifest | `web/public/manifest.json` | `start_url`/`scope` `/`, `display: standalone`, theme/background colours, 192/512 any-purpose icons, a 512 maskable icon, and My Tasks / Inbox shortcuts. |
| Icons | `web/public/icons/*.png` | Generated from the shared `logo-mark.svg` by `node scripts/generate-pwa-icons.mjs` (Playwright Chromium). `public/` must stay SVG-free (`check:icons` enforces it); `.gitattributes` marks `*.png` binary so the `web/** text eol=lf` rule cannot corrupt them. |
| iOS / theme metadata | `web/index.html` | Manifest link, `apple-touch-icon`, two `theme-color` metas (light/dark), `apple-mobile-web-app-*`. |
| Service worker | `web/public/sw.js` | Served verbatim at `/sw.js` (no bundler step), registered by `web/src/lib/pwa/register.ts` in production builds only. |
| Offline fallback page | `web/public/offline.html` | Standalone page shown when neither the network nor a cached shell is available. |

The app is served at the origin root (Vite base `/`): the manifest, worker
scope and icon URLs are root-absolute. Registration accepts a base path, but
a sub-path deployment would also need the manifest URLs rebased.

## Read caching (service worker)

`sw.js` keeps three versioned caches: `dispatch-shell-vN`,
`dispatch-static-vN` and `dispatch-api-vN`. Bumping `CACHE_VERSION` in the
worker invalidates all of them; `activate` deletes every old `dispatch-*`
cache.

- **Navigations** are network-first with the cached shell as fallback, then
  `offline.html`. Only real SPA documents (same-origin, extensionless,
  non-API, `text/html`) may refresh the shell - a navigation to `/api/...`,
  `/docs`, `/metrics` or a file is never stored as the app.
- **Hashed static assets** (`/assets/*`, scripts, styles, fonts, images) are
  cache-first (immutable filenames), stored on first use and bounded to 200
  entries.
- **API GETs** are network-first and cached only when they match an allowlist
  of read-only resources: `/api/v1/projects`, `/api/v1/tasks`,
  `/api/v1/inbox`, `/api/v1/saved-filters`, `/api/v1/workspaces`.
  `/export`, `/attachments` and `/activity` are excluded even under those
  prefixes, and so are `auth`, `ws`, `settings`, `admin` and `setup`.
- **Everything else is never cached**: all non-GET requests (mutations) pass
  through untouched, and non-allowlisted GETs are network-only.

The worker activates immediately (`skipWaiting` + `clients.claim`); stale
lazy chunks after an update are handled by the existing Vite preload-error
reload handler, and a `CACHE_VERSION` bump is the deliberate invalidation.

Cached API responses carry `X-Dispatch-Cached-At` and expire after 7 days.
When the worker serves one because the network failed it posts
`dispatch:api-cache-served` to the page, and the offline banner reports the
age of the oldest data on screen. The API cache is bounded to 100 entries
(oldest evicted) and responses marked `no-store` are not cached.

### Account isolation

API responses are private. On logout, login and any user switch the web app
deletes every `dispatch-api-*` cache (page-side and, as a fallback, via the
worker's `dispatch:clear-api-cache` message), clears the in-memory TanStack
cache and drops the offline identity. The shell/static caches contain no user
data and are kept so the app still boots offline. Auth responses themselves
are never cached.

### Offline reopen

The last verified `/auth/me` identity (id, username, display name, admin
flag, timestamp - no token or session material) is stored locally for at most
7 days. When the app is reopened offline and the session check cannot reach
the server, the guards render the shell read-only from that identity; the
offline banner is shown and nothing is trusted online - reconnecting
refetches `/auth/me` immediately and a 401 redirects to `/login`. A 401 is
never bypassed, and no mutation can reach the server while offline.

## Offline write queue

Queueable writes are **task creation, comments/replies and task field
updates** (including status changes from the task detail). Destructive
actions (delete, bulk operations) never queue. The queue is stored per user
in IndexedDB (`dispatch-offline`), falling back to `localStorage` and then
memory, and stores only API paths, JSON bodies, non-secret ids, an
idempotency key and the expected task version - never session cookies, CSRF
tokens or API tokens (the CSRF cookie is re-read at send time).

Each account has its own queue namespace: a second user on the same browser
cannot see or replay the first user's operations, and after logout the
queue waits (untouched) for its owner to sign back in. Storage read failures
are surfaced in the banner and never treated as an empty queue, so a later
write cannot wipe the stored operations; a corrupt localStorage payload is
quarantined before being cleared.

States are `pending`, `syncing`, `synced` (kept a day for feedback),
`failed` (a 4xx that will not fix itself) and `conflict` (HTTP 409
`version_conflict`). Retryable failures (429, 5xx and non-version 409s such
as `idempotency_in_progress`) stay pending with exponential backoff instead
of being mislabelled conflicts. The banner in the app shell shows the state,
and its panel lists every operation with retry, cancel, "open task" and - for
conflicts - "use latest version", which refetches the task and rebases the
stored patch on the current version. That resolution is explicit: conflicts
are never overwritten silently.

Semantics worth knowing:

- Replay is sequential FIFO and single-flight. A network failure stops the
  run and leaves the rest pending; a `failed` operation is retried only by
  hand.
- Replay and every queue mutation (enqueue, cancel, retry, resolve) run under
  one Web Lock, so two tabs cannot read-modify-write the stored queue into a
  duplicate or lost operation.
- Consecutive updates to one task coalesce into one PATCH that keeps the
  first operation's base version.
- Task creation sends the `Idempotency-Key` the API supports, so a retry
  after an ambiguous failure cannot create a duplicate. Comments and updates
  have no idempotency key: a retry after a lost response could duplicate a
  comment or reapply an update, which the panel shows before it syncs.
- A 30-second retry tick runs while the shell is mounted (it no-ops when
  nothing is due), replay also runs on mount, on `online`, and when the
  service worker asks (Background Sync where the browser supports it - the
  worker only wakes open clients, the queue replays in the page).

## Checking and testing

- `pnpm check:pwa` (after `pnpm build`) verifies the manifest fields, icon
  files and PNG dimensions, the shell links, `sw.js` and `offline.html` in
  `dist/`. It runs in CI after the web build.
- Unit tests: `web/src/lib/pwa/*` (manifest, worker behaviour in a VM with
  fake caches, registration) and `web/src/lib/offline/*` (queue replay,
  conflict classification and backoff, cancel, coalescing, storage,
  per-user isolation, cache freshness, offline profile, auth purge).
- End-to-end: `web/e2e/offline.spec.ts` covers the manifest link, offline
  task creation replaying on reconnect, and a queued update surfacing a
  version conflict.