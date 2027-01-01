# Deployment and quickstart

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
`attachments` volume. The volume is mounted at `/var/lib/postgresql` so
Postgres 19 keeps its data under `19/docker`. An existing Postgres 18 `pgdata`
volume (data under `18/docker`) is refused by the Postgres 19 entrypoint and
is never upgraded in place: back it up and migrate before starting Postgres
19 (see [Major-version upgrades](backup-restore.md#major-version-upgrades)). Use a URL-safe
`DATABASE_PASSWORD` — Compose assembles `DATABASE_URL` by interpolation and
cannot percent-encode special characters.

Runtime settings are edited after setup in the instance-admin Settings UI.
To save write-only secrets there (such as an OIDC client secret), also add a
bootstrap encryption key to `.env` (at least 32 characters; keep a separate
backup copy) — see `.env.example`:

```sh
python -c "import secrets; print('DISPATCH_SETTINGS_KEY=' + secrets.token_urlsafe(32))" >> .env
```

## First run: the setup token

There is deliberately **no environment-supplied setup token, anywhere**: the
per-boot token below is the only first-access path, and recovery is the
CLI-only route below. On first boot Dispatch has no admin account. The app
mints a fresh setup token on **every boot while setup is incomplete**, stores
only its hash, and prints exactly one line per boot containing it:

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


## Production deployment and compose overlays

The canonical deployment entrypoint is the repo-root `compose.yaml` (`app` +
Postgres 19 `db`, named volumes `pgdata` and `attachments`, loopback-only
published port by default, one app replica, healthchecks). `.env.example` sits
beside it; `.env` is gitignored and is only local Compose interpolation, never
a production secret store. Compose fails fast when `DATABASE_PASSWORD` is unset;
keep secrets in the deployment environment/secret store, never in tracked files.

**No production/test/local overlay files exist in this repository today.**
Only `compose.yaml` is committed: there is no `compose.override.yaml`,
`compose.prod.yaml` or `compose.test.yaml`. The honest current production
invocation is therefore the base entrypoint on a host with a valid `.env` or
environment:

```sh
docker compose up -d --build
# validate the resolved configuration first (set DATABASE_PASSWORD):
docker compose config
```

If an explicit production overlay such as `compose.prod.yaml` is added later,
production must invoke base + overlay explicitly so an auto-loaded
`compose.override.yaml` can never participate:

```sh
docker compose -f compose.yaml -f compose.prod.yaml config
docker compose -f compose.yaml -f compose.prod.yaml up -d --build
```

A local-development override, if added, is named `compose.override.yaml`
(auto-loaded for plain `docker compose` commands only). Purpose-specific
overlays use `compose.<purpose>.yaml` beside the base file. Keep admin tasks
and migrations in the application image (they run against the same release and
configuration); never bind-mount application code in production.

## Build contexts, Dockerfiles and ignore files

- **Root app image:** `compose.yaml` `build: .` uses the root `Dockerfile` and
  root `.dockerignore` (the single root-context image). The image builds the
  web bundle with the populated `web/icons` submodule, installs the locked
  Python environment, and ships Alembic config/revisions plus `web/dist`.
  Every push to `main` (gated on the reusable `ci.yml`) publishes
  `ghcr.io/jakeperalta7/dispatch:latest` and `:sha-<commit>` via
  `.github/workflows/publish-dispatch-image.yml`, so pull-based/IaC deploys
  can pin any main commit by SHA. Manual `workflow_dispatch` runs are
  main-only: the publishing job is guarded to `refs/heads/main`, so a
  dispatch on another ref never moves `:latest`.
- **MCP image:** `mcp/dispatch-mcp/Dockerfile` is a non-default Dockerfile but
  is also built with the Dispatch repo root as build context, because its
  `dispatch-client` path dependency (`../../clients/python`) must be in scope:
  `docker build -f mcp/dispatch-mcp/Dockerfile -t dispatch-mcp:dev .` (the
  release workflow uses `context: .`). Root `.dockerignore` is therefore the
  active ignore file for that root-context build; the subproject-local
  `mcp/dispatch-mcp/.dockerignore` only applies to a standalone subproject
  context, which this path-dependency build does not support. Until the
  transitional path source is removed (see [`mcp.md`](mcp.md)), keep
  `clients/python/**` in the root build context.
- **No `deploy/` directory:** the repository has no deployment-only assets
  (no reverse-proxy config, Kubernetes manifests, Helm charts or operator
  scripts), so no `deploy/README.md` is created. Canonical Compose and
  Dockerfiles stay at the repo root/service location.
- **Ignore hygiene:** root `.dockerignore` excludes VCS/editor metadata,
  `.env*` secrets, virtualenvs/caches, tests/tools, runtime `data/`, build
  outputs (`web/dist`, `dist`, `build`, coverage/test results) and
  in-progress artifacts; root `.gitignore` covers `.env`, `.venv`,
  `.superpowers/`, `data/`, `clients/python/dist` (via `dist/`),
  `requirements.lock` and web caches/test outputs. Never commit generated
  build output or secrets. Generated `requirements.lock` from the CI
  dependency-audit export is intentionally untracked today; ADR 0029 leaves
  the fleet-wide keep-ignored-vs-commit policy as an open follow-up.

See [`backup-restore.md`](backup-restore.md) for backup, restore and
major-version upgrade procedures, and [`configuration.md`](configuration.md)
for bootstrap environment variables vs UI-owned runtime settings.
