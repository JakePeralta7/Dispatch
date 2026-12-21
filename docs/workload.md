# Workload & capacity planning

Per-assignee workload reports over open tasks with due dates and estimates,
with configurable estimate units, weekly capacities per person and
over-capacity highlighting. The dedicated view/API is workspace- or
project-scoped; the existing dashboard `workload` widget shares the same
capacity source.

## Model

| Table | Purpose |
| --- | --- |
| `workload_setting` | One row per workspace: `estimate_unit` (`points`/`hours`), `default_weekly_capacity` (1-10000, default 40) and optimistic `version`. An absent row means the defaults (`points`, 40, version 1). |
| `workload_capacity` | Optional per-user override keyed by (`workspace_id`, `user_id`): `weekly_capacity` (1-10000) and its own `version`. Deleting the row restores the workspace default. |

Estimates remain the task's unitless integer field; the workspace setting
only labels whether those numbers mean points or hours. No conversion or
currency/billing logic is performed.

Migration `0019_workload_capacity` adds both tables and the partial task index
`ix_task_workspace_due_open` (open, non-deleted tasks by workspace and due
date). No existing data is changed.

## Report geometry

`GET /workspaces/{workspace_id}/workload` and
`GET /projects/{project_id}/workload` accept:

| Parameter | Meaning |
| --- | --- |
| `granularity` | `week` (Monday-Sunday calendar weeks) or `month` (calendar months). |
| `date_from`, `date_to` | Inclusive due-date range (YYYY-MM-DD). Both omitted = the current bucket in the request timezone; one omitted = the natural bucket edge; ranges are capped at 366 days. |
| `project_ids` | Workspace route only: intersect the visible project set (at most 50; invisible/foreign ids are silently dropped, never an oracle). |
| `status_ids`, `assignee_ids` | Filter task statuses or assignees (each at most 200 ids). |
| `priority` | Task priority filter list. |
| `include_subtasks` | Default false (top-level tasks only). |
| `include_unassigned` | Default true; appends an "Unassigned" row when unassigned open tasks exist. |
| `timezone` | IANA name for "today" (overdue) and date boundaries (default UTC). |

Only open tasks (`completed_at IS NULL`), not soft-deleted, with a due date
inside the range count; a task without an estimate still counts as an open
task and contributes 0 to estimate totals. A task with multiple assignees is credited once per
person (the same rule as the dashboard workload widget); the unassigned row
carries capacity 0 and is never flagged over capacity. `status_ids`,
`priority` and `assignee_ids` narrow tasks; when `assignee_ids` is set, only
those assignees appear as rows and unassigned work is excluded.

### Buckets, capacity and over-capacity

Each bucket is a clipped calendar segment (`start`..`end` inclusive) and
reports `capacity`, `estimate_total`, `open_tasks`, `overdue_tasks`,
`over_capacity` and its task list (bounded). Weekly capacity is prorated to
the bucket's day count and rounded, minimum 1:
`max(1, round(weekly_capacity * days / 7))`. A full week therefore equals the
weekly capacity exactly; a 31-day month is about 4.43 weeks. A row aggregates
its buckets (`capacity_total`, `estimate_total`, `over_capacity`).

`over_capacity` is true when `estimate_total > capacity` (equal is not over).
Tasks per bucket per assignee are capped at 100 with `tasks_total` and
`tasks_truncated` telling the client more exist; assignee rows are capped at
200 (`rows_truncated`, totals remain accurate) and ordered over-capacity
first, then estimate desc, tasks desc, display name.

Each task entry carries the id, human key, title, project, status, priority,
due date, estimate, assignment ids and the task `version` — enough for the UI
to perform a version-checked reassignment through the existing
`PATCH /tasks/{id}` endpoint (a stale version is still a 409
`version_conflict`).

## Capacity settings API

- `GET /workspaces/{workspace_id}/workload/settings` — workspace viewer+;
  returns defaults when no row exists yet.
- `PATCH /workspaces/{workspace_id}/workload/settings` — workspace admin+;
  `estimate_unit`, `default_weekly_capacity` and optional `version` (stale is
  409). Changing the default changes effective capacities for everyone
  without an override but leaves override rows untouched.
- `GET /workspaces/{workspace_id}/workload/capacities` — workspace viewer+;
  every active workspace member with effective `weekly_capacity`,
  `override_weekly_capacity`, `is_override`, row `version` (null when no
  override) and `updated_at`.
- `PUT /workspaces/{workspace_id}/workload/capacities/{user_id}` — workspace
  admin+; set/update an override. Omit `version` on create; supplying a
  version for a user with no override is a 409, and a stale version on an
  existing override is a 409. Only workspace members can receive overrides
  (others are a 422 field error).
- `DELETE /workspaces/{workspace_id}/workload/capacities/{user_id}?version=`
  — workspace admin+; idempotent no-op when no override exists, stale
  optional `version` is a 409.

## Authorization

Project-private reads follow the shared model: invisible workspaces,
projects and members are 404; workspace settings/capacity writes require
workspace admin+ and are 403 for viewers/members. Project-only members can
read `GET /projects/{id}/workload` for projects they belong to, cannot read
the workspace workload/settings/capacities endpoints, and see
`can_manage: false` (capacity configuration is workspace-scoped). Every task
query embeds the visible-project subquery, so membership changes can never
leak another project's tasks.

## Dashboard widget

The saved-dashboard `workload` widget (see `docs/dashboards.md`) now also
returns `weekly_capacity`, `capacity_total` and `over_capacity` on each
`WorkloadRow`. Its capacity total is the effective weekly capacity prorated
over the dashboard's pinned date range (or one week when no full range is
pinned), so the same over-capacity highlight works on dashboard widgets. The
workspace estimate unit/settings and widget parameters remain unchanged.

## Web UI & MCP/client

- Web: `/workload` (workspace, optional project filter) and
  `/projects/:projectId/workload` routes, plus a Workload button on the
  project page and Workload nav entry. Filters are URL-derived; workspace
  admins get a capacity settings card and per-row capacity dialog. Over-
  capacity rows/buckets carry warning/danger badges and bars. Task chips drag
  onto assignee rows or open an accessible reassign dialog; both call the
  version-checked task PATCH (replacing the assignee set with the target
  user) and surface conflicts as a toast + refetch.
- Python client: `workload` resource with `workspace`, `project`,
  `get_settings`, `update_settings`, `list_capacities`,
  `set_capacity`, `clear_capacity`.
- MCP: read tools `get_workspace_workload`, `get_project_workload`,
  `get_workload_settings`, `list_workload_capacities`; write tools
  `update_workload_settings`, `set_workload_capacity` (WRITE_SAFE) and
  `clear_workload_capacity` (WRITE_DESTRUCTIVE with `dry_run`/`plan_token`/
  `confirm`).

## Accepted limitations

- Estimates are raw integers in one workspace-wide unit; no per-task unit or
  conversion.
- Capacity is weekly per user per workspace; project-scoped views still use
  workspace capacity settings. A user's capacity is shared across every
  project in the workspace.
- Bucket capacity is prorated by calendar days and rounded (minimum 1); no
  working-day or holiday calendar logic.
- Task lists inside buckets are bounded (100 per assignee per bucket) and
  assignee rows at 200.
- The dedicated report only counts open tasks with due dates; undated open
  work is excluded (same as the dashboard workload widget).
