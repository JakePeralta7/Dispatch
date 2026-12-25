# Dashboards and reporting

Saved, workspace-scoped reports over Dispatch tasks. A dashboard stores a
filter scope and an ordered list of widgets; the server evaluates each widget
with SQL aggregates under the normal project-private visibility rules.

## Model

| Table | Purpose |
| --- | --- |
| `dashboard` | Owner, workspace, optional project sharing scope, sharing (`private`/`project`/`workspace`), validated filters (JSONB), optimistic `version`. |
| `dashboard_widget` | Ordered widget rows: `kind` (CHECK-constrained), `title`, one JSONB `config`, `position_key`, `version`. |
| `dashboard_default` | One default dashboard per (user, workspace); an overlay, never stored on the dashboard row. |

Widget kinds and their config keys (validated in
`app/services/dashboards.py`; defaults are filled server-side):

| Kind | Config keys | Result |
| --- | --- | --- |
| `count` | `group_by`: `status`/`assignee`/`priority`/`custom_field`, `field_id` (custom field only) | `total` and `buckets` |
| `completion` | `interval`: `day`/`week`/`month`, `window_days` (1-365, default 30) | `total` and zero-filled `completion` points |
| `overdue` | `mode`: `overdue`/`upcoming`, `horizon_days`, `limit` | `overdue` counts plus a bounded task list |
| `workload` | `include_estimate` (default true) | `workload` rows per assignee; with false the estimate sum is not computed (`estimate_total` is null). Rows also carry `weekly_capacity`, `capacity_total` and `over_capacity` from the workspace capacity settings (see `docs/workload.md`). |
| `goal` | `goal_id` (same workspace, EAB-102) | `goal` summary and `total` = progress percentage |
| `portfolio` | `portfolio_id` (same workspace, EAB-102) | `portfolio` summary and `total` = completion percentage |

Widget kinds are first-party specs in
`app/services/dashboard_widget_registry.py` (registered from
`app/services/dashboards.py`): each `DashboardWidgetSpec` carries its label,
config fields/defaults, config validator, live-row reference validator,
compute handler, default title and CSV renderer. Validation, widget data and
CSV export dispatch by registry lookup; duplicate registration is rejected and
the registry freezes after built-in registration (test helpers thaw temporarily).
Adding a kind means adding its spec, extending `DashboardWidgetKind` and the
web result renderer, regenerating the frontend metadata with
`uv run python tools/generate_ui_metadata.py`, and updating this table. The
storage is one JSONB column and one CHECK value, so no migration is needed.

## Filters

`DashboardFilters` (stored per dashboard):

- `project_ids` - empty means every project of the dashboard's workspace
  the caller can see. Explicit ids are validated on write and always
  intersected with the caller's visible projects on read, so a membership
  change can never leak another project's data.
- `status_ids`, `assignee_ids`, `priority` - task filters. Assignee
  matching is any-assignee (primary or co-assignee).
- `date_from`/`date_to` - inclusive. For count, overdue and workload widgets the
  range bounds the task due date; for completion it bounds `completed_at`.
- `include_subtasks` - subtasks are excluded by default (same as board/list).
- `timezone` - IANA name (validated with `zoneinfo`) used for "today" in
  overdue/upcoming and for completion buckets (`date_trunc` after
  `timezone(tz, completed_at)`).

## Aggregate semantics

- Soft-deleted tasks are never counted (`task.deleted_at IS NULL`).
- Count by assignee: a task with several assignees counts once per person;
  the widget `total` is distinct tasks, so buckets can sum above it. Tasks
  with no assignee rows form the "Unassigned" bucket.
- Count by custom field: multi-select tasks count once per selected option;
  scalar fields group by their typed projection; "No value" is the remainder
  of tasks without a stored value.
- Completion: completed tasks grouped by local interval bucket, zero-filled
  across the range (the most recent 400 buckets when a range is longer).
- Overdue/upcoming: open tasks (no `completed_at`) with a due date before
  today / between today and the horizon in the filter timezone.
- Workload: open tasks per assignee, with the estimate summed per person
  (a shared task credits each assignee), overdue count and the earliest due
  date. The unassigned row is separate. The estimate is the task's own
  integer field, whatever unit the team uses it for (points or hours): the
  widget never invents a unit. `include_estimate=false` reports counts,
  overdue and next due only, and the estimate column is omitted from the UI.
- Workload capacity fields (E20): `weekly_capacity` is the effective weekly
  capacity (workspace default or per-user override), `capacity_total` prorates
  it over the dashboard's pinned date range in calendar days (minimum 1; null
  without both bounds, since the estimate then covers the whole open backlog)
  and `over_capacity` is true when estimates are enabled, capacity exists and
  `estimate_total > capacity_total`. Unassigned rows have null capacity and
  are never flagged. The workload CSV carries `Capacity total` and
  `Over capacity` columns. The dedicated report, settings and capacity
  management live in `docs/workload.md`.

## Sharing and authorization

Private dashboards are owner-only (everyone else gets the uniform 404).
Project-shared dashboards require `project_id` and are readable by that
project's members; workspace-shared ones are readable by every member of the
owning workspace. Owners can always write; project or workspace admins can
edit shared ones, other readers get 403. Invisible resources are 404, never
403, and a filter naming an invisible project is the same 422 as a missing
one.

## Performance and query budget

Contract (enforced by `tests/test_dashboards.py`):

- one scope resolution (workspace role plus visible project ids) per data
  request;
- at most four SELECT statements per widget (counts, label lookups, the
  bounded overdue list and its assignee names);
- the query-budget test asserts `<= 5 + 4 x widgets` statements for a
  seven-widget dashboard.

Indexes: the existing project/status/priority/due-date indexes plus
`ix_task_project_completed_at` (partial, `completed_at IS NOT NULL`) for
completion reports, `ix_task_assignee_user_task` for workload, and the
custom-field projection indexes.

Target p95 for a dashboard data request with six widgets is 250 ms at 10k
tasks on the reference PostgreSQL 19 deployment. The performance test seeds
1200 tasks and asserts a deliberately loose 2 s bound so CI catches an
accidental N+1 or full-table blow-up without being flaky.

## CSV export

`GET /dashboards/{id}/export?format=csv` and
`GET /dashboards/{id}/widgets/{widget_id}/export?format=csv` return
`text/csv` with a `Content-Disposition` filename and a UTF-8 BOM. Cells are
formula-neutralised like the project export (OWASP). Sections per widget:
breakdowns `Group,Count`; completion `Period,Completed`; overdue a summary
then task rows; workload `Assignee,Open tasks,Estimate total,Overdue tasks,Next due date`.
The dashboard export joins sections with `# <widget title>` headers.

## API surface

`GET /projects/{project_id}/dashboard` (built-in six-widget report),
`GET /projects/{project_id}/dashboard/export` (its CSV),
`GET/POST /workspaces/{workspace_id}/dashboards`,
`GET/PATCH/DELETE /dashboards/{id}`,
`PUT/DELETE /dashboards/{id}/default`,
`GET /dashboards/{id}/data`,
`GET /dashboards/{id}/export`,
`POST /dashboards/{id}/widgets`,
`PATCH/DELETE /dashboards/{id}/widgets/{widget_id}`,
`GET /dashboards/{id}/widgets/{widget_id}/data` and
`GET /dashboards/{id}/widgets/{widget_id}/export`.
## Authoring and sharing decisions

- Saved dashboards are workspace-level: creating one requires workspace
  membership (viewer or higher). Project-only members (a project role without
  a workspace role) can read project-shared dashboards and the built-in
  project dashboard, but cannot create saved dashboards or list the workspace
  index. Sharing a dashboard to a project makes it readable by that
  project's members, workspace membership or not.
- PATCH accepts an optional `version`; when sent it must match or the write
  is a 409. Every first-party surface (web dialogs and filter form, MCP update
  tools) sends it.
- Changing sharing or the project scope clears every other user's default
  row for that dashboard: a narrowed scope could otherwise leave a default
  the user can neither see nor clear. The owner's default is kept.
- The list endpoint's `can_write` is conservative (owner or workspace admin);
  the detail endpoint is authoritative and also resolves project-admin rights.

## Accepted limitations

- Multi-assignee tasks count once per person in assignee/workload widgets, so
  bucket sums exceed distinct-task totals and estimate totals are per person.
- Completion buckets are capped at the most recent 400 for very long ranges.
- Named timezones need the server's IANA tz database (the standard
  PostgreSQL images ship it); without it the query fails rather than
  silently using UTC.
- The project dashboard is ephemeral (not savable) and always uses UTC; a
  saved dashboard can carry any validated timezone.
- MCP `export_dashboard_csv` returns the CSV verbatim (`untrusted=False`
  like `export_project`) because fencing would break the data export; the
  CSV is still untrusted user-authored content.