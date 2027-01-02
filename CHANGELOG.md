# Changelog

All notable changes to Dispatch are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> Note: this file was seeded with an `[Unreleased]` section summarising work
> landed on `main` since the `v1.0.0` tag (the repository previously had no
> root changelog). Entries are derived from the commit log for that range only.
> The `dispatch-mcp` subpackage versions independently (currently `0.1.6`).

## [Unreleased]

### Added

- ADR 0023 suite-health ratchets and baseline for Dispatch (DSP-5):
  recorded a reproducible baseline (runtime, slowest tests, coverage and
  critical-module mutation scores) in `docs/testing.md` and added enforced
  PR runtime budget, slow lane (`@pytest.mark.slow` + nightly workflow),
  quarantine owner/expiry policy, diff coverage, mutation-score floors,
  invariants register, contract-surface-vs-test map and new-test
  justification gate (`tests/suite_health.json`, `tools/check_*.py`,
  `tools/run_mutation.py`), wired into CI and `tools/verify.py`.
- Android Robolectric Compose/a11y gate and instrumented policy (DSP-6):
  `testDebugUnitTest` now runs JVM Robolectric Compose tests
  (`DispatchDomainUiTest`, `SetupScreenUiTest`, `HomeScreenUiTest`,
  `TaskScreensUiTest`, `AdaptiveShellUiTest`) covering merged/cleared
  semantics, live regions, 48 dp touch targets, 200% font-scale reflow,
  compact/expanded shell layout, Setup `FLAG_SECURE` and a minimal light/dark
  screenshot smoke, closing the M5 accessibility-evidence gap. Regular Android
  CI also runs `assembleDebugAndroidTest` to compile-gate the three
  instrumented suites, which run weekly on main and on manual dispatch in
  `.github/workflows/android-instrumented.yml` on a fresh ephemeral API 37
  emulator (dedicated-device policy in `docs/android/toolchain.md`).
- Native Android client M0 (`android/`, EAB-132): Kotlin/Compose subproject
  with a fixed 12-module graph, AndroidKeyStore-sealed `dsp_` token storage,
  typed REST/WebSocket client, manual server setup, projects/tasks screens and
  a path-filtered Android CI job (`android: Android SDK 37.1, JDK 17, assembleDebug,
  lintDebug, testDebugUnitTest`). Push, inbox, approvals, search, offline
  support and the release workflow remain M1; no Firebase configuration is
  committed.
- Time tracking & timesheets (EAB-101 / E21, migration `0025`):
  manual time entries (1-86400s, local work date, `billable` flag defaulting
  true) and a single per-user start/stop timer on tasks, task totals vs the
  integer estimate (`time_tracked_seconds` additive on task payloads plus a
  summary endpoint), and weekly timesheets keyed by Monday in the workspace
  (draft/submitted/approved/rejected, submit/withdraw/approve/reject with
  optimistic versions; submitted/approved weeks lock their entries). Entries
  are private to their owner - project admin+ may inspect/correct within
  visible projects, another user's entry is the uniform 404, and nobody may
  review their own timesheet; workspace non-members see 404 and visible
  non-admins 403. Timesheet and project-time CSV exports are owner/admin-gated
  and formula-neutralised. Dashboards gain a privacy-aware `time` widget
  (own entries for members, full team for admin+) and the built-in project
  dashboard gains a seventh widget. Project archives are format `1.1.0` and
  carry completed time entries (a member's own; every entry for admin+, and
  the workspace/instance NDJSON export), restored on import onto remapped
  tasks/users. Web UI adds the task-detail Time tracking panel and the
  lazy-loaded `/timesheets` page (URL-driven week/workspace/user, team review
  list); OpenAPI, TypeScript types, `dispatch-client` (17 operations,
  `time_tracking` resource; 136 operations total) and `dispatch-mcp`
  (18 tools; 213 total, including destructive `delete_time_entry` with
  dry-run/plan token) are updated together. See `docs/time-tracking.md`.
  Rate cards, hourly rates, currency, budgets and invoicing are deferred.
- External sharing (E19, migration `0027`): workspace **guests** (a
  `workspace_member` row with role `guest`, ranked below viewer) whose only
  data access is explicit `project_member` grants of `viewer` (read-only) or
  `commenter` (read plus comments). Guests cannot see unrelated projects,
  workspace members/settings/dashboards/templates/automations or the security
  audit log, cannot manage members or share links, and a conversion to guest
  caps existing project roles at commenter. Guest invite/list/update/grant/
  revoke APIs integrate with the existing invitation email and membership
  flows. **Public read-only share links** for a project, board or task store
  only the SHA-256 of a 256-bit capability token (shown once), support expiry,
  revocation and an optional Argon2id-hashed password (HMAC unlock token in a
  header), compare digests in constant time, answer one uniform 404 for every
  invalid/expired/revoked/archived target, and are rate-limited and audited
  (create/view/password failure/revoke/expiry attempts) without leaking token
  material. Public payloads are sanitized (no comments, attachments, custom
  fields, emails or usernames). Adds the `/share/{token}` portal-lite page,
  project share-link and workspace guest admin sections, `dispatch-client`
  `share_links.*`/`guests.*` operations and nine `dispatch-mcp` `sharing`
  tools. See `docs/external-sharing.md`.
- Forms / intake (E12/EAB-92, migration `0023`): project-scoped forms built
  from ordered questions (title, description or any enabled project custom
  field) with task defaults (title/description fallbacks, priority, assignee,
  tags, due-date offset), active/expiry/submission-limit controls, a
  confirmation message and an optional redirect. Public links are capability
  tokens stored only as SHA-256 (returned once on create/regenerate,
  revocable); the public read is sanitized to form content only, and an
  unknown, revoked, expired, inactive or exhausted token is the same 404.
  Submissions validate against the live builder document, create the task
  atomically with the submission history row, attachments and default tags,
  emit a `form.submitted` activity/webhook event and notify the form owner.
  Spam controls are a honeypot plus a bounded in-process per-form/source
  throttle; the public POST is the one non-Bearer CSRF exemption (it never
  reads a session or cookie). The API, OpenAPI/TypeScript types, Python
  client (`forms` resource), `dispatch-mcp` tools and the web builder,
  public page and submissions table are updated together. Hardening: public
  links record last-used metadata (coalesced to one write a minute), required
  project fields are enforced when saving a form and fail closed with a
  generic error if one becomes required later, public intake falls back past
  a demoted/removed creator without widening its fixed capability, deleted
  projects/workspaces 404, internal submissions take typed answers plus
  base64 attachments, and builder/token activity is published.

- Task approvals (E23/EAB-103, migration `0020`): a per-task approval request
  with `not_required`/`pending`/`approved`/`changes_requested`/`rejected`/
  `cancelled` states, an any/all multi-approver policy, project-member
  validation, request/decide/cancel/re-request transitions, decision notes,
  activity-backed history and task-version optimistic concurrency. Approval
  never writes the task status or `completed_at`. Adds the `/approvals`
  workspace/My Approvals list, task badges/filters and a detail panel,
  EAB-86 notification fan-out (approval email templates included), webhook
  events, archive export/import, `dispatch-mcp` tools and `dispatch-client`
  operations. See `docs/approvals.md`.
- MCP context surface and tool selection (EAB-107 / M2, `dispatch-mcp`):
  every tool now publishes a typed `outputSchema` from the shared
  `dispatch-client` models (shared list/dry-run envelopes and composed
  export types instead of untyped `DictOutput`), list tools default to 20
  rows (capped by `DISPATCH_MAX_ROWS`) and add a pagination `hint` when
  more rows exist, and read tools accept `detail="concise"` to drop
  heavy/empty fields. Confusable tool descriptions state purpose, when not
  to use and the related tool; wire tool errors carry structuredContent
  (`code`, `message`, `retryable`, `hint`, `fields`,
  `retry_after_seconds`, `query_id`). Operators can narrow the surface with
  `DISPATCH_TOOLSETS`/`DISPATCH_TOOLS`; `search_tools` and
  `get_tool_details` expose only the available tools, and static context
  resources plus `triage_inbox`/`project_review` prompts are registered.
  The EAB-91 automation tools (17 tools: catalog, rules, runs, dry-run,
  duplicate, run/retry, workspace rules) are integrated into the
  `automations` toolset with typed outputs, detail support, rewritten
  descriptions, scoping and discovery. The EAB-103 approval tools
  (catalogued in the `approvals` toolset, 5 tools) are integrated the same
  way with typed outputs, detail mode (concise drops nested approvers/history),
  default limit 20, scoping and discovery. No backend API, schema or client
  change; package version unchanged.
- MCP protocol and operations (EAB-108 / M3, `dispatch-mcp`): read-only
  resource templates expose workspaces, projects, project tasks, project
  exports, tasks and saved views with the usual 404/403 visibility, toolset
  gating and untrusted-content fencing; two prompts (`standup_summary`,
  `draft_task`) join `triage_inbox`/`project_review`. Long import/export
  tools report MCP progress (staged for single calls, per-project for
  workspace exports) with cancellation between projects and a no-op fallback
  when the client sends no progress token. Tool, resource, template and
  prompt lists are deterministically sorted and every entry keeps a human
  title. Each tool call records one `query_id`-keyed metric entry (duration,
  outcome/error code, rows, truncation, retryable errors) without logging
  arguments or content; `export_workspace` returns its `query_id`. Evals
  grow to 22 live Q&A pairs (writes, destructive stops, 404/409,
  truncation, prompt injection, full-surface selection) plus a deterministic
  no-network structural suite. No backend API, schema or client change;
  package version unchanged.
- Goals/OKRs and portfolios (E22/EAB-102, migration `0024`):
  workspace-scoped objectives and key results (kind, parent objective, owner,
  status, manual progress or rollups from linked projects/tasks, optimistic
  version) and portfolios of visible projects with per-project completion and
  health rollups. Every rollup is computed under the caller's project-private
  visibility so hidden projects/tasks never leak through links, progress,
  portfolio rows or the strategy map. The API, OpenAPI/TypeScript types,
  `dispatch-client` (new `goals` and `portfolios` resources, 17 operations)
  and `dispatch-mcp` tools (5 read, 12 write; strict schemas, dry-run/confirm
  for deletes/unlinks, idempotency, version/updated-at preconditions) are
  updated together; dashboards gain `goal` and `portfolio` widget kinds and
  the web app adds lazy-loaded `/goals`, `/portfolios` and `/strategy` pages.
  See `docs/goals-portfolios.md`.
- Workload & capacity planning (E20/EAB-100, migration `0026`): per-assignee
  workload reports for a project or workspace in calendar week/month buckets
  from open tasks with due dates and estimates (points or hours, configured
  per workspace), with a default weekly capacity and per-user overrides,
  prorated bucket capacity, over-capacity highlighting, bounded task lists,
  filters (projects, statuses, assignees, priority, subtasks, unassigned,
  dates, timezone) and the version-checked task PATCH for drag/keyboard
  reassignment. Adds workspace admin settings/capacity endpoints, extends the
  dashboard `workload` widget with capacity/over-capacity fields, a new
  `workload` Python client resource, MCP read/write tools (capacity clear
  uses dry-run/plan-token/confirm), and the lazy-loaded web workload page
  (`/workload`, `/projects/:id/workload`) with capacity editing and
  accessible reassign dialogs. See `docs/workload.md`.
- Dashboards and reporting (E16/EAB-96, migration `0018`): workspace-scoped saved dashboards with an extensible widget model (`count` by status/assignee/priority/custom field, `completion` over time, `overdue`/`upcoming` with a bounded task list, `workload` by assignee from open tasks, due dates and estimates), validated filters (project(s), status(es), assignee(s), priority, due/completion date range, subtasks, IANA timezone) and private/project/workspace sharing with per-user defaults. Every aggregate runs under the project-private visibility scope, so cross-project dashboards only include projects the caller can see; soft-deleted tasks never count. The API, OpenAPI/TypeScript types, `dispatch-client` (new `dashboards` resource) and `dispatch-mcp` tools (read data, CRUD, widgets, CSV with the usual dry-run/confirm/idempotency hardening) are updated together, and the web app adds lazy-loaded dashboard pages (workspace index, saved dashboard with filter form and accessible table/bar widgets, built-in project dashboard) with CSV downloads. See `docs/dashboards.md` for the widget config, aggregate semantics and the query budget (one scope resolution plus at most four statements per widget).
- Automation rules engine (E11/EAB-91, migration `0019`): project- or
  workspace-scoped rules with task/comment/due/scheduled triggers, AND/OR
  conditions over task fields and custom fields, and ordered actions (assign,
  status, priority, dates, tags, watcher, comment, notify, create task/subtask,
  webhook, board, custom field). Runs execute as durable scheduler jobs with
  retry/dead-letter reconciliation, per-action results, duration, effective
  actor and a run log; operations are depth-capped and deduplicated against
  loops and storms, time scans page without starvation, and actions reuse the
  task transition owner (dependency policy, unblock notices, recurrence) under
  a row lock. Management is admin-scoped with live-reference validation and
  project/workspace/global caps; the API, OpenAPI/TypeScript types, Python
  client, `dispatch-mcp` tools and the web builder/run-log page ship together.
- Project overview and status updates (E18/EAB-98, migration `0021`): a
  project Overview tab with a Lexical brief (server-derived text), key facts,
  ordered resource links (absolute http(s) URLs only, reorder/delete) and a
  members/roles summary; status updates with a state vocabulary
  (on_track/at_risk/off_track/on_hold/complete), rich-text body, author
  timestamps, version-checked edits, delete rules and a discussion that reuses
  the EAB-85 comment table through a nullable `status_update_id` target
  (mentions write EAB-86 notifications). The project header shows a health chip
  from the latest update. Activity verbs map to `project.updated` /
  `project.status_updated` webhook events; a new `project_update`
  notification type is delivered to project members. API, OpenAPI/TypeScript
  types, Python client, `dispatch-mcp` tools and golden snapshots are updated
  together; invisible projects stay 404 and viewers stay read-only.

- Security hardening: TOTP MFA, self-service reset wiring and the security
  audit log (E24/EAB-104, migration `0022`). Users enroll at
  `/settings/security` with an authenticator app, confirm a code and receive
  ten single-use recovery codes (hashed; regenerable). The TOTP secret is
  Fernet-encrypted with `DISPATCH_SETTINGS_KEY`, the accepted time step is
  persisted (replay protection) and a pending login may only reach the
  challenge endpoints until the second factor succeeds. Admins set
  `mfa_enforcement` (off/admins/all) and `mfa_grace_days`; after the grace
  window an unenrolled session is restricted to MFA setup. OIDC logins get
  the same handoff. `/settings/security` also lists/revokes sessions (one,
  others, all; admins can act on any user) and offers an admin MFA reset.
  A dedicated `security_event` audit log (separate from activity) records
  auth/MFA/reset/session/token/settings/admin events with redacted details;
  `/security-audit` filters and paginates it and exports bounded CSV/NDJSON,
  retained by `security_retention_days`. MFA/session/audit routes are
  session-only, so the token client and MCP expose none of them. SCIM and
  per-project token scopes are documented as deferred. See
  `docs/security.md`.
- Project and task templates (E13/EAB-93, migration `0012`): a
  workspace-scoped project-template library that snapshots statuses, boards,
  custom-field definitions/enablement, tasks, subtasks, tags and
  blocks/related relations with dates stored as offsets from the earliest
  source date; instantiation shifts dates from a chosen start date (calendar
  days or business days with `skip_weekends`), allocates a unique project
  slug and key prefix, applies an explicit assignee policy (drop/owner/
  caller/preserve) and is replayable with an `Idempotency-Key`. Task
  templates store default fields, subtasks, custom-field values and tag
  names and are applied through the New task picker or their own instantiate
  endpoint. The API, OpenAPI/TypeScript types, Python client, `dispatch-mcp`
  tools and the web template library/dialogs are updated together. Template
  visibility follows the source project (project-private 404 semantics),
  task-template inputs are validated (duplicate tags, bounded status name,
  non-negative estimate), duplicate status/board names stay distinct, and
  the instantiation ledger participates in the retention sweep.
- Installable PWA and offline write queue (E25/EAB-105): a web app manifest
  with generated 192/512/maskable and iOS icons, theme metadata and an
  app-shell service worker (versioned caches, network-first navigations,
  cache-first hashed assets, allowlisted network-first API GETs with cache
  freshness reporting, offline fallback page). Reads of recently viewed
  projects/tasks/My Tasks/Inbox work from the cache, and task creates,
  comments and versioned field updates made offline are persisted in
  IndexedDB and replayed in order with pending/synced/failed/conflict states,
  idempotency keys for creation, conflict resolution against the latest
  version, cancellation and Background Sync where supported. Web push is
  deferred until E06. See `docs/pwa.md`.
- Saved views, table parity and calendar (E03/EAB-83, migration `0015`):
  the saved-filter endpoints now store full views -- layout (list, board,
  calendar), sort, grouping, visible columns and private/project sharing --
  with per-user default views per project and an optimistic `version`
  counter (stale PATCH is `409 version_conflict`). Project-shared views are
  readable by project members and writable by their owner or a project
  admin. The task list accepts `group_by` (status, assignee, priority, due
  date or a custom field) as a stable ordering contract next to the
  existing filters/sort. The web project page adds list/board/calendar
  switching, a column picker, grouping, saved-view apply/save/default
  controls and a month/week calendar with drag-to-reschedule (version
  checked, conflict-aware) plus a keyboard reschedule dialog and a
  responsive agenda. Existing saved filters are preserved in place:
  `0015` only adds columns with defaults (layout list, sharing private,
  version 1, empty columns), never rewrites criteria and promotes a valid
  legacy `criteria.custom_sort` into the new sort column. OpenAPI,
  TypeScript, `dispatch-client` (new `saved_filters` resource) and
  `dispatch-mcp` (view arguments plus default-view tools) surfaces are
  updated together.
- Timeline/Gantt project view (EAB-95, migration `0017`): the project page
  gains a fourth view (`?view=timeline`) with day/week/month zoom
  (`?zoom=`) and a shared anchor period (`?date=`), the existing filters,
  grouping and saved views. Bars span start/due dates (one-date tasks are
  anchored bars, milestones are markers, undated tasks are listed beside
  the chart); bars drag to move and resize from either edge, milestones move
  their due date, and every write is the version-checked task PATCH with an
  optimistic preview that rolls back on `409 version_conflict` (the page
  refreshes the versions and surfaces the conflict). Enter on a focused bar
  opens a keyboard-accessible date dialog, bars carry screen-reader labels,
  `blocked_by` relations render dependency arrows and an optional critical
  path highlights the longest chain. Under 768px the chart falls back to a
  read-only list, and lanes are windowed vertically for larger projects. Task
  payloads now include the blocking/blocked task ids behind the existing
  counts (additive), and OpenAPI, TypeScript, `dispatch-client` and
  `dispatch-mcp` surfaces are updated together; `0017` (following the `0016`
  notification migration) widens the saved-view layout check constraint to
  admit `timeline`.
- Comment collaboration (E05, migration `0007`): one-level replies,
  resolve/unresolve with actor and timestamp plus a thread filter, emoji
  reactions, `@username` mentions resolved against project/workspace members
  that surface in the in-app inbox (email deferred to E06), per-comment
  attachments in the web UI, edit-history indicators and activity events.
  The API, OpenAPI/TypeScript types, the Python client models and the
  `dispatch-mcp` comment tools (reply, reaction, resolve) are updated
  together.
- Search, filter, sort and pagination parity (EAB-87): task-list
  `priority[]`, inclusive due/start date-range, `created_by`, `watcher`
  and `completed` filters plus a stable server-side
  `sort=field:direction`; advanced search filters with cursor
  pagination; comment and workspace/member/board/status list pagination;
  migration `0008` filter indexes; the web filter bar/sort controls;
  OpenAPI, TypeScript, MCP and `dispatch-client` surfaces regenerated.
- Import/export breadth (EAB-88): CSV import with column mapping, preview and
  row-level error reporting; Asana CSV, Monday CSV/XLSX (standard library),
  Trello JSON and Jira CSV importers on the same atomic archive pipeline;
  streaming workspace/instance NDJSON export with tasks, comments, attachment
  metadata and activity; MCP `import_tasks` and `export_workspace` tools; see
  `docs/import-export.md` for the fidelity table.
- Multiple assignees (E17, migration `0014`): a `task_assignee` join table
  backfilled from `assignee_id` with one primary marker per task;
  `assignee_id`/`assignee` stay the primary assignee for backward compatibility
  while `assignees[]` returns the full set; PATCH set semantics plus
  add/remove/make-primary endpoints; assignee filters, search and My Tasks
  match co-assignees; the inbox and activity log follow co-assignee changes;
  duplicate and the JSON project archive carry the set; the web task detail
  gains a multi-assignee editor with a primary marker and the board/list show
  avatar stacks; MCP tools and the OpenAPI/TypeScript/Python client surfaces
  are updated together.
- Custom fields (E02): workspace-level typed field definitions (text, number,
  date, single/multi-select, checkbox) with per-project enablement,
  required/default settings and a runtime-configurable per-project cap
  (default 100); typed task values validated on write and stored with indexed
  projection columns; task-list filtering and sorting by field; migration
  `0009` backfills existing `Task.custom_fields` JSONB with a documented
  mapping while keeping the legacy column; web management/editors/list
  columns; MCP tools and OpenAPI/TypeScript types.
- Scheduler, recurring tasks and reminders (E09, migration `0010`): an
  advisory-lock-led in-process scheduler with graceful shutdown, a durable
  `scheduler_job` queue with retry/backoff and dead-letter tracking,
  due-soon/overdue reminder jobs delivered through the existing inbox,
  timezone-aware daily/weekly/monthly/yearly (RRULE-subset) recurrence that
  materialises exactly one successor on completion, per-task reminder
  overrides, recurrence and scheduler APIs, the `/scheduler` admin page,
  MCP recurrence tools and OpenAPI/TypeScript types.
- Outbound webhooks (migration `0011`, `webhook_subscription` +
  `webhook_delivery`): project-scoped subscriptions with encrypted HMAC
  secrets, an event outbox fed from the committed activity bus, a
  Postgres-advisory-lock dispatcher with exponential-backoff retries,
  dead-lettering, a delivery log with replay/test actions, SSRF protection
  (private targets denied unless explicitly allowlisted), signed requests,
  project-admin API + web management UI, and MCP tools.
- Webhook delivery retention in the existing sweep: finished deliveries age out after 30 days and are capped at 1000 per subscription (`retention_webhook_delivery_days` / `retention_webhook_delivery_max_per_subscription`; pending outbox rows are never pruned).
- Dependencies and milestones (E14/E94, migration `0013`): finish-to-start
  `blocks` dependencies on the existing task relations, derived
  `is_blocked`/`blocked_by_count`/`blocks_count` on every task payload, cycle
  prevention (409 `dependency_cycle`), a per-project blocked-transition policy
  (`off`/`warn`/`block`, default `warn`) enforced server-side when a task
  enters an in-progress status with an explicit `acknowledge_blockers`
  override for `warn`, and `task.unblocked` activity (visible in the in-app
  inbox) when the last unfinished blocker completes, is removed or is
  deleted. Milestones are a task flag with a required due date, filterable
  and shown on the board/list/detail. Cross-project dependency targets are
  deliberately rejected with the same uniform validation error regardless of
  visibility, preserving the project-private 404 model. API, OpenAPI,
  TypeScript types, `dispatch-client` models, `dispatch-mcp` tools/golden
  surface and the web UI (relation add/remove with a blocked-by direction,
  blocked/milestone badges, milestone filter, policy setting and the
  blocked-start confirmation) are updated together.
- Notification foundation (E06, migration `0016`): SMTP settings with a
  write-only encrypted password, an admin test send and outbox status; a
  durable `email_outbox` drained by the E09 scheduler with
  retry/backoff/dead-letter and versioned templates; per-user in-app/email
  preferences, digest cadence/timezone, project/task mutes and unsubscribe
  tokens; immediate and daily/weekly digest delivery for mentions,
  assignments, comments and due-soon/overdue reminders; inbox
  type/project/task filters and a nav unread badge; hashed, expiring
  password-reset and invitation email tokens (the E24 primitives) with
  minimal endpoints; web preferences, unsubscribe and account pages; MCP
  notification tools and regenerated OpenAPI/TypeScript/client surfaces.
- `dispatch-client` release pipeline: a tag-gated (`dispatch-client-v*`)
  Trusted Publishing workflow to PyPI (OIDC only, `pypi-dispatch-client`
  environment approval, SHA-pinned actions, no API token) plus CI jobs that
  gate `clients/python` and run `dispatch-mcp` against the locally built
  client wheel; `tools/verify.py` mirrors every new step.
- Web task lifecycle and bulk operations (EAB-84): duplicate/delete with
  confirmation, undo toasts (restore a delete or revert field changes),
  multi-select in list and board, and `POST /projects/{project_id}/tasks/bulk`
  (update/move/delete/restore with per-item success/conflict/error results,
  optional per-item `expected_version` and undo descriptors) exposed as the
  `bulk_update_tasks`/`bulk_delete_tasks` MCP tools.
- Optional `Idempotency-Key` on task creation (migration `0006`,
  `task_idempotency`): atomic create + replay with
  `Idempotency-Replayed: true`, 422 key reuse, 409 in-progress and 400
  malformed-key handling, a 7-day retention purge, and OpenAPI/AGENTS
  documentation.
- OIDC single-sign-on pilot (T72): backend configuration and migration `0004`
  with fake-issuer tests, a single-sign-on button on the login page when OIDC
  is enabled, and operator documentation covering enablement, the provisioning
  model, and the operator checklist.
- `dispatch-mcp` MCP server: core modules plus workspace/project/board/status/
  user read tools, task/comment/search/inbox/saved-filter/export read tools,
  and write tools behind the read-only gate, with live integration tests, an
  eval fixture, and gateway-catalog documentation. The image is published to
  GHCR on `mcp/` changes.
- `/metrics` endpoint serving RED and process collectors plus a realtime gauge.
- Structured JSON logging using the shared log vocabulary, with source
  redaction and a scoped bootstrap redaction exemption.
- Generic live backup producer (`pg_dump` plus attachments) with a manifest
  and restore documentation, and symptom-based Prometheus alert rules and
  runbooks for operators.
- Finite 90-day retention sweeps for activity/inbox entries and expired sessions.
- API token rotation reminders with a 90-day age threshold.
- Readiness endpoint, root health-probe aliases, `not_configured` readiness
  state, and JSON 404 responses for probe misses.
- Realtime publishing from comments and attachments, and named storage /
  event-bus selection from settings.
- Web: lazy-loaded Lexical editor with a `vite:preloadError` reload handler and
  an entry-bundle budget; `DataTable` card mode with 44px touch targets and a
  320px Playwright gate; React Hook Form + Zod bridge pilot on the task-detail
  subtask form (lazy-split to keep the entry bundle within budget).
- `CODEOWNERS` file and a pull-request template (Wave 6 governance).
- Alembic expand/contract migration lint, and an import-linter ratchet with
  pruned baselines.
- Instance-admin Settings UI (`/settings`, lazy-loaded route and admin-only
  nav entry) and runtime settings API (`GET/PUT /api/v1/settings`) on
  PostgreSQL `app_settings` / encrypted `app_setting_secret` tables
  (migration `0005`): grouped sections, explicit whole-form Save/Discard
  with dirty badges, accessible error summary + field-keyed inline errors,
  `409` revision-conflict reload prompt, write-only secrets
  (Configured/Replace/Clear; encrypted at rest with bootstrap
  `DISPATCH_SETTINGS_KEY`), one-time legacy runtime env import, and
  `restart_required` post-save banner/badges.
- `dispatch-mcp` project import: the `import_project` write tool uploads an
  exported project as multipart with a dry-run preview by default, and a
  truncated export (`truncated: true`, from the `export_project` row cap) is
  refused instead of importing a partial project.

### Changed

- Bumped `dispatch-mcp` to `0.1.6` (publishes the operation-route table refactor, `quoin-client` adoption via the updated shared client, and refreshed notification-preference/automation golden snapshots) so the immutable GHCR tag gate can publish a fresh image.
- Test database helpers now use exact-pinned `quoin-devtools==0.1.0`:
  `tests/conftest.py` delegates PostgreSQL URL normalization and the
  fail-closed `_test`/`DISPATCH_TEST_ALLOW_DESTRUCTIVE=1` guard to
  `quoin_devtools.pytest_helpers.require_destructive_database_url` (forcing
  the asyncpg driver and keeping credential-safe errors), delegates the
  destructive-name decision to
  `quoin_devtools.testing.ensure_destructive_database_name` after reading the
  live connection's `current_database()`, and builds the per-test
  `_TRUNCATE_SQL` from `Base.metadata.sorted_tables` with
  `quoin_devtools.testing.truncate_sql`. Dispatch keeps its
  `DISPATCH_TEST_DATABASE_URL`/`DISPATCH_TEST_ALLOW_DESTRUCTIVE` env names,
  migrations/session setup, schema reset, settings isolation and all app,
  client, database and authenticated-client fixtures. Scratch-database helpers
  in `tests/test_db_guard.py` and `tests/test_backup.py` use the shared
  `quote_identifier` and guarded URL helper; DB-free adoption/guard tests cover
  normalization, missing/non-PostgreSQL rejection, live-database rejection,
  exact override acknowledgement and connected-database name checks.
- OpenAPI export/check and Python client tooling now use exact-pinned
  `quoin-devtools==0.1.0`: `app/__main__.py` delegates deterministic JSON
  rendering, LF-normalized writes and `export-openapi --check` freshness to
  `quoin_devtools.openapi.export_openapi` (imported lazily so serving
  `python -m app` never needs the dev-only package) while keeping the app
  import and repo-anchored `contracts/openapi-v1.json` path (committed contract
  output is unchanged), and `tests/test_openapi_freshness.py` uses the shared
  render/check helpers. `export-openapi --check` now emits the shared status:
  `wrote ...` on write, `<path> is up to date` on success, and the generic
  stale hint on stderr with exit 1 when stale. `clients/python/scripts/generate_models.py`
  delegates generator invocation, isolated ruff formatting and freshness checks
  to `quoin_devtools.client` (adds `--check` with shared stale/current status;
  generator options and committed `_generated.py` are unchanged), and
  `clients/python/scripts/check_openapi_contract.py` delegates `ContractReport`,
  schema normalization/indexing, ref/path-parameter checks, snapshot operation
  enumeration and generated-model required-field checks while keeping the
  Dispatch registry, `/api/v1` prefix, snapshot path and model policies. Path
  parameters declared at the path-item level are now accepted alongside
  operation-level declarations (shared helper), and failure wording uses the
  shared "contract operation"/"contract schema" phrasing. `clients/python` adds
  the same exact dev pin and lock entry. The dispatch-client wheel checks in CI,
  `tools/verify.py` and `publish-dispatch-client.yml` now run the shared
  `quoin-check-wheel` CLI (wheel and sdist metadata/contents) instead of inline
  `python -c` scans. Android/frontend/Node tooling and the testing guards are
  unchanged in this migration.
- `tools/verify.py` now delegates its generic argv step runner and throwaway
  PostgreSQL test-database context to exact-pinned `quoin-devtools==0.1.0`
  (`quoin_devtools.verify`): `COMMANDS` remains Dispatch's literal table and is
  expanded via `parse_steps`; `_run_step` wraps `run_step` (PATH resolution,
  multi-line stop-at-first-failure, environment propagation and redacted
  env-prefix display); `_postgres_database` wraps `postgres_database` while
  preserving the digest-pinned `compose.yaml` image, `dispatch`/`dispatch_test`
  asyncpg URL, `DISPATCH_TEST_DATABASE_URL` override (validated postgres-only
  through the shared URL parser, with malformed/non-PostgreSQL URLs reported as
  a clean `FAILED:` failure), loud no-Docker failure, `dispatch-test-postgres-*`
  container naming and force-remove cleanup (the container password now reaches
  Docker through the environment rather than argv). Android
  path-filter/SDK/Windows Git Bash handling and the host-specific
  verify/adoption tests stay in Dispatch.
- Structured logging, credential redaction and request-id normalization now
  use exact-pinned `quoin-web[fastapi]==0.1.0` (`app/logging_config.py`,
  `app/log_redaction.py` and new `app/request_id.py` remain thin host
  wrappers). Dispatch keeps its `service`/`version`/field vocabulary, default
  `[REDACTED]` placeholder and exact `LogExemption` for the per-boot
  `dispatch.auth.setup` `setup_token=%s` line: only that token field is
  preserved while trailing message text, arguments, exception/stack text and
  extras stay redacted (previously the bootstrap filter returned before
  redacting extras/exceptions). Shared redaction adds fail-closed quoted
  JSON/Python-dict key handling, whole-line header values (including
  `Authorization`/`Cookie` plus `Proxy-Authorization`/`Set-Cookie`/
  `X-API-Key`/`X-Auth-Token`), Digest/Negotiate/NTLM auth lines, `private_key`
  and whole-key `session`/`csrf` coverage (their value forms were already
  redacted), broader hyphen/underscore key matching, and redaction of unknown
  non-JSON extra values instead of passing them to `str`; key/value
  replacements now preserve the original separator (`api_key: abc` ->
  `api_key: [REDACTED]` instead of normalizing to `=`). Dispatch's host
  `RedactionPolicy` subclass pre-applies sensitive-key-scoped legacy
  boundaries that the shared 0.1.0 defaults would narrow, through the public
  `redact_text` hook: complete unquoted value redaction to whitespace/`&`
  (including quotes, comma, semicolon and attached suffixes), raw `?`/`#` in
  URL-userinfo passwords, and collapse of placeholder-prefixed values
  (`password=[REDACTED]SECRET`, URL `[REDACTED]?SECRET`) to a single
  placeholder rather than trusting attacker-supplied `[REDACTED]` text. The
  host pre-pass also handles quoted header-style JSON keys (`Authorization`,
  `Cookie`, `Set-Cookie`, `Proxy-Authorization`, `X-API-Key`, `X-Auth-Token`)
  because quoin-web 0.1.0's header rule treats quoted keys as whole-line and
  would drop JSON closing delimiters (this shared-package limitation remains
  for direct raw package use and is mitigated by the Dispatch host policy);
  its value branch is fail-closed for unquoted or quote-suffixed values,
  consuming bracketed/punctuation suffixes through to the JSON object/line
  delimiter while preserving closing braces/brackets and followed valid fields
  (for example `{"Authorization": Bearer abc def}`,
  `{"Authorization": abc,def}` and `{"Authorization": Bearer abc[1]SECRET}`
  become `{"Authorization": [REDACTED]}`, and
  `{"Cookie": a=[1]; b=secret}` becomes `{"Cookie": [REDACTED]}`). Existing
  `[REDACTED]` placeholders
  are masked across the shared pass so record-filter plus formatter
  redaction is idempotent and preserves JSON closing braces/brackets;
  non-sensitive quoted prose keeps its old trailing punctuation. Regression
  and bump-time tests pin these behaviors.
  `configure_logging`/`uvicorn_log_config`
  delegate to the shared installers (uvicorn levels are now numeric ints,
  accepted by `dictConfig`), and handler management uses the shared idempotent
  root handler. Inbound `X-Request-ID` is trimmed first, then validated against
  a bounded ASCII contract (at most 64 chars matching
  `[A-Za-z0-9][A-Za-z0-9._:-]*`, aligned with the `security_event.request_id`
  column): valid ids are echoed trimmed/unchanged in the response header,
  request state, problem+json, logs and audit rows, while missing, malformed
  or overlong ids are replaced with Dispatch's historical 32-character
  lowercase hex server id. Audit provenance routes both request state and its
  raw-header fallback through the same bounded helper. The request-id/logging
  middleware still owns access logging, audit binding and the custom unhandled
  500 handler rather than swapping in `quoin-web`'s ASGI middleware. Error
  handlers/wire contract and OpenAPI are unchanged; adoption/parity tests
  updated.
- Problem/error helpers now use exact-pinned `quoin-web[fastapi]==0.1.0`:
  `FieldError` is the shared dataclass, `AppError` is a thin host subclass of
  `quoin_web.fastapi.AppError` (preserving Dispatch's 400 default,
  code-derived title, list-valued `fields`, and explicit client-safe 5xx
  detail/fields), and `problem_response`, field flattening and HTTP status
  mapping delegate to the shared RFC 9457 helpers. Dispatch keeps its
  `ErrorResponse` OpenAPI model/naming, `application/problem+json` media type,
  request-id carrier (`app.logging_config.request_id_var`), exception headers
  (including `Allow` on 405), safe unhandled 500 body and module boundary.
  FastAPI validation flattening intentionally
  adopts quoin-web's safe policy: only allowlisted static Pydantic messages
  pass (credential-redacted); parsing/custom-validator details become
  `Invalid value`. Non-identifier map-key segments collapse to `<key>`
  (identifier-like keys such as `labels.foo` remain visible), extra keys
  collapse to `<extra>`, and hyphenated schema header aliases (for example
  `Idempotency-Key` and `X-Push-Endpoint`) also collapse to `<key>` in 422
  field paths. Explicit 5xx `AppError` detail/fields remain client-safe as
  before; callers must not put secrets or untrusted detail in them (unhandled
  exceptions keep the fixed safe 500 body). Lockfile regenerated from PyPI;
  adoption tests added.
- Dev/CI tooling now uses `quoin-devtools==0.1.0`: `scripts/migration_lint.py`
  delegates AST rules, waivers, exemption checks and the CLI to
  `quoin_devtools.migration_lint` (Dispatch keeps its repo-anchored path
  config and `alembic/migration_lint_exemptions.toml` registry), and
  `tests/test_ci_parity.py` uses `quoin_devtools.ci_parity` for workflow/step
  parsing and parity comparison while retaining its Android/Windows host
  checks. `tools/verify.py` now uses `quoin_devtools.verify` for its generic
  runner/PostgreSQL context as described above; the workflow/verify command
  lists are unchanged.
- Shared package pins advanced to `quoin-metrics==0.2.0` and
  `quoin-backup==0.2.0`: the HTTP RED middleware now passes Dispatch's bounded
  full-template resolver through the shared `route_resolver` hook (no host
  subclass or `_record_safely` override), and backup run stamps/UTC
  normalization come from `quoin_backup.unique_run_stamp`/`normalize_utc`
  with unchanged manifest-last collision-suffixed set names.
- Android UI/UX redesign (EAB-132): `:core` now carries a Dispatch design
  system (semantic colour roles for status/priority/due/connection on top of a
  complete light/dark/high-contrast M3 scheme with transparent surface tint,
  a 3:1 control border separate from decorative hairlines, the 28/24/20/16/14/12
  type scale with mono reserved for keys/counts, shape/spacing tokens,
  hand-built 24 dp icons and shared primitives). The chip-launcher Home is
  replaced by an adaptive shell (bottom navigation below 840 dp, navigation
  rail from 840 dp) covering Projects, Inbox, Approvals and Settings, with
  Navigation3 route keys and entry-scoped ViewModel retention unchanged.
  Setup gains a guided, secure-entry layout with inline validation, IME
  actions, a tested-identity card and the Android 17 local-network permission
  explanation; Projects, task list, task detail and the new grouped Settings
  screen use hairline rows, status/priority/due chips, skeletons, inline error
  banners and pull-to-refresh that keeps content. Edge-to-edge with
  light/dark system bars and values/values-night window themes; dynamic colour
  stays off to protect the amber identity. Task list debug telemetry moved to
  Devtools, and placeholder screens now read as user-facing "Coming in M1".

- `POST /api/v1/projects/import` accepts optional `source`, `column_map` and
  `project_name` form fields (the default stays the native archive); the import
  report adds `source`/`mapping` and each import message an optional `row`.
- The project CSV export appends an `assignee_username` column (existing
  columns keep their positions) so a CSV re-import can identify the assignee
  when the display name differs from the username.

- HTTP RED instrumentation now comes from `quoin-metrics==0.1.1`:
  the runtime collector bootstrap, the `dispatch_http_requests_total` /
  `dispatch_http_request_duration_seconds` pair (same label names and bucket
  set), the fail-open raw-ASGI middleware loop and the `/metrics` text
  render. Dispatch keeps its registry instance,
  `dispatch_realtime_connections` gauge, full route-template resolver,
  `/metrics` endpoint and auth policy (ADR 0021).
- Request-trust parsing now comes from `quoin-net==0.1.0`: trusted-proxy
  matching, the `X-Forwarded-For` walk (Dispatch keeps its
  poison-the-header rule for any invalid hop), forwarded-scheme resolution
  and WebSocket Origin/Host matching. Dispatch keeps its trust defaults,
  settings storage/refresh and Host/Origin policy, and uvicorn's
  listener-level proxy handling is disabled so the stored `trusted_proxies`
  setting is the only forwarded-header authority (ADR 0019).
- Backup producer now uses `quoin-backup==0.1.0` for shared pg_dump
  discovery/version checks, DSN facts, credential redaction, argv and
  `PGPASSWORD` construction, staged publication and the manifest envelope.
  Dispatch keeps its snapshot orchestration, attachments tarball, settings and
  manifest payload fields; the `separate_custody` envelope field now precedes
  those host payload entries in the JSON object (values unchanged).
- API errors now use the canonical RFC 9457 `application/problem+json`
  envelope (`type`, `title`, `status`, `detail`, `instance`, `code`,
  `request_id`, `errors`) from `app/errors.py`, documented in the OpenAPI
  schema. **Breaking:** the deprecated legacy `message` and `fields`
  members were removed from the wire (field information stays in
  `errors`), `ErrorResponse` no longer exposes them, and the web client
  reads only canonical members. External clients reading
  `message`/`fields` must switch to `detail`/`errors`.
- build(web): bump @jakeperalta7/ui-components to 1.0.3.
- build(web): bump @jakeperalta7/ui-components to 1.0.2; drop Vite tooling
  relative-import workaround.
- Task patch/move now requires the current version and fails closed with
  `409` when it does not match.
- Startup migrations are serialised with an advisory lock; database connection
  pools use explicit budgets with per-role statement timeouts (migration
  engines transmit `statement_timeout=0` explicitly).
- Metrics `method` label is whitelist-based; unknown methods collapse to
  `OTHER`.
- Backend structure: contracted `app.services` layer, schemas relocated below
  `api` and split into a per-domain package, and saved-filters / tasks service
  extractions.
- Web structure and state: ProjectPage filters and view moved to URL search
  params; single-owner query keys for healthz/csrf/task-detail with a
  `check:api` key guard; generated OpenAPI types aliased behind a `check:api`
  gate; ui-components tooling bases and the Vite factory adopted;
  `@jakeperalta7/ui-components@1.0.1` consumed from the public npm registry
  (no install auth) instead of the `web/ui-components` git submodule (the
  `web/icons` submodule stays); realtime cadence centralised with error
  boundaries and a standardised toaster; Dispatch amber accent scale added
  behind a contrast gate.
- CI: version trains aligned, pinned `pip-audit` and job timeouts added, a
  dispatch-mcp CI job gates the release publish, and the dispatch-mcp release
  workflow hardened with attestations and an immutable-tag gate.
- Runtime settings moved from environment variables to the Settings UI:
  OIDC/SSO, trusted proxies, secure cookies, log level, runtime API docs,
  upload size cap, and retention sweeps. `DISPATCH_OIDC_*`,
  `DISPATCH_TRUSTED_PROXIES`, `DISPATCH_COOKIE_SECURE`,
  `DISPATCH_LOG_LEVEL`, `DISPATCH_ENABLE_DOCS`, `DISPATCH_RETENTION_*` and
  `DISPATCH_ATTACHMENT_MAX_BYTES` are no longer live config (one-time
  process-env legacy import only); Compose forwards bootstrap env plus
  optional `DISPATCH_SETTINGS_KEY` only. README/AGENTS/alerting docs updated
  and bootstrap `.env.example` added.

### Fixed
- Android Setup (DSP-6): the token show/hide `IconButton` now has an explicit
  48 dp touch target (was 40 dp), caught by the new Robolectric Compose a11y
  gate.
- MCP M2 review follow-ups (EAB-107): real-client 429 errors now forward
  `retry_after_seconds` into structured wire details; `search` at the
  50-row API cap still adds the pagination `hint`; pagination hints name the
  caller's active `limit`; the read-only guard allows only the explicit
  non-mutating `dry_run_automation_rule` POST while refusing every other
  non-safe request; invalid `DISPATCH_TOOLS` values suggest close matches;
  concise dashboard reads keep `widgets` and `filters`; and the inbox
  unread-count tool is grouped with the `inbox` toolset.
- Dependencies and milestones follow-ups (EAB-94): saved filters accept the
  `is_milestone` criterion the web milestone filter emits; the blocked-start
  dialog resets after an acknowledged retry (a second blocked start is not
  stuck); duplicating a milestone keeps the flag; deleting an already-done
  blocker no longer emits a spurious `task.unblocked` notice; reciprocal
  concurrent `blocks` requests serialise on the task rows instead of both
  committing a live cycle; the cycle walk ignores soft-deleted tasks; and
  project import drops a milestone flag without a due date (with a warning)
  and skips cyclic dependency edges from legacy archives. The default
  `warn` policy means older clients now get a 409 when starting a blocked
  task until they resend `acknowledge_blockers=true`.
- Dependencies and milestones integration (EAB-94): bulk update/move/delete and
  recurrence materialisation now share the same blocked-transition enforcement
  and unblock-notice helpers as single-task writes; per-item bulk results keep
  the off/warn/block policy and `acknowledge_blockers` semantics, and a status
  recategorisation notifies each blocked task once. The migration is `0013`
  after the scheduler, webhook and template revisions.

- Cold offline reopen (EAB-105): the shell resolves the offline queue from the
  stored profile's verified user id (never the shared anonymous namespace) and
  refuses new queued writes until `/auth/me` succeeds again, so an offline
  write can neither be stranded nor replayed under a different account;
  pending writes stay with their owner and replay after that user signs in.

- PWA/offline review follow-ups (EAB-105): only SPA HTML navigations refresh
  the app shell; 409 handling distinguishes `version_conflict` from
  retryable conflicts (backoff instead of a dead end); enqueue/cancel/retry/
  resolve share the cross-tab Web Lock; IndexedDB read errors no longer look
  like an empty queue (and cannot be overwritten by the next persist); API
  cache entries expire after 7 days and the static cache is bounded; PNG
  icons are marked binary in `.gitattributes` so `web/** text eol=lf`
  cannot corrupt them.

- Webhook retention now prunes replay chains bottom-up and never deletes a delivery that still has replay children, so a pending replay is never swept away with its original (the size cap is best-effort for such anchored groups; the age horizon bounds them).
- Webhook retention wedge: replay deliveries now cascade with their original (`replay_of_id ON DELETE CASCADE`) instead of `SET NULL` colliding on the outbox dedupe index, so pruning an original with multiple replays succeeds; a supporting partial index covers the retention age predicate. Outbox inserts use `ON CONFLICT DO NOTHING` (no N+1 pre-check, no whole-batch rollback on a concurrent double publish). Project and workspace deletion remove orphaned webhook subscriptions, and `project.deleted` is no longer advertised as a webhook event (it cannot be delivered).
- Webhook delivery hardening: transient DNS/resolution failures now retry with backoff instead of dead-lettering, HTTP 410 dead-letters the subscription's other pending rows, test/replay refuse a disabled subscription, malformed IPv6 URLs return 422 instead of 500, response bodies are streamed with a 2 KiB cap, sends no longer hold a database transaction or row locks, no-op project/status patches emit no events, deleting a project removes its webhook subscriptions, and the outbox dedupes per activity/subscription.

- Docker frontend build stage now copies `pnpm-workspace.yaml` (rebuild D1).
- OIDC code now lazy-imports `httpx`, so `--no-dev` images boot with OIDC
  disabled (rebuild D2).
- Shipped images now include `httpx` as a runtime dependency so OIDC
  discovery/token calls work in `--no-dev` Docker images (previously
  `502 oidc_discovery_failed` with OIDC enabled).
- Bumped `dispatch-mcp` to `0.1.1` so the immutable GHCR tag gate passes.
- Bumped `dispatch-mcp` to `0.1.2` (canonical RFC 9457 error-envelope alignment, EAB-6) so the immutable GHCR tag gate can publish a fresh image.
- Bumped `dispatch-mcp` to `0.1.3` (EAB-55 project import: `import_project` multipart upload with dry-run preview and truncated-export refusal) so the immutable GHCR tag gate can publish a fresh image.
- Bumped `dispatch-mcp` to `0.1.4` (publishes the MCP surface accumulated since 0.1.3) so the immutable GHCR tag gate can publish a fresh image.
- Bumped `dispatch-mcp` to `0.1.5` (publishes the MCP surface accumulated since 0.1.4 and moves its shared-client pin to `dispatch-client==1.1.0`) so the immutable GHCR tag gate can publish a fresh image.
- Web and build fixes: drag overlay no longer flies back to its origin on drop;
  project-page layout, signal theme, and filter-bar redesign; editor focus-ring
  fixes; shared axe smoke tests for the filter bar and list view; narrow-width
  board/filter-bar stacking with a list fallback notice; restored `web/public/`
  for the Docker build; anchored the root `.gitignore` `lib/` entry and tracked
  `web/src/lib/nextPath.ts`; corrected the inverted `DISPATCH_READ_ONLY` comment
  in the MCP `.env.example`.
- E09 scheduler review follow-ups: the leadership connection no longer idles
  in a transaction (no vacuum-blocking snapshot), reminder scans page past
  already-notified tasks instead of starving, bulk status-category completion
  materialises recurrences through the same ledger, succeeded job history is
  swept, and the recurrence/reminder UI plus MCP clear-field handling were
  hardened.
- EAB-86 notification review follow-ups: digest eligibility is filtered in
  SQL so users past the scan page are no longer starved; task notification
  recipients are re-authorized against live project visibility and queued
  mail is re-checked at send time (mute/unsubscribe/membership removal);
  the scheduler reloads runtime settings every tick; edited-in mentions
  notify; filtered "mark all read" and race-safe mute/unsubscribe writes;
  email links carry tokens in the URL fragment; notification/outbox/token
  rows follow retention; the outbox leases rows instead of holding a lock
  across SMTP I/O.

### Security

- Password-reset and invitation tokens are hashed, expiring and single-use;
  a completed reset revokes every session. MFA adds replay-proof TOTP,
  hashed single-use recovery codes, encrypted secrets at rest, throttled
  challenges, restricted half-authenticated sessions and a redacted,
  admin-only security audit log (E24/EAB-104).
- PWA/offline account isolation (EAB-105 review): the service-worker API
  cache is purged on logout, login and user switch (page-side deletion plus a
  worker message), the in-memory TanStack cache is cleared on auth change,
  and the offline write queue is namespaced per user so one account can never
  read or replay another's queued writes. Cold offline reopen uses a bounded,
  non-secret identity profile that is ignored for 401s and revalidated on
  reconnect.

- `dispatch-mcp` multipart encoding rejects CR, LF or NUL in field names, filenames and content types, and API paths are matched together with their method so a static import route cannot be captured as a path parameter.
- API token creation now rejects naive or past `expires_at` values.
- OIDC client secret is stored encrypted at rest in PostgreSQL and is
  write-only in the admin API/UI (never returned, logged, audited or echoed);
  missing/wrong `DISPATCH_SETTINGS_KEY` fails closed with coded
  `settings_key_missing` errors and disables OIDC rather than downgrading to
  a public client. Admin settings endpoints reject API tokens and
  non-admins and keep CSRF protection; validation errors redact raw settings
  key input.
- Final-review fixwave items addressing ASCII guards, the `azp` guard, unlock
  masking, and the pool floor.
- Auth primitives (constant-time compare, signed CSRF codec, cookie
  attribute args, session-token hashing, setup-token policy) now come from
  the exact-pinned `quoin-auth==0.1.0`; Dispatch keeps its cookie
  names/flags, per-process CSRF secret, session storage and database setup
  adapter. **Deploy note:** the CSRF MAC format changed, so outstanding
  `dispatch_csrf` tokens are rejected once on upgrade; clients recover by
  fetching a fresh token from `GET /api/v1/auth/csrf` (the existing
  `csrf_invalid` retry path).