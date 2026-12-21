# Time tracking & timesheets (EAB-101 / E21)

Dispatch supports per-task time tracking and weekly timesheets. Every entry
carries a **billable** flag (default true); **rate cards, hourly rates, budgets
and invoicing are deferred** (no money or currency columns exist).

## Data model (migration `0019_time_tracking`, revises `0018`)

- `time_entry` -- one user's time on one task:
  - `work_date` (local calendar date; attributes the entry to an ISO week),
    `description` (optional, max 2000 chars), `billable` (boolean, default
    true), `duration_seconds` (1-86400, max 24h), `started_at`/`ended_at`
    for timer entries and `version` for optimistic concurrency.
  - State invariant (DB CHECK): manual entry = no timestamps + duration;
    running timer = `started_at` set, `ended_at` and `duration_seconds`
    NULL; stopped timer = both timestamps and duration set.
  - One running timer per user is enforced by the partial unique index
    `uq_time_entry_running_user`.
  - Indexed by task, project + work_date, user + work_date and
    workspace + user + work_date.
- `timesheet` -- weekly approval state for one user in one workspace keyed by
  the Monday `week_start` (DB CHECK `EXTRACT(ISODOW FROM week_start) = 1`):
  - `status` in `draft | submitted | approved | rejected`, `submitted_at`,
    `reviewed_by_id` / `reviewed_at` / `review_note`, `version`.
  - A missing row is the API's implicit `draft` (version `0`); the row is
    created on the first submit and kept through withdraw/reject/resubmit.
- `dashboard_widget.kind` gains `time` (the 0019 migration widens the CHECK
  constraint; downgrade deletes time widgets first).

`task_read` payloads gain an additive `time_tracked_seconds` (completed
entries across users, aggregate only). The existing integer `estimate` is
interpreted as **hours** for the comparison (`estimate_seconds = estimate *
3600`); the API and UI show both tracked time and the estimate.

`TimeEntryRead.can_edit` is a server-computed capability flag (owner member+
or effective project admin+), so the web UI never re-derives roles from a
partial member list.

## Authorization & privacy

The usual project-private visibility applies: invisible projects/tasks are
the uniform **404**, visible-but-insufficient role is **403**.

- Every entry lives in a task's project/workspace and is readable only by its
  owner, unless the caller has an effective project **admin+** role
  (`admin_project_id_select` in `app/services/authz.py`: instance admin,
  workspace owner/admin, or project owner/admin).
- Another user's private entry is the **404** on `GET`/`PATCH`/`DELETE`
  (its existence is not an oracle); listing endpoints silently filter to
  entries the caller may read.
- Logging time (manual or timer) requires project **member+**; viewers are
  read-only. Admins+ may edit/delete/stop entries in their visible projects
  for corrections.
- Task totals and `GET /tasks/{id}/time-summary` are aggregates visible to
  project viewers; `my_total_seconds` / `my_entry_count` are the caller's
  portion.
- Timesheets are private to their owner. Workspace members can read only their
  own; workspace **admin+** (and instance admins) can read/review others in
  the workspace, and a non-member sees **404**. A visible non-admin reading
  another user's timesheet gets **403**. **Nobody can review their own
  timesheet** (403 `You cannot review your own timesheet.`).
- Dashboard `time` widgets only aggregate entries the caller may read:
  project admins get team totals; plain members see only their own entries
  even on a workspace-shared dashboard.
- Soft-deleted tasks/projects are treated like every other business read:
  entries of a deleted task or project are hidden from lists, timesheets,
  totals and CSV (the persisted timesheet row stays, but its totals count only
  live entries).
- CSV exports neutralise spreadsheet formula injection (cells starting with
  `= + - @ | %` get a leading quote) and carry a UTF-8 BOM.

## API surface (`/api/v1`, also exposed in OpenAPI / TS / Python client)

| Operation | Path | Notes |
| --- | --- | --- |
| List readable entries | `GET /time-entries` | filters: `task_id`, `project_id`, `user_id`, `from_date`, `to_date`, `running`, `billable`, `limit` (<=500), `offset`; range <=366 days inclusive |
| Get entry | `GET /time-entries/{entry_id}` | owner or project admin+ |
| Log manual entry | `POST /tasks/{task_id}/time-entries` | member+; `work_date`, `duration_seconds` 1-86400, `billable` (default true) |
| Patch entry | `PATCH /time-entries/{entry_id}` | `version` required (409 on stale); running duration not editable |
| Delete entry | `DELETE /time-entries/{entry_id}?version=` | optional version guard; 204 |
| Task entries | `GET /tasks/{task_id}/time-entries` | readable entries for one task |
| Task summary | `GET /tasks/{task_id}/time-summary` | total/my seconds, running flag, estimate seconds |
| Start timer | `POST /tasks/{task_id}/timer/start` | 201; 409 `timer_running` if one is active |
| Current timer | `GET /timer` | `{entry: TimeEntryRead | null}` |
| Stop my timer | `POST /timer/stop` | duration derived from server time; optional `version`, `description` |
| Stop an entry | `POST /time-entries/{entry_id}/stop` | owner or project admin+ |
| Project time CSV | `GET /projects/{project_id}/time-entries/export?format=csv` | readable entries only; range <=366 days and <=10000 rows |
| List timesheets | `GET /workspaces/{workspace_id}/timesheets` | admin+ all, members own; filters `user_id`, `status`, `from_week`, `to_week` (Mondays), `limit`, `offset` |
| Get timesheet | `GET /workspaces/{workspace_id}/timesheets/{user_id}/{week_start}` | Monday required (422 otherwise) |
| Submit | `POST .../timesheets/{user_id}/{week_start}/submit` | owner only; non-empty week; no running timer; locks entries |
| Withdraw | `POST .../withdraw` | owner only; `submitted -> draft`; requires matching version |
| Approve / Reject | `POST .../approve` / `.../reject` | workspace admin+, never own; `version` required; optional `note` |
| Timesheet CSV | `GET .../timesheets/{user_id}/{week_start}/export?format=csv` | owner or workspace admin+ |

### Timer & locking rules

- Starting a timer records `started_at` in UTC; `work_date` defaults to today
  in the caller's notification-preferences IANA timezone (UTC fallback).
- Stopping computes `duration_seconds = max(1, floor(now - started_at))`.
  A timer older than 24 hours returns 422 `duration_too_long` (adjust or
  delete the entry instead of silently clamping) and a server clock before
  `started_at` returns 422 `timer_clock_regression` (the timer keeps running).
- Timer reads/stops are project-visibility scoped: after losing access to the
  timer's project the timer is no longer returned; starting a new visible
  timer closes the invisible one (capped at 24h) so the per-user slot frees up.
- The week lock is a transaction-scoped PostgreSQL advisory lock on
  (user, workspace, week): every entry/timer write and submit/withdraw/review
  takes it before reading timesheet state or entries and re-checks the status
  under it, so a concurrent write can neither slip into a submitted week nor
  evade the running-timer check.
- Concurrent timer stops serialize on the entry row lock: exactly one stop
  succeeds and the other is 409 (`version_conflict` or
  `timer_not_running`), never a lost update.
- A week holds at most 500 entries per user (`week_entry_limit`, 422);
  timesheet detail and CSV are therefore bounded.
- Submitting a week fails with 422 `timesheet_empty` when there are no
  entries, and 409 `timesheet_running_timer` while a timer in that week runs.
- While a week's timesheet is `submitted` or `approved`, creating, patching,
  moving or deleting entries in that week is 409 `timesheet_locked`. Other
  weeks stay editable; `rejected` and `draft` weeks are editable and can be
  resubmitted (requiring the current timesheet version).
- Writing a stale entry/timesheet version is 409 `version_conflict`.

## Dashboard widget

The `time` widget kind groups tracked seconds over completed entries in the
dashboard's project/date/assignee/status/priority scope (`include_subtasks`
applies), using the same `group_by` config: `user` (default) or `project`.
The built-in project dashboard now includes it as its seventh widget. CSV
export renders `Group, Total seconds, Hours, Entries`.

The query stays within the dashboard budget (one statement per time widget).
Task list/board/detail reads add one batched grouped query for
`time_tracked_seconds`.

## Web UI

- **Task detail** (`Time tracking` section): tracked total vs estimate with a
  progress bar, start/stop timer with live elapsed clock, manual entry form
  (date, minutes, note, billable), entries list with billable badges,
  "show more" paging, in-place edit (date/minutes/note/billable) and delete
  behind confirmation (owner member+; admin+ sees all in the visible project;
  running entries can be stopped).
- **`/timesheets`**: URL-driven workspace/week (`?workspace=&week=&page=`),
  week navigation, status badge, submit/withdraw, CSV export, entries grouped
  by day with billable badges and in-place edit, and for workspace admins a
  paginated `Team timesheets` list plus review panel (approve / request
  changes + note). `?user=` selects another user's week.
- **Dashboards**: `Tracked time` widget kind and dialog `Group by` option.

## MCP tools & Python client

`dispatch-mcp` adds 18 tools (8 read, 10 write): `list_time_entries`,
`get_time_entry`, `get_task_time_summary`, `get_running_timer`,
`list_timesheets`, `get_timesheet`, `export_timesheet_csv`,
`export_project_time_csv`, `create_time_entry`, `start_timer`, `stop_timer`,
`stop_time_entry`, `update_time_entry`, `delete_time_entry` (destructive:
`confirm` + dry-run/plan token), `submit_timesheet`, `withdraw_timesheet`,
`approve_timesheet`, `reject_timesheet`. Strict input schemas, honest
annotations, idempotency keys on creates and version/expected_updated_at
concurrency checks are preserved; CSV exports are verbatim (`untrusted=False`)
like other exports. `update_time_entry` takes `clear_description=true` to send
an explicit null description, and `billable` can be set on create, timer
start and update.

`dispatch-client` adds 17 operations (CSV routes stay raw responses like other
exports) and a typed `time_tracking` resource:
`list_entries`, `get_entry`, `create_entry`, `update_entry`, `delete_entry`,
`stop_entry`, `list_task_entries`, `task_summary`, `start_timer`,
`current_timer`, `stop_timer`, `list_timesheets`, `get_timesheet`,
`submit_timesheet`, `withdraw_timesheet`, `approve_timesheet`,
`reject_timesheet`.

## Archives (project JSON / workspace NDJSON)

The project archive format is **1.1.0** (added in EAB-101): each archive
carries a `time_entries` array of completed entries (`task_id`, `user_id`,
`work_date`, `description`, `billable`, `started_at`/`ended_at`,
`duration_seconds`, `version`, timestamps). Imports accept the old 1.0.0
archives unchanged (`time_entries` defaults to []).

- A plain member's project archive includes only their own entries; a project
  admin+ (and the workspace/instance NDJSON export) includes every entry.
  Running timers are ephemeral and never archived.
- Import restores entries onto the remapped tasks and users (user mapping
  follows the archive policy; unresolved users fall back to the importing
  caller with a warning, and each user/week stays under the 500-entry cap).

## Deliberate omissions / limitations

- Rate cards, hourly rates, currency, budgets and invoicing are deferred;
  `billable` is stored and exported but nothing prices it.
- Time entries are **not** written to the task/project `activity_event` log or
  outbound webhooks: project activity is visible to every viewer while time
  entries are private to their owner, so publishing them would leak private
  time detail. This can be revisited with a dedicated admin-only audit feed.
- Timer elapsed time is computed from server timestamps on stop; there is no
  background auto-stop job (a timer older than 24h must be adjusted/deleted).