# Automation rules

Automation rules react to task, comment and schedule events: when a trigger
fires and its conditions match, an ordered list of actions runs asynchronously
through the scheduler. Rules are project-scoped or workspace-wide, validated
against live rows before they can be enabled, capped per scope, and every
firing is recorded in an idempotent run log.

## Data model

- `automation_rule` -- trigger, `trigger_config`, conditions tree, ordered
  actions (all validated JSONB), enabled flag, run-as user, creator/updater,
  optimistic `version` and display `position`. `project_id` NULL means the
  rule applies to every project in the workspace.
- `automation_run` -- execution queue row and audit entry: rule version
  snapshot, trigger/source, activity/task/actor references, chain `depth`,
  unique `dedupe_key`, attempt counter, status, per-action results, duration
  and error.

Runs are executed as ordinary `automation.run` scheduler jobs, so retry,
backoff and dead-letter behaviour are the scheduler's existing ones. The
event collector opens a pending run per matching rule and committed activity;
the scheduler claims and executes it.

## Triggers

| Trigger | Fires when |
| --- | --- |
| `task.created` | A task is created. |
| `task.updated` | A field, tag, assignee, watcher, relation or recurrence changes. |
| `task.status_changed` | A task moves to another status. |
| `task.due_soon` | The scheduler scan sees a due date inside `due_within_days`. |
| `task.overdue` | The scheduler scan sees a past due date. |
| `comment.added` | A comment is added. |
| `form.submitted` | Reserved: accepted now, fires when forms emit the event. |
| `scheduled` | Every `interval_minutes` (15-10080), even without a task event. |

## Conditions

Conditions form `{match: all|any, items: [...]}`. Each item is
`{field, op, value, key?}`:

- `status`, `category`, `assignee`, `co_assignee`, `priority`, `tags`,
  `due_date`, `start_date`, `title`, `description`;
- `custom_field` with `key` naming an enabled field.

Operators: `eq`, `ne`, `in`, `not_in`, `contains`, `not_contains`,
`is_empty`, `is_not_empty`, `before`, `after`, `within_days` (validity per
field is checked on save). No conditions means every trigger event matches.

## Actions

`assign` (replace assignees), `add_assignee`, `set_status`,
`set_priority`, `set_due_date`, `set_start_date`, `add_tags`,
`remove_tags`, `add_watcher`, `add_comment`, `notify`, `create_task`
(optionally a subtask), `call_webhook`, `set_board`, `set_custom_field`.

Actions run in order in one transaction, through the task engine's own
flush-level helpers, so status transitions keep the completed-at invariant
and task creation keeps numbering, positions and notifications. A failed
action stops the run and is recorded with its error; skipped actions (for
example a status that belongs to another project) are recorded too. Status
changes respect the project's status set and go through the same transition
owner as a user move: dependency policy (off/warn/block, with an explicit
`acknowledge_blockers`), unblock notices and recurrence materialisation all
apply. Assignees, watchers, tags, boards and webhooks are re-validated against
the concrete task's project at run time.

Triggers, condition fields, operators and actions are first-party registry
specs in `app/services/automation_registry.py`: each spec carries its display
metadata plus its validation, match or apply handler (validation handlers in
`app/services/automation_validation.py`, matchers in
`app/services/automation_conditions.py`, action execution in
`app/services/automation_actions.py`). Registration rejects duplicates and the
registries freeze after built-in registration (test helpers thaw temporarily);
validation, the catalog endpoint and execution resolve specs by key instead of
parallel if/elif chains. `automation_catalog()` includes both the legacy string
lists and the structured `trigger_specs`/`condition_specs`/`operator_specs`/
`action_specs` metadata. The frontend options are generated from the same specs
by `uv run python tools/generate_ui_metadata.py` (the committed
`web/src/features/automation-metadata.generated.ts` freshness is tested).

## Permissions and actor

Managing rules requires `admin` on the owning project or workspace
(invisible resources are 404, insufficient roles 403). A rule runs as its
`run_as_user_id`, falling back to its creator. If neither currently holds
`member` access to the task's project (or workspace, for task-less runs),
the run is marked `skipped` with a "no eligible actor" error and performs
zero actions: there is no fallback to system authority. The effective actor
is stored in `automation_run.actor_id` and on the activity rows the actions
write; it is NULL only when no actor was eligible and nothing ran. Manual runs
also execute as that resolved actor, not as the requester.

## Caps, retention and loop prevention

- 50 rules per project, 200 workspace-wide rules per workspace, 1000 per
  deployment.
- One rule may enqueue at most 100 runs per minute (storm guard).
- Chain depth is capped at 3: activities written by a run carry depth + 1 and
  the collector drops deeper events. The unique `dedupe_key` makes replayed
  events and repeated scans no-ops.
- Time-based scans page over untriggered (task, rule) pairs with an SQL
  anti-join on the dedupe key, so the 500-row page boundary is a work bound,
  not a starvation window: every eligible row is reached exactly once.
- A scheduler job that exhausts its attempts is reconciled back to its run as
  `dead_letter` (with the job error), and an admin can retry a failed,
  dead-lettered or stuck-pending run from the run log.
- Run-log rows follow the activity retention horizon plus a per-rule cap of
  5000 finished runs; pending/running rows are never pruned.
- Automation activity is published on the serving app's event bus after
  commit, so WebSocket clients and webhook subscriptions see rule firings and
  the task/comment events rules produce.

## API, MCP and UI

`trigger_config`: `interval_minutes` for `scheduled` (project-scoped rules
only: a task-less run has no project for actions), `due_within_days` for
`task.due_soon`.

REST under `/api/v1`: project rule CRUD at
`/projects/{project_id}/automation-rules`, workspace rules at
`/workspaces/{workspace_id}/automation-rules`, plus
`/automation-catalog`, `/automation-rules/{rule_id}/run`,
`.../dry-run`, `.../runs` and `.../runs/{run_id}/retry`.

The web page lives at `/projects/{projectId}/automations`: rule list,
builder with trigger/conditions/actions and reordering, enable/pause,
duplicate, delete, dry-run scoring and the run-log viewer with per-action
results. The MCP server exposes matching tools with honest annotations;
rule deletion is destructive and takes the shared dry-run/confirm/plan-token
gate. The Python client exposes them through `client.automations`.

## Limitations

- `form.submitted` waits for a forms feature.
- Workspace-wide rules are managed at the workspace API/MCP surface; the
  project page lists them read-only.
- Notifications written by rules are durable in-app records; email follows
  the recipient's existing notification preferences and digest cadence.
