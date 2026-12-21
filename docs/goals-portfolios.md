# Goals, OKRs and portfolios

The strategy layer (E22 / EAB-102, migration `0019_goals_portfolios`) adds
workspace-scoped objectives/key results and project portfolios on top of the
existing projects, tasks and dashboards. Nothing is written to sibling
projects: links are read-only references and every rollup is computed on read
under the caller's project-private visibility.

## Model

| Table | Purpose |
| --- | --- |
| `goal` | Workspace objective or key result: title, description, owner, status, progress mode, manual progress (0-100), optional parent objective, optimistic `version`. |
| `goal_project` | Many-to-many goal/project links (max 50 per goal). |
| `goal_task` | Many-to-many goal/task links (max 200 per goal; soft-deleted tasks are ignored). |
| `portfolio` | Workspace portfolio: name, description, owner, optimistic `version`. |
| `portfolio_project` | Many-to-many portfolio/project links (max 100 per portfolio). |

The only change to an existing table widens `dashboard_widget.kind` to admit
`goal` and `portfolio` widgets (their config remains JSONB validated by the
service). The migration is safe to downgrade: strategy widgets are removed
before the CHECK is narrowed.

## Goals and key results

- `kind` is `objective` or `key_result`. A key result may point at one
  objective in the same workspace (`parent_goal_id`); objectives cannot have a
  parent. Deleting an objective leaves its key results in place with no
  parent. An objective that has key results cannot be flipped to a key result.
- `status` is `not_started`, `on_track`, `at_risk`, `off_track`,
  `completed` or `cancelled`.
- `progress_mode` chooses where progress comes from:
  - `manual` - stored `progress` 0-100 (the only mode that accepts a manual
    `progress` write; switching modes keeps the stored manual value for later
    but reports the rollup while another mode is selected);
  - `projects` - completed live tasks across visible linked projects divided by
    all live tasks in those projects;
  - `tasks` - completed visible linked tasks divided by all visible linked
    tasks.
  Percentages are rounded to the nearest integer (0 when the denominator is 0).
  Responses carry `progress_total` and `progress_completed` (0 for manual
  goals) plus linked project/task counts.
- Progress is computed over **caller-visible** links only. If a goal links a
  project the caller cannot see, that project (and its tasks) is omitted from
  the response and from the progress math; no hidden project name, id or
  count leaks. Writers can only link projects/tasks they can access with the
  project `member` role or higher in the same workspace.

## Portfolios and health

A portfolio groups visible projects. Each project row reports its task counts,
completion percentage and health; the portfolio reports the aggregate:

- `no_tasks` when a project has no live tasks (portfolio: no tasks across its
  projects);
- `on_track` when there are no overdue open tasks;
- `at_risk` when overdue open tasks are less than 25% of open tasks and no
  project is off track;
- `off_track` when any project is off track or overdue open tasks are at
  least 25% of open tasks;
- `no_projects` (portfolio only) when no linked project is visible.

A task is completed when `completed_at` is set and overdue when it is open
with a due date before today (UTC). Soft-deleted tasks never count. Hidden
projects are omitted from both the project list and the aggregate.

## Permissions and concurrency

- Goals/portfolios are workspace resources: any workspace member
  (viewer+) can read and list them; non-members get the same 404 as a missing
  id. Strategy map follows the same workspace rule.
- Creating (and seeding links) requires workspace `member` or higher.
  Updating/deleting/linking requires the owner or a workspace admin+ (and
  workspace member+; workspace viewers are read-only). Owners must be active
  workspace members with at least the `member` role.
- `PATCH` accepts an optional `version`; a stale value is a 409
  `version_conflict`. Any actual change (including project/task link
  additions/removals) bumps `version`, so a stale edit conflicts rather than
  clobbering a concurrent link change. Idempotent re-links/removals do not
  bump it. Every write path locks the goal/portfolio row (`SELECT ... FOR
  UPDATE` with a fresh re-read) before version, link-cap and idempotency
  checks, so concurrent PATCHes and link/unlink calls serialize.
- Link routes:
  - `PUT/DELETE /goals/{goal_id}/projects/{project_id}`
  - `PUT/DELETE /goals/{goal_id}/tasks/{task_id}`
  - `PUT/DELETE /portfolios/{portfolio_id}/projects/{project_id}`
  Invisible or other-workspace projects/tasks return the same 404 as a
  missing id; visible-but-insufficient project roles return 403.

## API surface

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/workspaces/{workspace_id}/goals` | List goal summaries (filters: `kind`, `status`, `owner_id`, `parent_goal_id`). |
| POST | `/workspaces/{workspace_id}/goals` | Create a goal (optional `project_ids`/`task_ids` seeding). |
| GET | `/goals/{goal_id}` | Goal detail with visible linked projects/tasks. |
| PATCH | `/goals/{goal_id}` | Update a goal; stale `version` is 409. |
| DELETE | `/goals/{goal_id}` | Delete a goal and its links. |
| PUT/DELETE | `/goals/{goal_id}/projects/{project_id}` | Idempotent link/unlink. |
| PUT/DELETE | `/goals/{goal_id}/tasks/{task_id}` | Idempotent link/unlink. |
| GET | `/workspaces/{workspace_id}/strategy-map` | Goal summaries + portfolio health summaries. |
| GET/POST | `/workspaces/{workspace_id}/portfolios` | List summaries / create a portfolio. |
| GET/PATCH/DELETE | `/portfolios/{portfolio_id}` | Portfolio detail / update / delete. |
| PUT/DELETE | `/portfolios/{portfolio_id}/projects/{project_id}` | Idempotent link/unlink. |

The same routes are exposed through `dispatch-client` (`goals` and
`portfolios` resources, 17 operations) and `dispatch-mcp` (5 read and 12
write tools, strict schemas, dry-run/plan tokens for deletes and unlinks,
idempotency on creates, expected-version and expected-updated-at checks).

## Dashboard integration

Saved dashboards support two additional widget kinds:

| Kind | Config | Result |
| --- | --- | --- |
| `goal` | `goal_id` (same workspace) | `goal` summary and `total` = goal progress percentage. |
| `portfolio` | `portfolio_id` (same workspace) | `portfolio` summary and `total` = completion percentage. |

Both are evaluated against the caller's visibility (hidden projects are
omitted) **and the dashboard's filter scope**: the resolved project selection
(including its visibility intersection) restricts which linked projects and
tasks participate, and the task filters (status, assignee, priority, date
range, include-subtasks) are applied when recomputing the goal/portfolio
rollup (the date range bounds task due dates for these widgets, same as
count/overdue/workload). The web widget dialog fetches goals/portfolios only
for the selected kind and marks a deleted target as unavailable instead of
submitting its stale id. Goal/portfolio mutations invalidate cached dashboard
data.

Both are included in dashboard CSV exports and rendered in the web widget
grid. Config targets from another workspace, missing ids or a caller who is
not a workspace member (even a project-scoped dashboard admin) are 422 on
write; if a target disappears later the widget renders an "unavailable"
status instead of failing the whole dashboard.

## Web UI and strategy map

The SPA adds lazy-loaded routes:

- `/goals` - workspace selector, kind/status filters, objectives with nested
  key results, create/edit dialog, manual/rollup progress controls and a
  detail panel to link/unlink visible projects and tasks.
- `/portfolios` - workspace selector, portfolio cards with health/completion
  meters, create/edit dialog, per-project health rows and link/unlink.
- `/strategy` - reads `/strategy-map` and lays out objectives -> key results
  with progress meters plus portfolio health cards, linking to the two
  management pages.

The UI is fully responsive (single-column stacks under 1024px) and keyboard
accessible; every interactive control is a labelled button/select/field.

## Accepted limitations

- Rollups only count live tasks and UTC "today"; there is no per-goal timezone
  or working-calendar concept.
- Projects/tasks are capped per goal/portfolio (50/200/100) and list endpoints
  return the workspace's goals/portfolios without pagination.
- Goal/portfolio changes are workspace-scoped and do not emit project-bound
  webhook events or notifications (webhook subscriptions are project-scoped;
  the strategy layer has no notification trigger requirement).
- Health thresholds are deliberately simple ratios documented above; there is
  no saved health override or history.
- Dashboard widget targets are validated on write but not pinned: a deleted
  goal/portfolio leaves a graceful empty widget until the widget is edited.
- Workspace/instance NDJSON export does not yet stream goals, portfolios or
  their links (dashboard CSV exports do include goal/portfolio widget rows);
  project JSON archives and aggregate rollups remain the read surfaces for
  strategy data.
