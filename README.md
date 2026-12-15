# Dispatch

Dispatch is a self-hosted task board / project-management app: workspaces,
projects with board columns, tasks with human keys (e.g. `DSP-123`), comments,
attachments, per-project activity, and realtime change events — run from one
Compose file on your own machine.

## Features

- **Workspaces and projects** — projects live in workspaces and carry a short
  key prefix (2–5 uppercase alphanumerics), so tasks get stable human keys
  like `DSP-123` that work in search and URLs.
- **Boards, list and My Tasks** — each project has configurable board columns
  (statuses with todo / in-progress / done categories and optional WIP
  limits); drag and drop tasks on the kanban board, or use list and
  assigned-to-me views. Task, comment, and attachment activity is broadcast
  live to other open clients; structural changes (statuses, boards, members,
  projects) appear on reload or the next refetch.
- **Tasks** — rich-text (Lexical) descriptions, subtasks (one level deep),
  priorities, assignees, start/due dates, estimates, tags, watchers, and
  relations (blocks / related). Soft-deleted tasks can be restored.
- **Comments and activity** — comment threads with author-only edits, plus an
  append-only activity log per project and task.
- **File attachments** — streaming uploads (25 MiB default cap) stored on
  local disk with content-type sniffing, scoped downloads, and soft delete.
- **Search, inbox, saved filters** — full-text search across tasks and
  comments, a personal inbox, and reusable saved filters.
- **Project export** — CSV export of a project's tasks.
- **API tokens** — personal `dsp_...` tokens with read or write scope for
  scripts and integrations (the plaintext secret is shown once, at creation).
- **Instance administration** — instance admins manage user accounts
  (create, disable, reset passwords) from the admin UI. There is no public
  sign-up.

## Quickstart (Compose)

You need Docker. Generate a database password and keep it in a gitignored
`.env` next to `compose.yaml` (Compose fails fast if it is unset):

```sh
python -c "import secrets; print('DATABASE_PASSWORD=' + secrets.token_urlsafe(24))" > .env
docker compose up --build
```

The app is published on loopback only by default:
`http://127.0.0.1:8080/`. Override the host bind/port with
`DISPATCH_BIND_HOST` / `DISPATCH_PORT` in `.env` (e.g. `DISPATCH_PORT=9090`).
Postgres state lives in the `pgdata` volume; uploaded files live in the
`attachments` volume. Use a URL-safe `DATABASE_PASSWORD` — Compose assembles
`DATABASE_URL` by interpolation and cannot percent-encode special characters.

## First run: the setup token

On first boot Dispatch has no admin account. The app mints a fresh setup
token on **every boot while setup is incomplete**, stores only its hash, and
prints exactly one line per boot containing it:

```sh
docker compose logs app | grep setup_token
```

Open `http://127.0.0.1:8080/` and paste that token into the setup page
together with the first admin's username, display name, and password. The
latest boot's token is the only valid one — if you restart the app before
finishing setup, read the new line from the logs again. Once setup completes
the token is destroyed and no further token lines are logged.

Recovery path (never involves the setup token): an operator with shell
access can create the first admin directly. It refuses to run when an
instance admin already exists:

```sh
docker compose exec app python -m app.cli create-admin --username admin --display-name "Instance Admin"
```

Set `DISPATCH_CLI_PASSWORD` in the environment or run interactively so the
command can prompt for the password; it is never printed.

## Users and permissions

Dispatch is **project-private**: a project — and everything in it (tasks,
comments, attachments, activity) — is visible only to an instance admin, a
workspace owner/admin, or a project member. Anything you cannot see is
indistinguishable from something that does not exist (404); a visible project
you lack the role for returns 403 instead. Viewers are read-only.

- **Instance admins** (created at setup, via the CLI above, or by another
  instance admin) can do everything and manage user accounts.
- **Workspace roles**, ranked: owner > admin > member > viewer.
- **Project members** carry the same role scale inside their project.
- Mutations generally require member or above; viewers can read but not
  change anything.

Sessions use an HttpOnly cookie plus a CSRF token (fetch
`GET /api/v1/auth/csrf` before mutating calls). API tokens authenticate as
their owner (`Authorization: Bearer dsp_...`), are limited to read- or
write-scoped calls, and can never call instance-admin, setup, or
token-management endpoints.

### API token rotation reminders (D9)

API tokens carry rotation reminders (reminder-only: a flagged token still
authenticates exactly as before; nothing is force-expired).
`GET /api/v1/auth/tokens` adds `age_days`, `days_until_expiry` (null when
the token never expires), `rotation_due`, and `rotation_reasons` to each
token: `age_exceeded` at 90+ days old, `expiring_soon` when a token
expires within 30 days, and `expired` when its expiry has passed
(informational — expired tokens were already rejected by validity and
still are). Expiry is optional: creation accepts an `expires_at`
(optional, default never-expires) alongside name and scopes. The age
basis is the token row's `created_at`; Dispatch has no in-place rotation,
so rotating means creating a new token and revoking the old one — the new
token's clock starts at zero and its badge clears. The API tokens
settings page shows a warning "Rotation due" badge naming the reason(s)
for live tokens flagged due.

### Task updates require the current version

`PATCH /api/v1/tasks/{id}` and `POST /api/v1/tasks/{id}/move` require the
task's current `version` (optimistic concurrency): read it from a task
payload (`GET /api/v1/tasks/{id}` or a list/board response) and send it
back unchanged. Omitting `version`, sending it as null, or sending a stale
value fails with `409` (`version_conflict`, with the current version in
`fields.version`) and changes nothing. Direct API clients that previously
omitted `version` must now fetch the task first and send its current
version with each patch/move.

## Configuration

Environment variables are deployment plumbing only (`app/config.py`); all
application data lives in the database. Workspaces and projects are created
in the UI, while status and membership editing is currently API-only.

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_PASSWORD` | yes | Postgres password (URL-safe; see Quickstart). Compose fails fast without it. |
| `DISPATCH_PORT` | no | Host port for the app (default `8080`, loopback only). |
| `DISPATCH_BIND_HOST` | no | Host bind address (default `127.0.0.1`). |
| `DISPATCH_ATTACHMENT_DIR` | no | Where attachment bytes live (default `data/attachments` locally; `/data/attachments` in Compose). |
| `DATABASE_URL` | no | Full DSN for local (non-Compose) runs; Compose assembles it from the discrete `DATABASE_*` variables. |
| `DISPATCH_COOKIE_SECURE` | no | Mark session/CSRF cookies `Secure` (set behind HTTPS). |
| `DISPATCH_TRUSTED_PROXIES` | no | Comma-separated proxy addresses/CIDRs whose `X-Forwarded-*` headers are believed. Empty trusts nobody. |
| `DISPATCH_LOG_LEVEL` | no | `debug` / `info` / `warning` / `error` / `critical`. |
| `DISPATCH_ENABLE_DOCS` | no | Serve runtime OpenAPI docs (`/docs`, `/redoc`, `/openapi.json`). Default `false`; the spec is exported at build time to `web/openapi.json`. Set `true` only for local/trusted debugging. |
| `DISPATCH_DB_POOL_SIZE` / `DISPATCH_DB_MAX_OVERFLOW` | no | App connection pool: steady size / overflow burst (defaults `10` / `5`, so at most 15 connections per app process). See the connection budget below. |
| `DISPATCH_DB_POOL_TIMEOUT_SECONDS` | no | Seconds a borrower waits for a free pooled connection before failing (default `30`). |
| `DISPATCH_DB_POOL_RECYCLE_SECONDS` | no | Seconds a pooled connection may live before it is recycled (default `3600`). |
| `DISPATCH_DB_STATEMENT_TIMEOUT_MS` | no | Per-connection server-side statement timeout in milliseconds for web/CLI queries (default `60000`; `0` disables). Migrations always run without one. |
| `DISPATCH_RETENTION_ENABLED` | no | Finite-retention sweeps (see "Retention sweeps" below). Default `true`; `false` disables every sweep. |
| `DISPATCH_RETENTION_ACTIVITY_DAYS` | no | Age in days after which activity/inbox rows are swept (default `90`; `0` retains activity forever). |
| `DISPATCH_RETENTION_INTERVAL_SECONDS` | no | Seconds between retention ticks (default `900`). |
| `DISPATCH_RETENTION_BATCH_SIZE` / `DISPATCH_RETENTION_MAX_PER_RUN` | no | Rows per delete transaction / primary rows per table per tick (defaults `500` / `5000`). |

## MCP server

`mcp/dispatch-mcp/` is a standalone stdio MCP server that wraps this REST
API (workspaces, projects, boards, statuses, tasks, comments, search,
inbox, saved filters) for MCP clients such as coding assistants. It is a
separate subproject with its own packaging and verification tiers; see
[`mcp/dispatch-mcp/README.md`](mcp/dispatch-mcp/README.md). Read tools are
always available, write tools register only with `DISPATCH_READ_ONLY=false`,
and destructive tools additionally require `confirm=true`.

## Backup and restore

Dispatch state is two things that must stay consistent with each other:

1. the **Postgres database** in the `pgdata` volume, and
2. the **attachment files** in the `attachments` volume.

Backing up only one of them loses data (rows pointing at missing files, or
files no row references). Take both from the same quiet moment: stop the app
first, then dump the database and archive the attachments volume:

```sh
mkdir -p backups
docker compose stop app
docker compose exec -T db pg_dump -U dispatch -d dispatch > backups/dispatch.sql
docker run --rm -v dispatch_attachments:/src:ro -v "$PWD/backups:/dst" postgres:18-alpine tar czf /dst/attachments.tar.gz -C /src .
docker compose start app
```

(If your `.env` sets a non-default `DATABASE_NAME`/`DATABASE_USERNAME`, use
those values with `pg_dump`/`psql` instead of `dispatch`.)

Restore onto a fresh deployment. The restore target volumes must be absent
or emptied first: the dump is plain SQL that creates the schema, so loading
it into a database that already has data fails with already-exists errors.
The block below therefore removes the deployment's volumes with
`docker compose down -v`.

> **Warning:** `docker compose down -v` destroys the target deployment's
> Postgres data and attachment files. That is the point — the backup dump
> and tarball are the source of truth for the restored instance. Do not run
> this against a deployment whose current data you still need.

```sh
docker compose down -v
docker compose up -d db
docker compose exec -T db psql -U dispatch -d dispatch < backups/dispatch.sql
docker run --rm -v dispatch_attachments:/dst -v "$PWD/backups:/src" postgres:18-alpine tar xzf /src/attachments.tar.gz -C /dst
docker compose up -d
curl http://127.0.0.1:8080/api/v1/healthz
```

The health check answers `{"status": "ok", ...}` without touching the
database. Its readiness counterpart `GET /api/v1/readyz` answers 200
`ready` only when the database is reachable (503 `not_ready` otherwise,
with `checks.database` reporting `ok`/`unavailable`/`not_configured`).
`GET /healthz` and `GET /readyz` at the root serve the same handlers.
Then confirm the restored instance is intact: sign in with a
restored account and check that setup still shows as completed
(`GET /api/v1/setup/status` reports `setup_completed: true` — the setup page
also reflects this). Finally, tidy up any objects a restore may have orphaned (files whose
attachment row was soft-deleted or that predate the dump). Quiesce the app
first, exactly as for the backup above: an upload in flight renames its
temp file into place before its database row commits, and sweeping inside
that gap could strand the committed row without its file. A dry run (list
only, the default) is always safe to run against a live app; stop the app
before `--delete`:

```sh
docker compose stop app
docker compose exec app python -m app.cli storage-sweep --delete
docker compose start app
```

That removes the candidates and prunes directories left empty. Objects
referenced by a non-deleted attachment row are never listed, in-progress
`.part-` upload temps are always excluded, and unreferenced objects
less than the grace period old (1 hour by default; `--grace-hours`
adjusts it, `0` sweeps everything else) are skipped as possibly
in-flight uploads.

## Retention sweeps

Dispatch keeps its otherwise unbounded tables finite by default
(decision DP8). A background loop inside the app process sweeps, on a
bounded and metered basis:

| Table | Horizon | Notes |
| --- | --- | --- |
| `activity_event` (and its `inbox_read` receipts) | 90 days from `created_at` | Receipts are deleted with their activity, in the same batch. The inbox is derived from activity rows, so entries older than the horizon age out of the inbox whether read or unread. |
| `session` | Once `expires_at` has passed | The rows' own expiry (7-day absolute). Live and revoked-but-unexpired sessions stay. |

Each tick deletes in batches of `DISPATCH_RETENTION_BATCH_SIZE` rows
per transaction (default 500), oldest first, up to
`DISPATCH_RETENTION_MAX_PER_RUN` primary rows per table (default
5000), then waits `DISPATCH_RETENTION_INTERVAL_SECONDS` (default
900). Enabling this on a live install with a large backlog therefore
removes old rows gradually over successive ticks; there is no
big-bang delete, and re-runs are harmless once caught up.

The 90-day horizon is far longer than any realtime resync needs:
`activity_event.id` is the monotonic cursor clients replay after a
disconnect (`id > after_id`, oldest first), and deletes only ever
remove a prefix of that order. A client offline longer than the
horizon resumes with the surviving rows after its cursor; the
expired range is simply history that has aged out.

Everything else is kept: tasks, comments, and attachments are
product data (soft-deleted rows stay restorable), and orphaned
attachment files remain the manual stop-the-app `storage-sweep` CLI
described under Backup and restore.

To adjust or disable, set the deployment variables in the
configuration table above: `DISPATCH_RETENTION_ENABLED=false`
stops every sweep, and `DISPATCH_RETENTION_ACTIVITY_DAYS=0` retains
activity forever (sessions still purge while retention is enabled).
Changes take effect on the next app start.

## Database connection budget

Postgres is provisioned with `max_connections=200` (`POSTGRES_INITDB_ARGS`
in `compose.yaml`). Every production engine is built by
`app.db.create_engine` with explicit pool settings (from `Settings`'s
`DISPATCH_DB_*` variables, defaults below) — never SQLAlchemy's implicit
defaults:

| Setting | Default |
|---|---|
| `pool_size` | 10 |
| `max_overflow` | 5 |
| `pool_timeout` | 30s |
| `pool_recycle` | 3600s |
| `pool_pre_ping` | true |
| `statement_timeout` (web/CLI connections) | 60000ms (`0` disables) |

Worst case per app process is `pool_size + max_overflow` = **15**
connections. The startup migration lock's pinned connection is drawn from
the migration engine's pool, so it is inside that 15, not additive; the
table still reserves headroom beyond the raw sum for admin/`psql` sessions
and a concurrently running operator CLI (`create-admin` / `storage-sweep`,
each its own short-lived process with the same pool settings):

| Topology | Worst case | Share of 200 |
|---|---|---|
| Default Compose: 1 app process | 15 | 7.5% |
| + 1 concurrent CLI process | 30 | 15% |
| 2 app processes (not supported today — see below) | 30 | 15% |
| 4 app processes | 60 | 30% |
| 8 app processes | 120 | 60% |

Even 8 processes stay under the ~70% ceiling (140 of 200). Scaling beyond
that, or raising the `DISPATCH_DB_*` pool sizes, requires re-running this
arithmetic and raising `max_connections` to match. Multiple app processes
are not supported today regardless: realtime events travel over an
in-process bus, so Compose pins exactly one app replica (see
`AGENTS.md`); the multi-process rows are budget headroom only.

> **Existing volumes:** `POSTGRES_INITDB_ARGS` is applied only when
> Postgres first initialises an empty data directory. An existing
> `pgdata` volume keeps its current `max_connections` (the image default
> when unset) until an operator runs
> `ALTER SYSTEM SET max_connections = 200;` and restarts the `db`
> service — or recreates the volume from a backup. This change does not
> touch a live database.

Per-role `statement_timeout`: web and CLI engines set it per connection
(asyncpg `server_settings` at connect time, the Ampy3 pattern). Migration
engines — `init_db`'s temporary engine, the lifespan's migration engine,
and the bare `alembic` CLI (`NullPool`, one connection) — run with it
disabled, because DDL and the session advisory-lock wait can legitimately
exceed any query timeout. There is no `LISTEN`/`NOTIFY` connection today
(realtime is an in-process bus, single replica by design); if one is ever
added it must use a dedicated connection with `statement_timeout`
disabled so an idle listener is never cancelled.

## Metrics

`GET /metrics` serves Prometheus text format for scraping:

- `dispatch_http_requests_total{method, route, status}` and
  `dispatch_http_request_duration_seconds{method, route}` (RED). The
  `route` label is always a route **template** (e.g.
  `/api/v1/tasks/{task_id}`) — ids and raw paths never appear in labels;
  requests that match no route (404s, SPA fallback, guard rejections
  before routing) collapse to the single bounded value `unmatched`.
  Latency is measured to response start, scrapes of `/metrics` itself are
  not counted, and WebSocket traffic is represented by the gauge below
  rather than HTTP RED.
- `dispatch_realtime_connections` — live realtime WebSocket connections
  in this process (no labels).
- Process/platform/GC collectors (`process_*`, `python_info`,
  `python_gc_*`) from the serving process itself. Dispatch runs as a
  single app process (compose pins one replica; realtime is in-process),
  so the in-process collectors are used and multiprocess mode is
  deliberately not configured. Note `process_*` series require `/proc`
  and are absent on platforms without it (e.g. Windows dev runs); the
  production Linux containers serve them.

The endpoint is **unauthenticated by design**: Prometheus scrapers do not
carry credentials, so anyone who can reach it can read it. It reveals the
route inventory and process statistics, so restrict it at your reverse
proxy (allowlist the scraper, or block the path) and keep it off any
publicly reachable surface — with the default loopback bind this needs no
extra work, but if you widen `DISPATCH_BIND_HOST`, gate `/metrics` at
the proxy. No Prometheus or Alertmanager is shipped with Dispatch:
`/metrics` is scrape-ready for operator-provided monitoring. Finally,
instrumentation is fail-open (a metrics failure never breaks a request;
only a broken scrape itself may error).

## Development

```sh
uv sync --frozen
uv run pytest
python tools/verify.py   # the full CI gate: lockfile, lint, format, types, tests
python -m app            # run the backend directly (reads .env / environment); mounts web/dist if present
```

Tests run against real PostgreSQL 18 (there is no SQLite path). For the test
step, `tools/verify.py` starts a throwaway `postgres:18-alpine` container on a
free loopback port — the same digest `compose.yaml` deploys — and removes it
afterwards; CI mirrors this with a `services: postgres` container. Both use the
`dispatch_test` database. To use an existing server instead, set
`DISPATCH_TEST_DATABASE_URL` to a PostgreSQL 18 database whose name contains
`_test` (for example `postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch_test`)
before running `uv run pytest`. The fixtures truncate every table and the
migration tests drop the `public` schema, so the suite refuses any database
without that marker unless `DISPATCH_TEST_ALLOW_DESTRUCTIVE=1` is set to
acknowledge the data loss. The role must own the database and be able to
create/drop scratch databases (the guard's own tests do this).

### Schema migrations

Startup runs `alembic upgrade head` with the baseline-stamp recovery in
`app/db.py`. The whole check/restamp/upgrade sequence is serialised by a
PostgreSQL session advisory lock keyed `(0, 0x4D494752)` (`"MIGR"`), released
on both success and failure, so concurrent starters wait instead of racing.
Key 1 `0` is reserved for non-row locks: setup uses `(0, 0)` and task column
moves key on `(project_id, status_id)` with serial project ids >= 1, so the
three lock families cannot collide.

New revisions must also pass the static expand/contract migration lint
(`scripts/migration_lint.py`, exercised service-free by
`tests/test_migration_expand_contract.py` under `pytest` and runnable as
`uv run python scripts/migration_lint.py`). It checks every `upgrade()`
(and helpers it calls; `downgrade()` and raw `op.execute(...)` SQL are not
parsed) for operations that are unsafe while old code is still serving:

- `MIG001`-`MIG003`: `drop_column` / `drop_table` / `drop_constraint` are
  contract-stage only -- remove the code path, ship a release, then drop.
- `MIG004`-`MIG006`: in-place type changes and renames (`alter_column`
  `type_`/`new_column_name`, `rename_table`) are forbidden; rename/retype
  by add + backfill + switch + drop in a later release.
- `MIG007`: tightening a column to NOT NULL is contract-stage only.
- `MIG008`: `add_column` with `nullable=False` needs a `server_default`.
- `MIG009`: `create_index` on a pre-existing table must pass
  `postgresql_concurrently=True` inside
  `with op.get_context().autocommit_block():`, or it blocks writes while
  building. Tables created in the same revision are exempt (this is how the
  whole-schema baseline passes by rule).
- Aliased `op` bindings and `batch_alter_table` receivers are checked
  under the same rules. A `get_columns`-derived existence-guarded
  `drop_column` (MIG001 only) is exempt; guards never exempt MIG009.

A future revision that truly needs a flagged operation carries a
line-scoped waiver directly above or trailing the statement:
`# migration-lint: waive MIG001 -- <specific reason>` (blank, placeholder,
unknown-rule, malformed, and stale waivers all fail). Shipped revisions are
never edited; their accepted hits live in
`alembic/migration_lint_exemptions.toml` instead -- one entry per
`(file, rule)` with a stated technical reason, and stale entries fail the
lint, so an entry must be removed once its revision is superseded.

Ruff (line-length 100, py314), mypy (`check_untyped_defs`), and pytest with
pytest-asyncio in auto mode are configured in `pyproject.toml`. The frontend
lives in `web/` (pnpm; see `web/package.json` for its scripts) and is served
by the backend when built.

## Status and architecture

Local-only: this repository has **no remote**; everything is committed
locally on `main`. `v1.0.0` is tagged at the v1 feature set described above.

- `AGENTS.md` — layout, conventions, configuration rules, and documented
  deviations for contributors (read this before changing code).
- `app/` — the flat Python package (FastAPI backend, auth, realtime,
  storage); `python -m app` is the entrypoint.
- `web/` — the React SPA, served by the backend from `web/dist` when built.
- `alembic/` — schema migrations (run automatically at app startup).
- `compose.yaml` — the deployment entrypoint: `app` + Postgres 18 `db`,
  named volumes `pgdata` and `attachments`, single app replica by design
  (realtime events use an in-process bus).
- `tools/verify.py` and `.github/workflows/ci.yml` mirror each other step for
  step; `tests/test_ci_parity.py` fails when they drift.