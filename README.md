# Dispatch

Dispatch is a self-hosted task board / project-management app: workspaces,
projects with board columns, tasks with human keys (e.g. `DSP-123`), comments,
attachments, per-project activity, and realtime change events — run from one
Compose file on your own machine.

## Features

- **Workspaces, projects and tasks** — board/list/calendar/timeline views,
  version-checked task updates, multiple assignees, subtasks, dependencies,
  tags, watchers, milestones, custom fields, saved views and bulk actions.
- **Approvals and forms** — task sign-off policies, project intake forms with
  public capability links and atomic submissions.
- **Notifications, email and web push** — derived inbox, durable outbox,
  preferences, digests, mutes, unsubscribe and password-reset/invitation
  primitives.
- **Automations and webhooks** — project/workspace rules with validated
  triggers, conditions and actions, plus signed outbound webhooks with retries.
- **Import/export, templates, goals/portfolios, time tracking, workload and
  dashboards** — project archives, external importers, reusable templates,
  OKRs/portfolios, timers/timesheets, capacity planning and widgets.
- **External sharing** — workspace guests and public read-only share links for
  a project, board or task.
- **Security and administration** — project-private 404 visibility, roles,
  OIDC SSO, TOTP MFA, sessions, security audit log, API tokens and an
  instance-admin Settings UI (bootstrap env vs UI-owned runtime settings).
- **PWA and native Android client** — installable offline-capable SPA with an
  offline write queue, and a Kotlin/Compose Android client in `android/`.

Full feature detail and topic guides: [`docs/features.md`](docs/features.md) and
[`docs/README.md`](docs/README.md).

## Quickstart (Compose)

You need Docker. Create a gitignored `.env` next to `compose.yaml` with a
URL-safe `DATABASE_PASSWORD` (Compose fails fast without it), then start the
stack:

```sh
python -c "import secrets; print('DATABASE_PASSWORD=' + secrets.token_urlsafe(24))" > .env
docker compose up --build
```

The app is published on loopback only by default (`http://127.0.0.1:8080/`);
override with `DISPATCH_BIND_HOST` / `DISPATCH_PORT` in `.env`. Postgres state
is in the `pgdata` named volume and attachments in `attachments`. On first
boot, read the one-time setup token from `docker compose logs app | grep
setup_token` and complete setup in the browser. Runtime secrets (for example
an OIDC client secret) are saved in the admin **Settings** UI; set a
bootstrap `DISPATCH_SETTINGS_KEY` in `.env` first if you will store write-only
secrets.

Production invocation, overlays, build contexts, ignore hygiene and the
recovery CLI are documented in [`docs/deployment.md`](docs/deployment.md).
Backup/restore and major upgrades: [`docs/backup-restore.md`](docs/backup-restore.md).

## Canonical artifact map

| Path | Artifact / owner | Entrypoint or checks |
| --- | --- | --- |
| `app/` | Flat deployable Python server (kept flat; do not rename to `src/`) | `python -m app`; `app/__main__.py` serves or runs `export-openapi` |
| `contracts/openapi-v1.json` | Canonical committed API contract | `python -m app export-openapi` (`--check` in freshness gates) |
| `web/` | React SPA; generated API types in `web/src/api/schema.d.ts` | `pnpm --dir web run check:api`; see [`web/AGENTS.md`](web/AGENTS.md) |
| `clients/python/` | Independently released `dispatch-client` package | `uv run pytest -q`, `scripts/check_openapi_contract.py`; [`clients/python/README.md`](clients/python/README.md) |
| `mcp/dispatch-mcp/` | Standalone stdio MCP server subproject | `python -m dispatch_mcp`; [`docs/mcp.md`](docs/mcp.md), [`mcp/dispatch-mcp/README.md`](mcp/dispatch-mcp/README.md) |
| `android/` | Native Android client (Kotlin + Compose, fixed module graph) | `android/scripts/check.sh`; [`docs/android/README.md`](docs/android/README.md), [`docs/android/toolchain.md`](docs/android/toolchain.md) |
| `alembic/` + `alembic.ini` | Schema migrations (applied revisions are never edited) | run at startup; see [`docs/development.md`](docs/development.md) |
| `compose.yaml`, `Dockerfile`, `.dockerignore`, `.env.example` | Root deployment entrypoint and single root-context image | `docker compose up --build`; [`docs/deployment.md`](docs/deployment.md) |
| `docs/` | All longer product/operations/subproject docs | [`docs/README.md`](docs/README.md) |
| `tests/`, `tools/verify.py`, `scripts/` | Repo-wide gates, canonical local verifier and utilities | `python tools/verify.py`; CI in `.github/workflows/ci.yml` |
| `.github/` | CI, release/publish workflows, CODEOWNERS, Dependabot and PR template | `.github/workflows/ci.yml` is the reusable gate |

## Configuration

Dispatch separates **bootstrap environment only** deployment plumbing
(database URL/password, bind host/port, pool budget, attachment directory,
storage/event-bus selectors and `DISPATCH_SETTINGS_KEY`) from **UI-owned
runtime settings** stored in PostgreSQL and edited by instance admins at
`/settings`. Never add product settings to the environment or return/log
secret values; `.env` is gitignored and must never be committed or printed.
See [`docs/configuration.md`](docs/configuration.md) for the variables and
runtime settings table, and [`docs/access-and-authentication.md`](docs/access-and-authentication.md)
for permissions, OIDC, API tokens, MFA and the audit log.

## Development and verification

```sh
uv sync --frozen
python tools/verify.py   # full CI gate: lockfile, lint, format, types, import layers, tests, frontend, MCP, client, Android
uv run pytest            # tests need real PostgreSQL 19 (set DISPATCH_TEST_DATABASE_URL or let verify.py provision a container)
python -m app            # run backend directly; mounts web/dist if present
```

See [`docs/development.md`](docs/development.md) for test-database and
migration rules, [`web/AGENTS.md`](web/AGENTS.md) and
[`android/AGENTS.md`](android/AGENTS.md) for subproject commands, and
[`AGENTS.md`](AGENTS.md) for agent conventions and documented exceptions.
