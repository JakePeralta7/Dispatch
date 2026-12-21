# Approvals

Task sign-off (EAB-103). An approval request records who must approve a task,
their decisions and the history; it never moves the task between statuses.

## States

| State | Meaning |
| --- | --- |
| `not_required` | No approval row exists (the default, also after a task is created). |
| `pending` | A request is open and at least one approver has not decided. |
| `approved` | The policy was satisfied by approvals. |
| `changes_requested` | An approver asked for changes (terminal until re-requested). |
| `rejected` | An approver rejected (terminal until re-requested). |
| `cancelled` | The requester, task creator or a project admin cancelled it. |

Re-requesting after any terminal state starts a new round: the approver set
and every vote are replaced and the round counter increments.

## Policy

- `any` (default): the first approval decides; a change request or rejection
  is terminal immediately.
- `all`: every approver must approve. A rejection or change request is
  terminal immediately, but a single approval stays `pending`.

## Permissions

- Request: any project member (or a workspace admin / instance admin).
- Decide: a listed approver with member+ access. A project admin+ may decide
  as an override (recorded as `override: true` in the activity).
- Cancel: the requester, the task creator or a project admin+.

Approvers must be active users with member+ access to the project. Invisible
projects are 404 (never 403), consistent with every other Dispatch resource.

## Concurrency and status ownership

Every approval write requires `expected_version` (the task's `version`). A
stale value is a 409 `version_conflict`, and a successful write bumps the
task version, so a concurrent field edit cannot be silently overwritten.
Approval deliberately never writes `status_id` or `completed_at`: the status
transition service remains their single owner.

## Notifications and events

Request and decision events write durable notifications (`approval_requested`,
`approval_decided`) through the EAB-86 pipeline, so in-app/email preferences
and project/task mutes apply. The inbox also includes approval activity for
approvers even when they are not assignee, creator or watcher.

Activity verbs map to webhook events:

| Activity | Webhook event |
| --- | --- |
| `task.approval_requested` | `task.approval_requested` |
| `task.approval_approved` / `changes_requested` / `rejected` | `task.approval_decided` |
| `task.approval_cancelled` | `task.approval_cancelled` |

## API and MCP

REST (all under `/api/v1`):

- `GET /approvals` -- approvals across visible projects. Filters:
  `workspace_id`, `project_id`, `state` (default pending; `all` for every
  stored state), `approver_id` (id or `me`), `limit`, `offset`.
- `GET /tasks/{id}/approval` -- current approval, approver votes, history and
  caller affordances (`can_decide`, `can_cancel`).
- `POST /tasks/{id}/approval/request` -- `approver_ids`, `policy`, `note`,
  `expected_version`.
- `POST /tasks/{id}/approval/decide` -- `decision` (approved /
  changes_requested / rejected), `note`, `expected_version`.
- `POST /tasks/{id}/approval/cancel` -- `note`, `expected_version`.

Task list and board payloads carry a compact summary (`approval_state`,
`approval_pending`, `approval_approver_ids`, `my_approval_decision`) and the
task detail embeds the full approval. The task list accepts
`approval_state` (repeatable) and `approver_id` filters; saved views can
store the same criteria.

MCP tools: `get_task_approval`, `list_approvals`, `request_task_approval`,
`decide_task_approval`, `cancel_task_approval`. The Python client exposes
`tasks.get_approval/request_approval/decide_approval/cancel_approval` and
`tasks.list_approvals`.

## Web UI

- Task detail: an Approval panel with state, policy, approver votes, decision
  buttons, note and history.
- Board/list cards: an approval badge; the project filter bar has approval
  and approver filters.
- `/approvals`: the workspace-wide list with state, project and My Approvals
  filters. It is the full-page surface for what a dashboards widget (EAB-96)
  can later embed by calling `useApprovals` with a small limit -- no separate
  backend endpoint is needed.

## Export/import

The JSON project archive carries an additive `approval` object per task
(state, policy, round, requester/decider ids, note, approver votes). CSV
appends `approval_state` and `approval_approvers` (semicolon-separated
usernames). A native archive import restores the approval when at least one
approver resolves to a target-workspace member; unresolved approvers are
dropped with a warning.

## Deferred

- Proofing annotations (explicitly out of scope for E23).
- Per-approver reminders and escalation. The scheduler could enqueue them
  later from `task_approval.requested_at`; nothing in this schema blocks it.
- Requiring approval before a task may enter a done status: approval is
  informational today and the status transition service stays independent.
