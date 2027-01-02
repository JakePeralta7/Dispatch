# Test-suite health and ADR 0023 ratchets

Dispatch follows the ecosystem test-suite policy in hub ADR 0023
(`docs/decisions/0023-test-suite-right-sizing.md` in the master hub): suites
are right-sized for confidence per CI minute, not test count. This page records
Dispatch's reproducible baseline, the numeric ratchets that keep the suite
from regrowing, the invariants register, the contract-surface map and the
new-test justification gate. The machine-readable manifest is
[`tests/suite_health.json`](../tests/suite_health.json).

## Baseline

Baseline commit: `fdb2cf1` (2027-01-02), locked Python 3.15 environment
(`uv sync --frozen`), disposable PostgreSQL 19 (`postgres:19-alpine`)
database. Measurements are local reproducible runs; raw logs live with the
task artifacts, not in the repo.

### Backend pytest suite

Reproduce:

```sh
uv sync --frozen
export DISPATCH_TEST_DATABASE_URL="postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch_test"
uv run pytest -q --durations=60 --junitxml=pytest-report.xml
```

Baseline result: **1814 tests collected** at the fixed baseline commit (Python
3.15 lock). The PR fast lane was measured on CI run **53243092868** at commit
**4dd12f9**: **1824 passed, 8 deselected, 0 skipped in 496.16 s** (JUnit lane
time 496.1 s). The PR-lane runtime budget **900 s** is that measured fast lane plus
roughly 81% margin for shared-runner variance; the full suite including the
nightly slow lane was not separately timed. Observed over-cap fast-lane tests
from that run (per-test gate) were:

| Test | CI wall time |
| --- | ---: |
| `tests/test_settings_api.py::test_oidc_stored_config_is_live_and_fail_closed` | 16.9 s |
| `tests/test_scheduler.py::test_scheduler_loop_reloads_settings_every_tick` | 15.2 s |
| `tests/test_project_import.py::test_newer_major_missing_and_older_format_versions` | 14.0 s |
| `tests/test_external_sharing.py::test_guest_cannot_read_workspace_wide_goal_portfolio_or_dashboard` | 11.4 s |

The scheduler test's deterministic 15 s sleep was optimized to an immediate
tick (sub-second locally), and the other three are sub-second locally but hit
shared-runner variance; the per-test cap is **20 s** to keep hang detection
while absorbing that variance without moving those keep-list tests to nightly.
CI/verify emit `--durations=25` for future slowest-test ranking. The remaining
full-suite/slow-lane slowest-ranking follow-up is **not yet queued** because
the gateway was unreachable; the orchestrator will create it when reachable
(revisit by **2027-01-16**). Slow-lane candidates were selected from fixed
sleeps and real PostgreSQL 19 round-trip tests:

| Test | Selection signal |
| --- | --- |
| `tests/test_backup.py::test_real_postgres_backup_restore_round_trip` | slow-lane candidate (real PG dump/restore round-trip) |
| `tests/test_backup.py::test_real_unstamped_database_fails_closed` | slow-lane candidate (real PG fail-closed round-trip) |
| `tests/test_migrations.py::test_upgrade_downgrade_and_upgrade_round_trip` | slow-lane candidate (upgrade/downgrade/upgrade migrations) |
| `tests/test_goals.py::test_concurrent_goal_writes_serialize_version_and_links` | slow-lane candidate (fixed 0.25 s concurrency sleeps) |
| `tests/test_goals.py::test_concurrent_portfolio_writes_serialize` | slow-lane candidate (fixed 0.25 s concurrency sleeps) |
| `tests/test_time_tracking.py::test_entry_write_waits_for_timesheet_lock_and_returns_conflict` | slow-lane candidate (fixed 0.2 s lock-wait sleep) |
| `tests/test_time_tracking.py::test_submit_waits_for_entry_lock_and_reads_locked_entries` | slow-lane candidate (fixed 0.2 s lock-wait sleep) |
| `tests/test_web_push.py::test_sender_times_out_on_a_slow_endpoint` | slow-lane candidate (2 s slow-endpoint timeout) |

### Critical-module coverage

Focused coverage uses
`uv run coverage run --branch --source=app -m pytest -q <module tests>` then
`uv run coverage json`; the per-module statement/branch percentages are
recorded with the mutation table below.

### Mutation score on critical modules

Measured with `cosmic-ray==8.10.0` via `uv run python tools/run_mutation.py`
(the script snapshots/restores sources and runs each module's focused tests
unmutated first). Floors start just below the measured baseline and are
reviewed periodically:

| Critical module | Focused tests | Coverage | Mutants | Killed | Score | Floor |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `app/auth/net.py` | `tests/test_auth_transport_contracts.py`, `tests/test_auth_net.py` | 87% line / 67% branch | 22 | 19 | 86.4% | 80% |
| `app/auth/cookies.py` | `tests/test_auth_transport_contracts.py` | 100% line | 12 | 12 | 100.0% | 90% |
| `app/services/slugs.py` | `tests/test_slugs_service.py` | 100% line / 100% branch | 65 | 38 | 58.5% | 55% |

### Flake history

CI flake telemetry is not available from a local worktree. Git history has no
observed rerun/flake-fix trail for the current suite; the known timing risks
are poll/`sleep(0)` lock-race helpers and bounded `wait_for` timeouts in the
concurrency tests. The quarantine register starts empty. Reproduce when
telemetry is available with
`gh run list --workflow=ci.yml --limit 30 --json databaseId,headSha,conclusion,attempt`
(or the repository CI provider equivalent) and inspect rerun attempts.

### Frontend / client / MCP baselines

Node and pnpm are not installed in this measurement environment, so frontend
Vitest/Playwright runtimes were not measured here. Their reproducible commands
remain the CI steps (`pnpm test`, `pnpm run test:e2e`, `pnpm run test:e2e:real`
in `web/`), the Python client `uv run pytest -q` in `clients/python/` and the
MCP server `uv run pytest -q` in `mcp/dispatch-mcp/`; their existing per-job CI
timeouts remain the interim bounds. The critical-module regression tests for
the backend stay in the PR lane; slow tests move to the nightly lane.

## Ratchets

All numeric thresholds live in `tests/suite_health.json`; CI and tests enforce
them (no threshold is duplicated in workflow YAML).

### Runtime budget and slow lane

- Backend PR suite budget: **900 s** for the fast lane
  (`uv run coverage run --branch --source=app -m pytest -q -m "not slow"
  --junitxml=pytest-report.xml --durations=25`), measured 496.16 s on CI run
  53243092868 at commit 4dd12f9. `tools/check_runtime_budget.py` fails when
  the JUnit suite time exceeds the budget, when any non-slow test's JUnit wall
  time exceeds the enforced per-test cap (**20 s**, justified above), when a
  slow test leaks into the PR lane (parameterized and class-based node ids
  normalized), when the JUnit test count exceeds the configured ceiling, or
  when the quarantine register has an ownerless/expired entry.
- Slow-lane selection: `slow_lane_threshold_seconds` (3 s
  baseline JUnit wall time or fixed sleeps) is advisory selection guidance;
  the per-test cap above is the enforced PR-lane ceiling. Currently marked
  `@pytest.mark.slow`:
- `tests/test_backup.py::test_real_postgres_backup_restore_round_trip`
- `tests/test_backup.py::test_real_unstamped_database_fails_closed`
- `tests/test_goals.py::test_concurrent_goal_writes_serialize_version_and_links`
- `tests/test_goals.py::test_concurrent_portfolio_writes_serialize`
- `tests/test_migrations.py::test_upgrade_downgrade_and_upgrade_round_trip`
- `tests/test_time_tracking.py::test_entry_write_waits_for_timesheet_lock_and_returns_conflict`
- `tests/test_time_tracking.py::test_submit_waits_for_entry_lock_and_reads_locked_entries`
- `tests/test_web_push.py::test_sender_times_out_on_a_slow_endpoint`
- Nightly lane: `.github/workflows/nightly.yml` runs `uv run pytest -q -m slow`
  against the same disposable PostgreSQL service, and runs the mutation floors.
- `tests/test_suite_health.py` checks that the `slow` marker decorates exactly
  the manifest list.

### Diff coverage

Changed executable lines under `app/` require **80%** line coverage in CI
(`tools/check_diff_coverage.py coverage.json`). The CI Test step runs the
suite under `coverage run --branch --source=app`; a changed `app/` file absent
from the coverage report fails closed. Thresholds are raised, never lowered.
Global coverage is observed, not a gate.

### Mutation floors

Periodically reviewed floors on the critical modules above:

- `app/auth/net.py` ≥ 80%
- `app/auth/cookies.py` ≥ 90%
- `app/services/slugs.py` ≥ 55%

`tools/run_mutation.py` runs each module's focused tests unmutated first and
fails the module closed if that baseline does not pass; it also rejects an
unknown `--module`. It then runs each floor with cosmic-ray and fails below
the floor; the nightly workflow invokes it. Pure DB-free selections set
`"noconftest": true` in the manifest so cosmic-ray does not pay Dispatch's
full conftest import per mutant. Floors are relative to the recorded
tool/version and focused test command, so compare only same-policy runs.

### Flake budget and quarantine

Zero new flaky tests. A flaky high-risk test is never silently deleted: fix
the root cause or quarantine it in `tests/suite_health.json` `quarantine`
with:

- `test`: exact pytest node id;
- `owner`: responsible person/team;
- `reason`: root-cause issue reference;
- `expires`: ISO date (already-expired entries fail the gate).

`tests/test_suite_health.py` validates every manifest entry on every PR and
`tools/check_runtime_budget.py` re-validates the register in the CI Runtime
budget step so an ownerless or expired entry fails closed. The register starts
empty. Retries/xfail are not root-cause fixes. The keep list in ADR 0023 still
applies: authentication/authorization/CSRF/OIDC, migrations, backup/restore,
idempotency/concurrency, realtime and critical journeys cannot be removed
without equivalent green coverage.

### Invariants register

Each property that must never break has one named test at the cheapest proving
layer (also in `tests/suite_health.json`, validated by
`tests/test_suite_health.py`).

| Invariant id | Category | Property | Named test |
| --- | --- | --- | --- |
| `project_role_visibility` | authorization | Viewers are read-only and project resources are invisible (404) to non-members. | `tests/test_api_tasks.py::test_viewer_read_only_and_outsider_invisible_matrix` |
| `csrf_double_submit` | authorization | Mutating requests require a valid session-bound CSRF token; failures return 403 with a fresh cookie. | `tests/test_auth_admin.py::test_csrf_missing_and_wrong_403_with_fresh_cookie_retryable` |
| `uniform_login_failure` | authentication | Unknown users and wrong passwords return the same 401 without revealing account existence. | `tests/test_auth_admin.py::test_login_uniform_401_for_unknown_and_wrong_password` |
| `api_token_hashed_at_rest` | secret-storage | API tokens are returned once and stored only as hashes. | `tests/test_api_tokens_export.py::test_token_create_once_list_and_bearer_write_happy_path` |
| `webhook_secret_not_exposed` | secret-storage | Webhook subscription responses never expose the stored HMAC secret ciphertext. | `tests/test_webhooks.py::test_subscription_row_never_exposes_ciphertext` |
| `migration_preserves_data` | migrations | Schema migrations preserve populated baseline data across upgrade/downgrade/upgrade. | `tests/test_migrations.py::test_upgrade_preserves_populated_baseline_data` |
| `backup_restore_roundtrip` | backup-restore | Real pg_dump/pg_restore backup and restore round-trips PostgreSQL data without loss. | `tests/test_backup.py::test_real_postgres_backup_restore_round_trip` |
| `setup_token_redaction` | retention-redaction | Only the scoped bootstrap setup-token field is exempt from log redaction. | `tests/test_log_redaction.py::test_setup_token_exemption_protects_only_the_token_field` |
| `retention_sweep_bounds` | retention-redaction | Retention sweeps delete only expired rows and leave recent data intact. | `tests/test_retention.py::test_sweep_deletes_only_old_activity_receipts_and_expired_sessions` |
| `idempotency_failure_rollback` | data-integrity | A validation failure after an idempotency claim rolls the claim back so retries are not poisoned. | `tests/test_task_idempotency.py::test_validation_failure_rolls_back_the_claim` |
| `idempotent_create_concurrency` | idempotency-concurrency | Concurrent creates with the same Idempotency-Key produce exactly one task and replay the response. | `tests/test_task_idempotency.py::test_concurrent_same_key_creates_exactly_one_task` |
| `realtime_fanout` | realtime | Committed API mutations publish project events to subscribed WebSocket clients. | `tests/test_realtime_ws.py::test_two_clients_receive_api_mutation_event` |

### Contract-surface-vs-test map

`tests/suite_health.json` `contract_surface` maps every public surface entry
to at least one named test; `tests/test_suite_health.py` fails when the
surface and map diverge:

- **Public `/api/v1` OpenAPI operations** (298): every `operationId` in
  `contracts/openapi-v1.json` maps to an existing API/contract test.
- **MCP tools** (229): every tool in
  `mcp/dispatch-mcp/tests/golden/tools.json` maps to the golden-schema
  parity test and the tool-registration contract test.
- **Client exports** (67): every `__all__` export in
  `clients/python/src/dispatch_client/__init__.py` maps to
  `clients/python/tests/test_public_api.py::test_every_exported_name_resolves`.
- **Webhook event types** (27): every `WebhookEventType` literal in
  `app/vocabularies.py` maps to the event-catalogue contract test.
- **WebSocket paths** (1): the `/ws` route in `app/realtime/router.py` maps to
  the realtime fan-out test.

Adding a route, tool, export, event or socket path without adding it to the
map and to a test fails the gate. `tests/test_suite_health.py` additionally
recomputes source evidence for every OpenAPI mapping: the HTTP `METHOD` and
the URL expression must be correlated on the same call (resolving module
constants, local variables and same-module helper calls), and the mapped
event/export/socket tests must reference the surface, so filename/tag-name
heuristics or unrelated method/path calls cannot satisfy the gate. Operations
without any exercising test were covered by `tests/test_api_contract_gaps.py`.

### New-test justification gate

Every test added on a branch must name the behavior and the failure mode it
protects (`tools/check_new_tests.py`, run in CI with `fetch-depth: 0`):

- Python test functions carry a docstring with `Behavior:` and `Failure:`
  lines and an observable assertion (`assert`, `pytest.raises`/`warns` or
  unittest `assert*`; mock-call assertions alone do not count).
- Vitest/Playwright tests carry an adjacent comment block with `Behavior:` and
  `Failure:` and an `expect()` assertion.
- Mechanical tautologies (`assert True`, comparing a variable to itself) fail
  the gate. Snapshot-only, mock-call-only and coverage-only tests are rejected
  in review even with a docstring.

The gate compares the branch against its merge base (`origin/main` on
branches, `HEAD~1` on main); set `DISPATCH_DIFF_BASE` or pass `--base <rev>`
locally. An all-zero event SHA is treated as absent; an unresolvable explicit
base fails closed.

### Soft test-count ceiling

Observed count: **1832 collected backend tests** (baseline
1814; no target or KPI). `tools/check_runtime_budget.py`
hard-caps the JUnit collected count at 2000 and
`tests/test_suite_health.py` checks the manifest ceiling is not below the
baseline passed count; the ceiling exists only to catch accidental
duplication/growth, not to drive deletions.

## Evidence before deletion and exceptions

Per ADR 0023, a test is removed or consolidated only with per-test coverage,
mutation evidence, a temporary production break or documented review of an
obvious tautology, in small batches with full CI green. High-risk tests stay
until an equivalent replacement is green. Repo-specific exceptions live here
if needed; ecosystem-wide exceptions belong in the hub
`docs/pattern-exceptions.md`.

## Local verification

```sh
uv run ruff check app tests tools scripts
uv run ruff format --check app tests tools scripts
uv run mypy app tests
uv run lint-imports
uv run coverage run --branch --source=app -m pytest -q -m "not slow" --junitxml=pytest-report.xml --durations=25
uv run coverage json -o coverage.json
uv run python tools/check_runtime_budget.py pytest-report.xml
uv run python tools/check_diff_coverage.py coverage.json
uv run python tools/check_new_tests.py
uv run pytest -q -m slow              # nightly slow lane
uv run python tools/run_mutation.py   # slow: mutation floors
```

`python tools/verify.py` runs the full CI command list locally, including the
new ratchet steps; `tests/test_ci_parity.py` fails if CI and `verify.py`
drift.

## Revisit triggers

Per ADR 0023: an escaped regression traceable to a removed test; runtime or
flake not improving; mutation tooling unavailable (use documented review
evidence and keep the manual floor check); a shared-library major release; or
a new test stack. **Baseline revisit by 2027-01-16:** re-check the CI fast-lane
runtime margin and ranked slowest tests (CI emits `--durations=25`), and queue
the remaining full-suite/slow-lane ranking follow-up once the gateway is
reachable. Raise mutation floors after cleanup; never lower the global
coverage floors or remove a keep-list test without an equivalent replacement
green.
