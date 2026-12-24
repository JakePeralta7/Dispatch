# AGENTS.md

Guidance for AI agents working on Dispatch. Longer docs live under
[`docs/`](docs/README.md); the nearest `AGENTS.md` governs inside each
subproject.

## Purpose

Dispatch is a local-only, self-hosted task-board / project-management app
(projects, boards, tasks with human keys like `DSP-123`, comments,
attachments, realtime change events). The repository is a federated
multi-artifact product repo: each subproject is independently buildable or
released and communicates only over public contracts (OpenAPI, package API,
MCP schema, DTOs), never by importing another subproject's internals or
sharing a database/table/volume/session cookie.

## Repository layout (canonical artifact map)

| Path | Purpose |
| --- | --- |
| `app/` | Flat deployable Python server (`app/` stays flat — it is a single deployable app, not a distributable library; Plogger pattern). Entrypoint `python -m app` -> `app/__main__.py` -> `create_app()` under uvicorn. |
| `alembic/` + `alembic.ini` | Schema migrations at repo root (one schema owner). |
| `contracts/openapi-v1.json` | Canonical committed API contract. All generated consumers (web types, Python client wire models, Android DTO guard) derive from it and are refreshed in the same change. |
| `web/` | React SPA served by the backend; see [`web/AGENTS.md`](web/AGENTS.md). `web/icons` is a git submodule (documented exception; do not vendor/replace without a separate decision). |
| `clients/python/` | Independently released `dispatch-client` package (own manifest, `uv.lock`, tests, README/AGENTS/CHANGELOG); see [`clients/python/AGENTS.md`](clients/python/AGENTS.md). |
| `mcp/dispatch-mcp/` | Standalone stdio MCP server subproject (own manifest/lockfile/Dockerfile/README/AGENTS/CHANGELOG); see [`mcp/dispatch-mcp/AGENTS.md`](mcp/dispatch-mcp/AGENTS.md). |
| `android/` | Native Android client subproject (Kotlin + Compose, fixed module graph, own Gradle catalog/wrapper); see [`android/AGENTS.md`](android/AGENTS.md). |
| `compose.yaml`, `Dockerfile`, `.dockerignore`, `.env.example` | Deployment entrypoint and root-context image; see [`docs/deployment.md`](docs/deployment.md). |
| `docs/` | All longer product/operations/subproject docs; index [`docs/README.md`](docs/README.md). |
| `tests/`, `tools/`, `scripts/` | Repo-wide gates/contract/version checks, canonical verifier (`tools/verify.py`) and developer/operator utilities. Subproject tests live in each subproject. |
| `.github/` | Reusable CI workflow, release/publish workflows, CODEOWNERS, Dependabot and PR template. |

## Commands

Run `uv sync --frozen` first. The canonical local verifier mirrors CI in
order (frontend entries run in `web/`, MCP entries in `mcp/dispatch-mcp/`,
client entries in `clients/python/`) and stops at the first failure:

```sh
uv sync --frozen
python tools/verify.py
uv run ruff check app tests tools scripts
uv run ruff format --check app tests tools scripts
uv run mypy app tests
uv run lint-imports
uv run pytest -q
```

- Tests use real PostgreSQL 19 only (no SQLite, no `create_all` fallback, no
  skipped DB tests). `tools/verify.py` provisions a throwaway digest-pinned
  Postgres container unless `DISPATCH_TEST_DATABASE_URL` is set; destructive
  fixtures refuse databases without `_test` unless
  `DISPATCH_TEST_ALLOW_DESTRUCTIVE=1` is set. `tests/test_ci_parity.py` fails
  if `tools/verify.py` and `.github/workflows/ci.yml` drift.
- Frontend: `pnpm install --frozen-lockfile` then `pnpm run check:api`,
  `pnpm typecheck`, `pnpm lint`, `pnpm test`, `pnpm build`, `pnpm check:pwa`,
  `pnpm check:bundle`, `pnpm check:icons`, `pnpm check:tokens`,
  `pnpm check:contrast` in `web/` (full details in [`web/AGENTS.md`](web/AGENTS.md)).
- Android: `android/scripts/check.sh` runs `assembleDebug`, `lintDebug`,
  `testDebugUnitTest` with JDK 17+ and `ANDROID_HOME`/`ANDROID_SDK_ROOT`
  providing `platforms;android-37.1` + `build-tools;37.0.0`; CI is
  path-filtered on `android/**` and `contracts/openapi-v1.json`;
  `tools/verify.py` reports an explicit incomplete skip (exit code 2) when no
  Android SDK is configured. The JVM tests include `OpenApiContractTest`
  reading `contracts/openapi-v1.json`. See [`android/AGENTS.md`](android/AGENTS.md).
- `docker compose config` validates deployment (set `DATABASE_PASSWORD` first —
  Compose fails fast without it); `docker compose up --build` boots app +
  Postgres. Digest pins in `Dockerfile`/`compose.yaml` are deliberate; bump
  them deliberately, never float a tag.
- Detailed test, migration and verification guidance:
  [`docs/development.md`](docs/development.md). Toolchain ledger:
  [`docs/toolchain.md`](docs/toolchain.md), enforced by
  `tests/test_version_trains.py`.

## Conventions and security rules

- Keep the flat `app/` layout; one responsibility per module, short lowercase
  `snake_case` module names, `CapWords` classes, `Error`-suffixed exceptions;
  test files mirror the module under test (`tests/test_config.py` for
  `app/config.py`).
- **Configuration:** bootstrap env-only plumbing is in `app/config.py`;
  runtime product settings are UI-owned in PostgreSQL (`app_settings` /
  `app_setting_secret`, edited only by instance admins at `/settings`,
  write-only secrets with `<key>_configured` booleans). **Never** add product
  settings to env or return/log secret values; runtime env vars are filtered
  out after the one-time legacy import. Never read, print or commit `.env`
  (gitignored); keep runtime secrets write-only and encryption keys in
  separate custody. Full details: [`docs/configuration.md`](docs/configuration.md).
- **Never edit an applied migration.** Schema changes are new Alembic
  revisions (numbered `0001`, `0002`, ...); downgrades drop what the revision
  made. `uv.lock` is the dependency source of truth; regenerate when
  `pyproject.toml` changes.
- **No environment setup token, anywhere.** First access uses a per-boot setup
  token minted at startup, hashed into `setup_state`, rotated each boot while
  no admin exists, logged once as `setup_token=`; recovery is CLI-only
  (`create-admin`, refuses when an admin exists).
- Project-private visibility returns 404 for invisible resources (403 only
  when visible but insufficient role); errors use the canonical RFC 9457
  problem+json envelope; health/readiness probes are documented in
  [`docs/conventions.md`](docs/conventions.md). **Documented deviations
  (do not "fix" these)** and API conventions live in
  [`docs/conventions.md`](docs/conventions.md) and
  [`docs/api.md`](docs/api.md).
- Cross-subproject contract changes update every consumer and generated
  output in the same change (contract, web types, Python client models, MCP
  surface, Android DTOs/fixtures, docs and tests); never hand-edit generated
  files. The MCP `dispatch-client` dependency is an exact pin
  (`1.1.0`) with a transitional path source in `mcp/dispatch-mcp/pyproject.toml`
  owned by the Dispatch repo maintainers (`@JakePeralta7`); removal trigger is
  the published PyPI release. Until removed, build the MCP image from the repo
  root so `clients/python` is in context (see [`docs/mcp.md`](docs/mcp.md)).
- Independent subprojects keep concise package-local `README.md`/`AGENTS.md`/
  `CHANGELOG.md` linking back to `docs/`; MCP release notes live in
  `mcp/dispatch-mcp/CHANGELOG.md` while root `CHANGELOG.md` stays the umbrella.

### Documented exceptions (do not "fix")

- **Flat `app/` for a deployable** is the accepted convention; do not rename it
  to `src/`.
- **`web/icons` submodule** is the accepted shared-icons source; shared UI
  primitives/tokens stay in the exact-pinned published
  `@jakeperalta7/ui-components` package (`2.2.0`), never copied into `web/`.
- **`requirements.lock` open follow-up:** ADR 0029 leaves the fleet policy
  (keep generated requirement exports ignored vs commit with regeneration
  checks) open. Dispatch currently generates `requirements.lock` only in the
  CI dependency-audit step and ignores `/requirements.lock` at repo root;
  `clients/python/dist/`, `.superpowers/`, `.venv`, caches and build outputs
  stay untracked/ignored.
- Web-specific deviations (Biome/tsconfig inheritance from ui-components and
  deliberate rule overrides) are recorded in [`web/AGENTS.md`](web/AGENTS.md).

## Toolchain baseline and exceptions

The ecosystem baseline is recorded in the hub's `docs/toolchain-baseline.md`
(XAPP-09/EAB-8). This repo's pin ledger is [`docs/toolchain.md`](docs/toolchain.md),
enforced by `tests/test_version_trains.py`. Dependency updates use Dependabot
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

## Sibling repos worth copying from (read, then write your own code)

- `E:\Git\Plogger` — flat `app/` layout, `AGENTS.md` shape, verify/CI parity,
  logging/request-id middleware, trusted-proxy handling, single-process
  WebSocket rationale.
- `C:\Git\Ampy3` — pydantic-settings shape (trusted-proxies parsing, URL
  construction), Alembic-at-startup approach.
- `C:\Git\mcp-gateway` — Dockerfile `uv sync --frozen` builder pattern,
  per-boot setup-token standard, digest pinning.
- `E:\Git\Dossier` — `compose.yaml` `x-hardening`/`x-logging` anchors.
