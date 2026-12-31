# Changelog

All notable changes to `dispatch-client` are documented here. The format is
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html): the
major version tracks the Dispatch API path major (1.x is `/api/v1`).

## [Unreleased]

### Changed

- Runtime now depends on exact-pinned `quoin-client==0.1.0` for shared
  transport, retry, pagination, testing and generic plugin primitives
  (auth/correlation/redaction/URL guard/idempotency) while Dispatch keeps its
  own models, operations, resources, client facade, error taxonomy/messages,
  executor/registry behavior, telemetry and public API.
- Dev tooling now uses exact-pinned `quoin-devtools==0.1.0`:
  `scripts/generate_models.py` delegates deterministic codegen invocation,
  isolated ruff formatting and freshness checks to `quoin_devtools.client` (the
  script gains `--check`, which reports the shared stale stderr hint or current
  stdout line), and `scripts/check_openapi_contract.py` uses the shared report,
  schema-index, path-parameter and generated-model check helpers. The contract
  check now also accepts path parameters declared at the path-item level as
  well as on the operation (shared helper) and uses the shared "contract"
  failure wording. The runtime package, dependencies and committed
  `models/_generated.py` are unchanged.

## [1.1.0] - 2026-12-22

### Added

- Time tracking operations (`time_entries.list/get/create/update/delete/
  stop/list_task/task_summary`, `timers.start/current/stop` and
  `timesheets.list/get/submit/withdraw/approve/reject`) with a typed
  `time_tracking` resource, regenerated wire models and registry coverage.
- External-sharing operations: `share_links.list/create/get/revoke` and
  `guests.list/invite/get/update/revoke` plus `guests.projects.grant/revoke`,
  with typed `ShareLinksResource`/`GuestsResource` methods, generated wire
  models and registry coverage. Share-link creation returns the capability
  token exactly once; guest grants are read or comment only.
- Approval operations (`approvals.list`, `tasks.approval.get`,
  `tasks.approval.request`, `tasks.approval.decide`,
  `tasks.approval.cancel`) with typed `TasksResource` methods, generated
  wire models and registry coverage. Every approval write carries the task's
  `expected_version`.
- Goal/OKR, portfolio and strategy-map operations (`goals.list/create/get/
  update/delete`, `goals.projects.link/unlink`, `goals.tasks.link/unlink`,
  `strategy_map.get`, `portfolios.list/create/get/update/delete` and
  `portfolios.projects.link/unlink`) with typed `goals` and `portfolios`
  resources, generated wire models and registry coverage.
- Workload & capacity planning operations (`workload.workspace`,
  `workload.project`, `workload.get_settings`,
  `workload.update_settings`, `workload.list_capacities`,
  `workload.set_capacity`, `workload.clear_capacity`) with a typed
  `workload` resource, generated wire models and registry coverage.
- Dashboard operations (`dashboards.list/create/get/update/delete/
  set_default/clear_default/data/project` and `dashboards.widgets.create/
  update/delete/data`) with a typed `dashboards` resource, generated wire
  models and registry coverage.

  Note on generated model names: `models/_generated.py` names inline
  OpenAPI enums by traversal order (`Sharing`, `Version`, `Name2`, ...),
  so adding schemas can move those synthetic names between releases. They
  are an implementation detail of the generated module: consumers should
  import the named models (`SavedFilterRead`, `DashboardRead`, ...) rather
  than the inline aliases.
- Project overview and status-update operations
  (`projects.overview.get/update`, `projects.overview.resources.add/update/
  delete/reorder`, `projects.status_updates.list/get/create/update/delete`
  and `projects.status_updates.comments.list/create/update/delete`) with
  typed `ProjectsResource` methods, generated wire models and registry
  coverage.
- Template operations (`project_templates.list/create/get/update/delete/
  instantiate` and `task_templates.list/create/get/update/delete/instantiate`)
  with a typed `templates` resource, generated wire models and registry
  coverage; both instantiate operations declare optional `Idempotency-Key`
  support with header replay semantics.
- Recurrence operations (`tasks.get_recurrence`, `tasks.set_recurrence`,
  `tasks.delete_recurrence`) with typed resource methods, generated wire
  models and registry coverage.
- Notification operations (`inbox.unread_count`,
  `notifications.get_preferences`, `notifications.update_preferences`,
  `notifications.list_mutes`, `notifications.create_mute`,
  `notifications.delete_mute`) with a typed `NotificationsResource`,
  generated wire models and registry coverage.
- Automation operations (`automation_catalog.list`, `automation_rules.list/
  create/get/update/delete/duplicate/dry_run/run`, `automation_runs.list/get/
  retry` and `workspace_automation_rules.list/create/get/update/delete`) with
  a typed `automations` resource, generated wire models and registry
  coverage.
- Form/intake operations (`forms.list/create/get/update/delete/
  regenerate_token/revoke_token` and `forms.submissions.list/get/create`)
  with a typed `forms` resource, generated wire models and registry
  coverage; public form links are capability tokens returned once on
  create/regenerate and revocable.
- Saved-view operations (`saved_filters.list/get/create/update/delete/
  set_default/clear_default`) with a typed `saved_filters` resource,
  generated wire models and registry coverage.
- E17 assignee subresource operations (`tasks.assignees.add`/`remove`/
  `set_primary`) with the matching `tasks` resource methods; the regenerated
  wire models carry the task `assignees[]` set next to the legacy primary
  `assignee_id`.
- Registry coverage grows from 11 operations at 1.0.0 to 154 in 1.1.0.

### Changed

- Regenerated wire models from Dispatch's EAB-87 OpenAPI snapshot: the
  search response is now the additive `SearchItems` envelope and the
  generated `ItemsSearchResultRead` class was renamed to `SearchItems`.
  Import `SearchItems` instead of the old generated name.

### Fixed

- Error parsing follows the canonical problem envelope: `detail` (then
  `title`, then `HTTP <status>`) is the message, `fields` is derived from the
  `errors` array, and the removed legacy `message`/`fields` wire members are
  neither required nor read.

## [1.0.0] - 2026-12-18

### Added

- Independent `uv` project for `dispatch-client` under `clients/python`, with
  its own `pyproject.toml`, `uv.lock` and virtual environment (not a workspace).
- Transport protocols (`SyncTransport`, `AsyncTransport`), httpx-backed
  implementations with pooling, redirects disabled and TLS verification that
  cannot be turned off, plus bounded `Timeout` values.
- `normalize_base_url` validating absolute https URLs (http only with an
  explicit opt-in) and normalizing them to end in `/api/v1`.
- Error hierarchy mapped to Dispatch's `{code, message, fields?}` envelope,
  including version-conflict and idempotency-in-progress conflicts, rate
  limiting with `Retry-After`, and protocol errors carrying the request id.
- Retry policy with operation-aware classification, exponential backoff and
  full jitter, a total elapsed budget and a capped `Retry-After`.
- Pagination normalization for `Items[...]` envelopes, bare arrays,
  `x-total-count` and body `total_count`, with `limit + 1` probing and a hard
  row cap.
- Generated Pydantic wire models from Dispatch's committed `contracts/openapi-v1.json`
  plus the task-model re-exports used by the registry.
- Test doubles (`FakeTransport`, `RecordedTransport`, `make_response`) in
  `dispatch_client.testing`.
- Declarative operation registry (`Operation`, `OperationRegistry`, `Scope`,
  `IdempotencySupport`, `ReplaySemantics`) with path-parameter declarations,
  validation of routes/scopes/idempotency/retry safety, and a `--check` CLI.
- The default operation table for tasks, statuses, projects, auth and comments.
- Executor that owns retries (safe methods only, `Retry-After`, total budget),
  maps responses to typed results or the error hierarchy, and drives the plugin
  chain with an in-process circuit breaker.
- Ordered plugin chain with typed request/response/error contexts and six
  built-in plugins: URL guard, bearer auth, correlation, idempotency,
  redaction and telemetry.
- `DispatchClient` and `AsyncDispatchClient` facades plus typed `auth`,
  `projects`, `statuses` and `tasks` resources, with sync/async parity tests.
- `scripts/check_openapi_contract.py` cross-checking registered operations,
  path parameters and wire models against `contracts/openapi-v1.json`.
