# Conventions and documented deviations

## API conventions

See [`api.md`](api.md) for the canonical API conventions (task version
concurrency, task-creation idempotency and multiple assignees). The contract
and generated-surface rules are in the same page.

## Documented deviations (do not "fix" these)
- **TanStack Query** for frontend data fetching (not SWR/trpc etc.), with
  react-router-dom v7 for routing. The fetch client maps the canonical
  problem+json error envelope to a thrown `ApiError` (whose `fields` view is
  derived from the `errors` array) and retries once on `403` + `csrf_invalid`
  after refreshing the CSRF cookie.
- **Single-replica WebSocket.** Realtime runs on an in-process event bus:
  exactly one app process/replica (pinned in `compose.yaml`). Scale-out means
  replacing the bus (e.g. Postgres `LISTEN/NOTIFY`), not adding replicas.
- **WebSocket ticket in the URL (sanctioned exception to tokens-never-in-URL).**
  Browsers cannot set headers on a WebSocket handshake and the session cookie
  is not honoured on the socket, so `POST /api/v1/ws/tickets` (authenticated +
  CSRF-guarded) mints a single-use ticket (60s TTL, sha256 at rest, in memory)
  presented once as `/api/v1/ws?ticket=...`. Origin must match Host (4403),
  bad/spent/expired ticket closes 4401.
- **Offline/PWA.** The service worker is `web/public/sw.js` (classic
  worker, no bundler step): bump its `CACHE_VERSION` when caching rules
  change. The TanStack QueryClient is created with `networkMode: 'always'`
  so the service-worker cache and the offline write queue, not TanStack's
  offline pause, decide what happens without a network. Queueable writes are
  create/comment/update only (never deletes); `pwa.md` is the
  reference.
- **Project-private visibility returns 404.** Every business query is scoped to
  projects the user can see (instance admin, workspace owner/admin, or project
  member). Invisible resources are indistinguishable from missing ones (404);
  visible-but-insufficient-role is 403. Viewers are read-only.
- API errors are the canonical RFC 9457 problem envelope
  (`application/problem+json`): `type`, `title`, `status`, `detail`,
  `instance`, `code`, optional `request_id` and `errors`
  (`[{field, code, detail}]`) (`app/errors.py`); raise
  `AppError(code, message, status)` instead of inventing new shapes.
  Health is `GET /api/v1/healthz` -> `{"status": "ok", "version": ...}` and has
  no database dependency. Readiness is `GET /api/v1/readyz` ->
  `{"status": "ready"|"not_ready", "checks": {"database": "ok"|"unavailable"|"not_configured"},
  "version": ...}` (200/503), probing the database with `SELECT 1` under a 2s
  bound and never raising; both probes carry `Cache-Control: no-store`. Root
  `GET /healthz` and `GET /readyz` are aliases delegating to the same handlers
  (schema-excluded; the `/api/v1` pair is canonical and allowlisted pre-setup
  in `app/auth/middleware.py`, while root paths pass that gate untouched),
  so conventional root probes never receive SPA HTML; unknown `/api` and
  probe-shaped paths are JSON 404s.
