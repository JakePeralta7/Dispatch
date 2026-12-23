# Installable app and offline use (PWA)

Dispatch ships as an installable Progressive Web App and keeps working
through short network drops: recently viewed data stays readable, the app
reopens offline for read-only use, and writes made offline are queued and
replayed. The mobile target is Android (Chrome, or the installed PWA); iOS is
not a current target and no iOS-specific behavior is implemented. Background
notifications use standard Web Push (VAPID) with no app store, APNs or FCM
account.

## What ships

| Piece | Location | Notes |
| --- | --- | --- |
| Web app manifest | `web/public/manifest.json` | `start_url`/`scope` `/`, `display: standalone`, theme/background colours, 192/512 any-purpose icons, a 512 maskable icon, My Tasks / Inbox / Approvals shortcuts, and `launch_handler: focus-existing`. |
| Icons | `web/public/icons/*.png` | Generated from the shared `logo-mark.svg` by `node scripts/generate-pwa-icons.mjs` (Playwright Chromium). `public/` must stay SVG-free (`check:icons` enforces it); `.gitattributes` marks `*.png` binary so the `web/** text eol=lf` rule cannot corrupt them. |
| iOS / theme metadata | `web/index.html` | Manifest link, `apple-touch-icon`, two `theme-color` metas (light/dark), `apple-mobile-web-app-*`. |
| Service worker | `web/public/sw.js` | Served verbatim at `/sw.js` (no bundler step), registered by `web/src/lib/pwa/register.ts` in production builds only. Handles `push` and `notificationclick` besides caching/offline. |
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

## Push notifications (Web Push + VAPID)

Background notifications are ordinary Web Push: the browser's push service
delivers an encrypted message to `sw.js`, which shows it and deep-links into
the task on click. No third-party account or native shell is involved, and
Dispatch stays the only server that knows what the message means.

### Enabling

1. Generate a VAPID key pair once: `python -m app.cli generate-vapid-keys`.
   It prints the base64url public key and the 32-byte private key.
2. In **Settings -> Web push**, enable web push and paste both keys (plus the
   contact `mailto:`/https subject the push service may use). The private key
   is a write-only secret: encrypted with `DISPATCH_SETTINGS_KEY`, never
   returned by the API and never logged. `GET /api/v1/settings` reports only
   `web_push_vapid_private_key_configured`.
3. Serve Dispatch over HTTPS. Push is unavailable on plain HTTP outside
   localhost. Android Chrome (and the installed PWA) is the supported mobile
   client; iOS/Safari web push is out of scope.

`GET /api/v1/push/config` returns `{enabled, public_key}` for the page; the
private key is never part of any response. Rotating the pair invalidates every
existing subscription (they are bound to the old key); enabling push again on a
device detects the key mismatch, drops the stale browser subscription and
subscribes with the new key. Devices stay silent until someone re-enables them
there.

### Devices and preferences

- `GET/POST /api/v1/push/subscriptions` list and register devices;
  `DELETE /api/v1/push/subscriptions` with the `X-Push-Endpoint` header removes
  this browser (the endpoint is a capability, so it never rides in a query
  string) and `DELETE /api/v1/push/subscriptions/{id}` removes a listed device.
- A subscription is one browser endpoint with the client's `p256dh`/`auth`
  encryption keys, owned by the signed-in user. The endpoint is unique: a
  second user on the same browser profile may take it over only by presenting
  the same client keys the browser stored (knowing the URL alone is not
  enough), and the per-user cap applies to takeovers too. A takeover resets the
  subscription's age, so the new owner never receives the previous owner's
  queued events. Each user may hold at most 20 endpoints. The API returns only
  the push service origin, labels and timestamps -- never endpoints or keys.
- The per-user `push_enabled` switch lives with the other routing settings
  (`/settings/notifications`, `PUT /api/v1/notification-preferences`). A
  device still has to subscribe explicitly; the switch only gates delivery.
- `/settings/notifications` shows this browser's state (supported, permission,
  enabled) and the account's registered devices, with clear fallbacks when
  push is unsupported, blocked or disabled by the administrator.

### Payload privacy

Messages are encrypted for the subscription (RFC 8291, `aes128gcm`) and signed
with VAPID (RFC 8292). The push service sees ciphertext and metadata only. The
plaintext is deliberately opaque:

- a fixed title (`Dispatch`) and a generic body chosen by notification type
  ("You have a new task assignment."), never task titles, actor names,
  comment excerpts or task keys;
- opaque ids (`notification_id`, `type`, `project_id`, `task_id`) and the
  in-app deep link (the existing `/projects/{id}?task={id}` route).

The worker coerces the payload defensively and, after URL normalization,
opens only same-origin absolute paths (a dot-segment path that normalizes to
`//host` is rejected); anything else falls back to `/inbox`. Clicking a
notification focuses an open window (posting `dispatch:notification-navigate`
to the SPA) or opens the URL.

### Delivery

A scheduler scan turns fresh (`<= 7 days`), unpushed notification rows into
idempotent `push.send` jobs; only events newer than the subscription are
eligible, and turning the push switch off stamps the backlog as handled, so
enabling push never replays history. The job re-validates the target against
the SSRF policy and re-checks the preference, account state, project
visibility and mutes at delivery time (a DNS change after registration is
re-checked; the residual rebinding window matches webhooks). Each device is
isolated: a 404/410 deletes it, a 2xx stamps it used, and repeated failures
eventually prune it. Delivery is best effort; a job retries only when no
device succeeded and a failure was retryable (connect-level failures; an
ambiguous read timeout stays at-most-once). Push never queues offline -- a
subscription is a server-side capability -- and approval decisions are never
taken from a notification.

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
- Unit tests: `web/src/lib/pwa/*` (manifest, worker behaviour -- including
  push/notification click -- in a VM with fake caches, registration, push
  helpers) and `web/src/lib/offline/*` (queue replay,
  conflict classification and backoff, cancel, coalescing, storage,
  per-user isolation, cache freshness, offline profile, auth purge).
- End-to-end: `web/e2e/offline.spec.ts` covers the manifest link, offline
  task creation replaying on reconnect, and a queued update surfacing a
  version conflict.