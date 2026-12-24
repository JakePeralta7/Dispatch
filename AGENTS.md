# AGENTS.md

## What this is
Dispatch is a self-hosted task-board / project-management app (projects, boards,
tasks with human keys like `DSP-123`, comments, attachments, realtime change
events). The repo is **local-only with no remote** and is still being built
task by task — check what exists at HEAD before assuming a feature works.

## Repository shape
- `app/` is the flat Python package (no `src/` layer — a single deployable app,
  not a distributable library; Plogger pattern). Entrypoint: `python -m app` ->
  `app/__main__.py` -> `create_app()` under uvicorn. `alembic/` lives at the repo
  root (Task 3). The React SPA lives in `web/` (added in Task 2, served by the
  backend in Task 8).
- `compose.yaml` is the deployment entrypoint: `app` + Postgres 19 `db` only,
  named volumes `pgdata` and `attachments`. `.env` is gitignored and holds
  bootstrap deployment secrets/overrides (`DATABASE_PASSWORD` required,
  optional `DISPATCH_SETTINGS_KEY`; see `.env.example`); runtime settings are
  UI-owned, never commit or print `.env`.
- `mcp/dispatch-mcp/` is a standalone stdio MCP server subproject wrapping
  this REST API (own `pyproject.toml`/`uv.lock`/`Dockerfile`, local-only on
  the `dispatch-mcp` branch). Its own `AGENTS.md`/`README.md` govern it;
  `app/` does not import it and it does not import `app/`.
- `android/` is the native Android client subproject (Kotlin + Jetpack
  Compose, Android-only). Its own `README.md`/`docs/toolchain.md` govern it;
  the module list is fixed in `android/settings.gradle.kts` and
  `android/scripts/check.sh` is the one check. It consumes the same
  `/api/v1` contract as the other clients, so a contract change must update
  its DTOs/fixtures in the same PR (`contracts/openapi-v1.json` is the shared source).
  It contains no server code and never touches the database.
- Keep the flat `app/` layout, one responsibility per module, short lowercase
  `snake_case` module names, `CapWords` classes, `Error`-suffixed exceptions.
  Test files mirror the module under test (`tests/test_config.py` for
  `app/config.py`).

## Configuration rules
- Two configuration classes (README "Configuration"):
  **bootstrap env-only** deployment plumbing in `app/config.py` —
  `DISPATCH_BIND_HOST`/`DISPATCH_BIND_PORT`, `DATABASE_URL`,
  `DISPATCH_DB_POOL_SIZE`/`DISPATCH_DB_MAX_OVERFLOW`/`DISPATCH_DB_POOL_TIMEOUT_SECONDS`/`DISPATCH_DB_POOL_RECYCLE_SECONDS`/`DISPATCH_DB_STATEMENT_TIMEOUT_MS`
  (connection-pool budget; see README "Database connection budget"; the
  spellings without the `DISPATCH_` prefix are also accepted),
  `DISPATCH_ATTACHMENT_DIR`, `DISPATCH_STORAGE_BACKEND`/`DISPATCH_EVENT_BUS`,
  and `DISPATCH_SETTINGS_KEY` (>=32 chars when set; bootstrap-only key
  encrypting UI-owned secrets at rest; never logged/returned) — and
  **runtime UI-owned settings** stored in PostgreSQL (`app_settings` /
  `app_setting_secret`, migration `0005`) and edited only by instance admins
  at `/settings` (`GET/PUT /api/v1/settings`, session-only, CSRF-guarded,
  optimistic revision, write-only secrets with `<key>_configured` booleans,
  `restart_required` metadata): OIDC/SSO, `trusted_proxies`,
  `cookie_secure`, `log_level`, `enable_docs`, `attachment_max_bytes`,
  the MFA policy/security-audit settings, and the retention controls. Runtime env vars are filtered out and never
  live config; startup performs a one-time process-env legacy import into
  absent DB keys (names-only warning, secrets encrypted with the settings
  key), then env is ignored. **Never** add product settings to env or return/
  log secret values. `uv.lock` is the dependency source of truth
  (next-major caps on direct deps); regenerate it when `pyproject.toml`
  changes.
- **No environment setup token, anywhere.** First access uses a per-boot setup
  token minted at startup, hashed into the `setup_state` singleton, rotated on
  each boot while no admin exists, and logged once as `setup_token=`. Recovery
  is CLI-only (`create-admin`, refuses when an admin already exists).
- **Never edit an applied migration.** Schema changes are new Alembic revisions
  (numbered `0001`, `0002`, ...). Downgrades must drop what the revision made.

## API conventions
- Task creation (`POST /api/v1/projects/{project_id}/tasks`) accepts an
  optional `Idempotency-Key` header (1–255 chars). The key is scoped per
  project + caller + endpoint and stored only as SHA-256 for 7 days
  (`task_idempotency`, migration `0006`): a retry with the same key and body
  replays the stored 201 response with `Idempotency-Replayed: true` and no
  second `task.created` activity; a different body is 422
  `idempotency_key_reused`, an in-flight claim is 409 `idempotency_in_progress`,
  and a malformed key is 400 `idempotency_key_invalid`. Without the header
  nothing changes.

- Multiple assignees (E17, migration `0014`): `task_assignee` holds the
  full set with exactly one primary row when non-empty. `Task.assignee_id`
  stays the API-compatible primary and must mirror that row. PATCH
  `assignees[]` replaces the set; `assignee_id` selects the primary, and
  alone keeps the legacy semantics (non-null adds, null clears all).
  Subresource routes `PUT/DELETE /tasks/{id}/assignees/{user_id}` and
  `POST /tasks/{id}/assignees/{user_id}/primary` are idempotent and bump the
  task version, so a stale version-checked PATCH conflicts instead of
  clobbering them.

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
  create/comment/update only (never deletes); `docs/pwa.md` is the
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

## Verification
- `python tools/verify.py` runs the full CI command list (backend, then the
  frontend steps in `web/`, then the dispatch-mcp steps in
  `mcp/dispatch-mcp/`) locally, in order, stopping at the first failure;
  `tests/test_ci_parity.py` fails when `tools/verify.py` and
  `.github/workflows/ci.yml` drift in either direction. It uses stdlib
  `subprocess` argv lists (no shell), so it runs unchanged on Windows and
  Linux. Frontend entries carry a `web` cwd element in the `COMMANDS` table;
  dispatch-mcp entries carry an `mcp/dispatch-mcp` cwd element.
- Tests use real PostgreSQL 19 only -- no SQLite, no `create_all` fallback,
  no skipped database tests. The test step reads
  `DISPATCH_TEST_DATABASE_URL`; `tools/verify.py` provisions a throwaway
  digest-pinned `postgres:19-alpine` container (removed afterwards, including
  on failure) when it is unset, and CI supplies a `services: postgres`
  container; both name the database `dispatch_test`. Destructive fixtures
  (per-test truncation, migration schema resets) refuse a database whose name
  lacks `_test` unless `DISPATCH_TEST_ALLOW_DESTRUCTIVE=1` is set. The session
  fixture runs `alembic upgrade head` once and each test starts from a
  `TRUNCATE ... RESTART IDENTITY CASCADE`.
- `uv sync --frozen`, then `uv run ruff check app tests tools scripts`,
  `uv run ruff format --check app tests tools scripts`, `uv run mypy app tests`,
  `uv run lint-imports` (`.importlinter` ratchet: baselined violations
  only, new ones fail), `uv run pytest -q`. Ruff targets `py314` at
  line-length 100; mypy runs with
  `check_untyped_defs`.
- Frontend (in `web/`, pnpm version pinned by `packageManager`):
  `pnpm install --frozen-lockfile`, `pnpm typecheck`, `pnpm lint` (Biome),
  `pnpm test` (Vitest), `pnpm build`, `pnpm check:icons`,
  `pnpm check:tokens`, `pnpm check:contrast`. The `@ui` alias compiles the
  `@jakeperalta7/ui-components@2.2.0` package source installed from the public
  npm registry (no install auth), and the `sharedIcons` Vite plugin emits only
  `*.svg` files from the `web/icons` submodule into `dist/`. `web/tsconfig.json`
  and `web/biome.json` extend the ui-components `tooling/` bases; deviations are
  explicit in `tsconfig.json` (comments) and, because `biome.json` is strict
  JSON with no comments, recorded here: `noLabelWithoutControl` keeps its
  `Input` component option, `useOptionalChain` stays `error`, and
  `useExhaustiveDependencies` stays `error` (the base sets `warn`).
  `pnpm check:icons` runs the shared ui-components icon check from
  `node_modules` with `--no-favicon`, the stricter public-dir rule.
  Frontend contract tests consume the shared ui-components fixtures and
  suite (`@jakeperalta7/ui-components/test/errorEnvelopes`,
  `@jakeperalta7/ui-components/test/http-conformance`) instead of local
  copies; host-specific policy cases stay in the host tests.
- `docker compose config` validates the deployment (set `DATABASE_PASSWORD`
  first — Compose fails fast without it); `docker compose up --build` boots
  app + Postgres. Digests in `Dockerfile`/`compose.yaml` are pinned on
  purpose: bump them deliberately, never float a tag.
- Android (`android/`): `scripts/check.sh` runs `assembleDebug`,
  `lintDebug` and `testDebugUnitTest` with JDK 17+, `ANDROID_HOME`, and
  `platforms;android-37.1` + `build-tools;37.0.0`. The CI `android` job is
  path-filtered on `android/**` and `contracts/openapi-v1.json`; `tools/verify.py`
  mirrors it and reports an explicit skip with exit code 2 (incomplete,
  never a pass) when no Android SDK is configured. The JVM tests include the
  `contracts/openapi-v1.json` contract guard, so a consumed endpoint or property
  cannot disappear silently.

## Sibling repos worth copying from (read, then write your own code)
- `E:\Git\Plogger` — flat `app/` layout, `AGENTS.md` shape, verify/CI parity,
  logging/request-id middleware, trusted-proxy handling, single-process
  WebSocket rationale.
- `C:\Git\Ampy3` — pydantic-settings shape (trusted-proxies parsing, URL
  construction), Alembic-at-startup approach.
- `C:\Git\mcp-gateway` — Dockerfile `uv sync --frozen` builder pattern,
  per-boot setup-token standard, digest pinning.
- `E:\Git\Dossier` — `compose.yaml` `x-hardening`/`x-logging` anchors.

## Toolchain baseline and exceptions

The ecosystem baseline is recorded in the hub's `docs/toolchain-baseline.md`
(XAPP-09/EAB-8). This repo's pin ledger is `docs/toolchain.md`, enforced by
`tests/test_version_trains.py`. Dependency updates use Dependabot
(`.github/dependabot.yml`): `python` for the three uv lockfiles (`/`,
`/clients/python`, `/mcp/dispatch-mcp`), `dispatch-mcp-python`,
`dispatch-client-python`, `npm` (`/web`), `docker` (`/` and
`/mcp/dispatch-mcp`), `docker-compose`, `github-actions` and `gitsubmodule`.
There is no Renovate config; the canonical Renovate groups in the hub doc
apply only if this repo migrates.

Exceptions from the ecosystem baseline:

- `Python floor`: `requires-python = ">=3.14"` while CI and the image run
  3.15.

The Postgres image tag/digest, Node patch tag and Python patch tag are
per-app pins inside the baseline majors; `docs/toolchain.md` records them.
