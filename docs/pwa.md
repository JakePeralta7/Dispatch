# Installable app and offline use (PWA)

Dispatch ships as an installable Progressive Web App and keeps working
through short network drops: recently viewed data stays readable and writes
made offline are queued and replayed. There is no native app and no web push
yet (push waits for the email/notification foundation, E06).

## What ships

| Piece | Location | Notes |
| --- | --- | --- |
| Web app manifest | `web/public/manifest.json` | `start_url`/`scope` `/`, `display: standalone`, theme/background colours, 192/512 any-purpose icons, a 512 maskable icon, and My Tasks / Inbox shortcuts. |
| Icons | `web/public/icons/*.png` | Generated from the shared `logo-mark.svg` by `node scripts/generate-pwa-icons.mjs` (Playwright Chromium). `public/` must stay SVG-free: `check:icons` enforces it. |
| iOS / theme metadata | `web/index.html` | Manifest link, `apple-touch-icon`, two `theme-color` metas (light/dark), `apple-mobile-web-app-*`. |
| Service worker | `web/public/sw.js` | Served verbatim at `/sw.js` (no bundler step), registered by `web/src/lib/pwa/register.ts` in production builds only. |
| Offline fallback page | `web/public/offline.html` | Standalone page shown when neither the network nor a cached shell is available. |

## Read caching (service worker)

`sw.js` keeps three versioned caches: `dispatch-shell-vN`,
`dispatch-static-vN` and `dispatch-api-vN`. Bumping `CACHE_VERSION` in the
worker invalidates all of them; `activate` deletes every old `dispatch-*`
cache.

- **Navigations** are network-first with the cached shell as fallback, then
  `offline.html`. A successful navigation response refreshes the shell copy.
- **Hashed static assets** (`/assets/*`, scripts, styles, fonts, images) are
  cache-first (immutable filenames) and stored on first use.
- **API GETs** are network-first and cached only when they match an allowlist
  of read-only resources: `/api/v1/projects`, `/api/v1/tasks`,
  `/api/v1/inbox`, `/api/v1/saved-filters`, `/api/v1/workspaces`.
  `/export`, `/attachments` and `/activity` are excluded even under those
  prefixes, and so are `auth`, `ws`, `settings`, `admin` and `setup`.
- **Everything else is never cached**: all non-GET requests (mutations) pass
  through untouched, and non-allowlisted GETs are network-only.

Cached API responses carry `X-Dispatch-Cached-At`. When the worker serves one
because the network failed it posts `dispatch:api-cache-served` to the page,
and the offline banner reports the age of the oldest data on screen. The API
cache is bounded to 100 entries (oldest evicted) and responses marked
`no-store` are not cached.

Auth responses are deliberately not cached: a cold offline reload can show
the shell but the session check needs the network. Pages already open (or
reached in-session) keep reading from the cache.

## Offline write queue

Queueable writes are **task creation, comments/replies and task field
updates** (including status changes from the task detail). Destructive
actions (delete, bulk operations) never queue. The queue lives in
IndexedDB (`dispatch-offline`), falling back to `localStorage` and then
memory, and stores only API paths, JSON bodies, non-secret ids, an
idempotency key and the expected task version - never session cookies,
CSRF tokens or API tokens (the CSRF cookie is re-read at send time).

States are `pending`, `syncing`, `synced` (kept a day for feedback),
`failed` (a 4xx that will not fix itself) and `conflict` (HTTP 409 /
`version_conflict`). The banner in the app shell shows the state, and its
panel lists every operation with retry, cancel, "open task" and - for
conflicts - "use latest version", which refetches the task and rebases the
stored patch on the current version instead of overwriting it.

Semantics worth knowing:

- Replay is sequential FIFO and single-flight. A network failure stops the
  run and leaves the rest pending; a `failed` operation is retried only by
  hand.
- Consecutive updates to one task coalesce into one PATCH that keeps the
  first operation's base version.
- Task creation sends the `Idempotency-Key` the API supports, so a retry
  after an ambiguous failure cannot create a duplicate. Comments and updates
  have no idempotency key: a retry after a lost response could duplicate a
  comment or reapply an update, which the panel shows before it syncs.
- Replay runs on mount, on `online`, every 30 s while something is pending,
  and when the service worker asks (Background Sync where the browser
  supports it - the worker only wakes open clients, the queue replays in the
  page).

## Checking and testing

- `pnpm check:pwa` (after `pnpm build`) verifies the manifest fields, icon
  files and PNG dimensions, the shell links, `sw.js` and `offline.html` in
  `dist/`. It runs in CI after the web build.
- Unit tests: `web/src/lib/pwa/*` (manifest, worker behaviour in a VM with
  fake caches, registration) and `web/src/lib/offline/*` (queue replay,
  conflict, cancel, coalescing, storage, cache freshness).
- End-to-end: `web/e2e/offline.spec.ts` covers the manifest link, offline
  task creation replaying on reconnect, and a queued update surfacing a
  version conflict.