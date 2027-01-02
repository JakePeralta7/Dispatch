# AGENTS.md

Guidance for AI agents working on Dispatch. Longer docs live under
[`docs/`](docs/README.md); the nearest `AGENTS.md` governs inside each
subproject (architecture/siblings: [`docs/architecture.md`](docs/architecture.md)).

## Purpose

Local-only, self-hosted task-board / project-management app (projects, boards,
tasks with human keys like `DSP-123`, comments, attachments, realtime change
events). Federated multi-artifact repo: each subproject builds or releases
independently and communicates only over public contracts (OpenAPI, package
API, MCP schema, DTOs) — never import another subproject's internals or share
a database/table/volume/session cookie.

## Repository layout

| Path | Purpose |
| --- | --- |
| `app/` | Flat deployable Python server (`python -m app` -> `app/__main__.py` -> `create_app()` under uvicorn); stays flat, not a library. |
| `alembic/` + `alembic.ini` | Schema migrations at repo root (one schema owner). |
| `contracts/openapi-v1.json` | Canonical committed API contract; generated consumers derive from it and refresh in the same change. |
| `web/` | React SPA served by the backend; see [`web/AGENTS.md`](web/AGENTS.md). `web/icons` is a git submodule (documented exception). |
| `clients/python/` | Independently released `dispatch-client` package; see [`clients/python/AGENTS.md`](clients/python/AGENTS.md). |
| `mcp/dispatch-mcp/` | Standalone stdio MCP server; see [`mcp/dispatch-mcp/AGENTS.md`](mcp/dispatch-mcp/AGENTS.md). |
| `android/` | Native Android client (Kotlin + Compose); see [`android/AGENTS.md`](android/AGENTS.md). |
| `compose.yaml`, `Dockerfile`, `.dockerignore`, `.env.example` | Deployment entrypoint and root-context image; see [`docs/deployment.md`](docs/deployment.md). |
| `docs/` | Product/operations/subproject docs; index [`docs/README.md`](docs/README.md). |
| `tests/`, `tools/`, `scripts/` | Repo-wide gates/contract/version checks, canonical verifier (`tools/verify.py`), utilities. |
| `.github/` | Reusable CI workflow, release/publish workflows, CODEOWNERS, Dependabot, PR template. |

## Commands

Run `uv sync --frozen` first. `python tools/verify.py` mirrors CI in order
(frontend `web/`, MCP `mcp/dispatch-mcp/`, client `clients/python/`) and
stops at the first failure:

```sh
uv sync --frozen
python tools/verify.py
uv run ruff check app tests tools scripts
uv run ruff format --check app tests tools scripts
uv run mypy app tests
uv run lint-imports
uv run pytest -q -m "not slow"
```

Test-suite policy, baseline and ratchets follow hub ADR 0023 and live in
[`docs/testing.md`](docs/testing.md) with the machine-readable manifest
`tests/suite_health.json`: runtime/slow-lane budgets, quarantine owner+expiry,
diff coverage, critical-module mutation floors, invariants register,
contract-surface map and new-test justification gate. New tests declare
`Behavior:` and `Failure:` in their docstring (or an adjacent comment in
`web/`) and keep an observable assertion; slow tests use `@pytest.mark.slow`
and run in `.github/workflows/nightly.yml`.

- Tests use real PostgreSQL 19 only (no SQLite, no `create_all` fallback, no
  skipped DB tests). `tools/verify.py` provisions a throwaway digest-pinned
  Postgres container unless `DISPATCH_TEST_DATABASE_URL` is set; destructive
  fixtures refuse databases without `_test` unless
  `DISPATCH_TEST_ALLOW_DESTRUCTIVE=1`. Shared pinned `quoin-devtools` test
  helpers own URL normalization, the destructive guard and truncate SQL
  (checked against the connected database's `current_database()`).
  `tests/test_ci_parity.py` fails when `tools/verify.py` and
  `.github/workflows/ci.yml` drift.
- Subproject commands and the verification matrix live in
  [`docs/development.md`](docs/development.md) and the nested `AGENTS.md`
  files. Android `android/scripts/check.sh` needs JDK 17+ and an SDK
  (`platforms;android-37.1`, `build-tools;37.0.0`); `tools/verify.py` exits 2
  (explicit incomplete skip) when no SDK is configured.
- Deployment: `docker compose config` fails fast without `DATABASE_PASSWORD`;
  `docker compose up --build` boots app + Postgres. Digest pins in
  `Dockerfile`/`compose.yaml` are deliberate — bump deliberately, never float
  a tag.

## Conventions and security rules

- Keep the flat `app/` layout; one responsibility per module, short lowercase
  `snake_case` module names, `CapWords` classes, `Error`-suffixed exceptions;
  test files mirror the module under test (`tests/test_config.py` for
  `app/config.py`).
- **Configuration:** env-only bootstrap in `app/config.py`; runtime product
  settings are UI-owned in PostgreSQL (`/settings`, instance admins,
  write-only secrets with `<key>_configured` booleans). Never add product
  settings to env or return/log secrets; runtime env vars are filtered after
  one-time legacy import. Never read, print or commit `.env` (gitignored);
  keep encryption keys in separate custody. See
  [`docs/configuration.md`](docs/configuration.md).
- **Never edit an applied migration.** Schema changes are new Alembic
  revisions (numbered `0001`, ...); downgrades drop what the revision made.
  `uv.lock` is dependency truth; regenerate when `pyproject.toml` changes.
- **No environment setup token, anywhere.** First access uses a per-boot token
  minted at startup, hashed in `setup_state`, rotated each boot while no admin
  exists, logged once as `setup_token=`; CLI-only recovery (`create-admin`,
  refuses when an admin exists). See [`docs/deployment.md`](docs/deployment.md).
- Project-private visibility returns 404 (403 only when visible but
  insufficient role); errors use canonical RFC 9457 problem+json; probes and
  documented deviations (do not "fix") live in
  [`docs/conventions.md`](docs/conventions.md) and [`docs/api.md`](docs/api.md).
- Contract changes update every consumer and generated output in the same
  change (contract, web types, Python client models, MCP surface, Android
  DTOs/fixtures, docs, tests); never hand-edit generated files. MCP
  pin/path-source/build-context rules: [`docs/mcp.md`](docs/mcp.md).
- Independent subprojects keep concise package-local
  `README.md`/`AGENTS.md`/`CHANGELOG.md` linking to `docs/`; MCP release notes
  live in `mcp/dispatch-mcp/CHANGELOG.md`, root `CHANGELOG.md` stays the
  umbrella.

### Documented exceptions (do not "fix")

- **Flat `app/` for a deployable** is accepted; do not rename to `src/`.
- **`web/icons` submodule** is the accepted shared-icons source (do not
  vendor/replace without a separate decision); shared UI primitives/tokens
  stay in exact-pinned `@jakeperalta7/ui-components` (`2.5.2`), never copied
  into `web/`.
- **`requirements.lock` open follow-up:** ADR 0029 leaves the fleet policy
  open. Dispatch generates it only in the CI dependency-audit step and
  ignores `/requirements.lock`; `clients/python/dist/`, `.superpowers/`,
  `.venv`, caches/build outputs stay ignored.
- Web-specific deviations (Biome/tsconfig inheritance and overrides) are in
  [`web/AGENTS.md`](web/AGENTS.md).

## Toolchain and references

- Pins/exceptions: [`docs/toolchain.md`](docs/toolchain.md), enforced by
  `tests/test_version_trains.py`; baseline is hub `docs/toolchain-baseline.md`
  (XAPP-09/EAB-8). Key exception: `requires-python = ">=3.14"` while CI and
  the image run 3.15. Dependency updates use Dependabot
  (`.github/dependabot.yml`; no Renovate). Sibling references:
  [`docs/development.md`](docs/development.md),
  [`docs/architecture.md`](docs/architecture.md).
