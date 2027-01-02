# Development

```sh
uv sync --frozen
uv run pytest -m "not slow"
python tools/verify.py   # the full CI gate: lockfile, lint, format, types, tests
python -m app            # run the backend directly (reads .env / environment); mounts web/dist if present
```

Test-suite baseline, runtime/diff-coverage/mutation ratchets, the slow lane
(`uv run pytest -m slow`), invariants register, contract-surface map and
new-test justification gate are documented in [`testing.md`](testing.md) and
configured in [`../tests/suite_health.json`](../tests/suite_health.json);
`tools/verify.py` and CI enforce them.

Tests run against real PostgreSQL 19 (there is no SQLite path). For the test
step, `tools/verify.py` starts a throwaway `postgres:19-alpine` container on a
free loopback port — the same digest `compose.yaml` deploys — and removes it
afterwards; CI mirrors this with a `services: postgres` container. Both use the
`dispatch_test` database. To use an existing server instead, set
`DISPATCH_TEST_DATABASE_URL` to a PostgreSQL 19 database whose name contains
`_test` (for example `postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch_test`)
before running `uv run pytest`. The fixtures truncate every table and the
migration tests drop the `public` schema, so the suite refuses any database
without that marker unless `DISPATCH_TEST_ALLOW_DESTRUCTIVE=1` is set to
acknowledge the data loss. URL normalization, the fail-closed guard and the
per-test truncate SQL come from the exact-pinned
`quoin_devtools.pytest_helpers`/`quoin_devtools.testing` helpers (with the
guard also checked against the connected database's `current_database()`,
and errors never echoing credentials); Dispatch keeps its env names,
fixtures, migration setup and schema reset. The role must own the database
and be able to create/drop scratch databases (the guard's own tests do this).

## Schema migrations

Startup runs `alembic upgrade head` with the baseline-stamp recovery in
`app/db.py`. The whole check/restamp/upgrade sequence is serialised by a
PostgreSQL session advisory lock keyed `(0, 0x4D494752)` (`"MIGR"`), held on
its own connection and released on both success and failure, so two
concurrent starters cannot race the recovery or the migration itself.

## Verification matrix

`python tools/verify.py` runs the exact CI command list locally, in order
(backend, frontend steps with `web` as cwd, dispatch-mcp steps with
`mcp/dispatch-mcp` as cwd, dispatch-client steps with `clients/python` as
cwd, then Android), stopping at the first failure. It executes stdlib
`subprocess` argv lists with no shell, so it behaves the same on Windows and
Linux. `tests/test_ci_parity.py` fails when `tools/verify.py` and
`.github/workflows/ci.yml` drift in either direction. Android entries marked
CI-only are skipped with a note locally; an unavailable Android SDK makes the
verifier report an explicit incomplete skip with exit code 2 (never a silent
pass).

- **Backend:** `uv lock --check`, `uv sync --frozen`,
  `uv run ruff check app tests tools scripts`,
  `uv run ruff format --check app tests tools scripts`,
  `uv run mypy app tests`, `uv run lint-imports`,
  `uv run coverage run --branch --source=app -m pytest -q -m "not slow"
  --junitxml=pytest-report.xml`, `uv run coverage json -o coverage.json`,
  the ADR 0023 `Runtime budget`, `Diff coverage` and `New-test justification`
  steps (see [`testing.md`](testing.md)), `uv audit`, and the locked
  `uv export` + `uvx pip-audit --require-hashes` dependency audit. Ruff
  targets `py314` at line-length 100; mypy runs with `check_untyped_defs`.
  `uv run lint-imports` enforces the `.importlinter` layer ratchet (baselined
  violations only; new ones fail). Slow-marked tests run in the nightly slow
  lane (`uv run pytest -q -m slow`), not the PR lane.
- **Test database:** real PostgreSQL 19 only - no SQLite, no `create_all`
  fallback, no skipped database tests. The test step reads
  `DISPATCH_TEST_DATABASE_URL`; when unset, `tools/verify.py` provisions a
  throwaway digest-pinned `postgres:19-alpine` container (the same digest
  `compose.yaml` deploys), removes it afterwards including on failure, and CI
  uses a `services: postgres` container; both name the database
  `dispatch_test`. The session fixture runs `alembic upgrade head` once and
  each test starts from `TRUNCATE ... RESTART IDENTITY CASCADE`.
  Destructive fixtures (per-test truncation, migration schema resets) refuse a
  database whose name lacks `_test` unless `DISPATCH_TEST_ALLOW_DESTRUCTIVE=1`
  is set; the shared `quoin-devtools` helpers normalize the URL, enforce the
  guard against the connected database and build the truncate statement.
  Backup/restore integration tests run a real `pg_dump`/`pg_restore` round
  trip and fail closed (never skip) if either tool is missing or older than
  PostgreSQL 19; CI installs `postgresql-client-19` from the PGDG apt
  repository and prepends `/usr/lib/postgresql/19/bin` to `PATH` (bypassing
  Ubuntu's `pg_wrapper`, which can select an older preinstalled client), so
  local runs need the matching client tools on `PATH` (or
  `DISPATCH_PG_DUMP_BIN` pointing at a PostgreSQL 19 `pg_dump` plus a matching
  `pg_restore` on `PATH`).
- **Frontend (`web/`):** `pnpm install --frozen-lockfile`, `pnpm run
  check:api`, `pnpm typecheck`, `pnpm lint`, `pnpm test`, `pnpm build`,
  `pnpm check:pwa`, `pnpm check:bundle`, `pnpm check:icons`,
  `pnpm check:tokens`, `pnpm check:contrast`, the mocked Playwright suite
  (`pnpm run test:e2e`), and the real-backend critical journey
  (`pnpm run test:e2e:real`). CI's frontend job installs Chromium
  (`pnpm exec playwright install --with-deps chromium`, CI-only) and supplies
  a PostgreSQL 19 service database via `DISPATCH_E2E_DATABASE_URL`; locally,
  `tools/verify.py` provisions a throwaway database for the real journey or
  uses `DISPATCH_E2E_DATABASE_URL` when set (the database must be fresh and
  named `*_test`). The real journey boots `python -m app` serving the built
  `web/dist`, captures the per-boot setup token, and drives first-run setup,
  project/task creation, reload persistence and sign-out/sign-in with
  user-visible locators and no API mocks or fixed sleeps. `@ui` compiles the
  installed
  `@jakeperalta7/ui-components@2.5.2` source (public npm registry, no install
  auth); the `sharedIcons` Vite plugin emits only `*.svg` files from the
  `web/icons` submodule into `dist/`. `web/tsconfig.json` and
  `web/biome.json` extend the ui-components `tooling/` bases; host deviations
  are recorded in `web/AGENTS.md` (Biome strict JSON has no comments).
  Frontend contract tests consume shared ui-components fixtures/suites
  (`@jakeperalta7/ui-components/test/errorEnvelopes`,
  `.../test/http-conformance`); host-specific policy cases stay in host
  tests.
- **Deployment:** `docker compose config` validates the merged stack (set
  `DATABASE_PASSWORD` first; Compose fails fast without it); `docker compose
  up --build` boots app + Postgres. Digests in `Dockerfile`/`compose.yaml`
  are pinned deliberately - bump them deliberately, never float a tag.
- **Android (`android/`):** `scripts/check.sh` runs `assembleDebug`,
  `lintDebug`, `testDebugUnitTest` (including the OpenAPI
  `OpenApiContractTest` and the JVM Robolectric Compose accessibility gate)
  and `assembleDebugAndroidTest` with JDK 17+, `ANDROID_HOME`/
  `ANDROID_SDK_ROOT`, and `platforms;android-37.1` + `build-tools;37.0.0`.
  The CI `android` job is path-filtered on `android/**` and
  `contracts/openapi-v1.json`; the three instrumented suites are compile-gated
  there and run weekly/manual in `.github/workflows/android-instrumented.yml`
  on an ephemeral API 37 emulator (the explicit scheduled dedicated-device
  policy in [`android/toolchain.md`](android/toolchain.md)). See
  [`android/AGENTS.md`](../android/AGENTS.md).
- **Toolchain:** the ecosystem baseline is the hub's
  `docs/toolchain-baseline.md`; this repo's pin ledger is
  [`toolchain.md`](toolchain.md), enforced by `tests/test_version_trains.py`.
  Dependency automation entries live in `.github/dependabot.yml` (three uv
  lockfiles, npm `/web`, Docker `/` and `/mcp/dispatch-mcp`, docker-compose,
  GitHub Actions and gitsubmodule).
