# Dispatch

Dispatch is a self-hosted task board / project-management app: workspaces,
projects with board columns, tasks with human keys (e.g. `DSP-123`), comments,
attachments, per-project activity, and realtime change events — run from one
Compose file on your own machine.

## Status

Local-only, in development. This repository has **no remote** yet; everything
is committed locally on `main` while the app is being built. The backend
skeleton (health endpoint, deployment config) is in place; the UI and domain
APIs follow in subsequent tasks.

## Quickstart (Compose)

You need Docker. Generate a database password and keep it in a gitignored
`.env` next to `compose.yaml` (Compose fails fast if it is unset):

```sh
python -c "import secrets; print('DATABASE_PASSWORD=' + secrets.token_urlsafe(24))" > .env
docker compose up --build
```

The app is published on loopback only by default:
`http://127.0.0.1:8080/api/v1/healthz`. Override the host bind/port with
`DISPATCH_BIND_HOST` / `DISPATCH_PORT` in `.env` (e.g. `DISPATCH_PORT=9090`).
Postgres state lives in the `pgdata` volume; uploaded files will live in the
`attachments` volume. Use a URL-safe `DATABASE_PASSWORD` — Compose assembles
`DATABASE_URL` by interpolation and cannot percent-encode special characters.

Backup/restore: documented in a later task.

## Development

```sh
uv sync --frozen
uv run pytest
python tools/verify.py   # the full CI gate: lockfile, lint, format, types, tests
python -m app            # run the backend directly (reads .env / environment)
```

Ruff (line-length 100, py314), mypy (`check_untyped_defs`), and pytest with
pytest-asyncio in auto mode are configured in `pyproject.toml`; `AGENTS.md`
records the layout, conventions, and documented deviations for contributors.
