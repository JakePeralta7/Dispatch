# Project and task templates

Templates make repeatable work one click: a **project template** snapshots a
whole project (structure and tasks) so it can be instantiated as a new project,
and a **task template** stores a reusable task definition (defaults, subtasks,
custom-field values, tags) applied inside an existing project.

Templates are workspace-scoped library rows (`project_template`,
`task_template`, migration `0012`). They are not archives: the project
export/import format (`docs/import-export.md`) is unchanged, and a project
created from a template exports exactly like any other project.

## Saving a project as a template

`POST /api/v1/workspaces/{workspace_id}/project-templates` with
`{project_id, name, description?}`. The caller must be able to see the
project (workspace member and project member+). The snapshot contains:

| Section | Captured |
| --- | --- |
| Statuses | Ref, name, colour, category, WIP limit, default flag and order. |
| Boards | Ref, name, default flag and order. |
| Custom fields | Definition (name, type, description, options), project required/default settings and display order. |
| Tasks | Title, rich-text description, priority, status/board name and ref, estimate, parent (subtask) reference, tags by name (plus their colours), custom-field values by field name, opaque legacy custom-field keys and per-status position. |
| Dates | `start_offset` / `due_offset`: whole days from the earliest source date (the anchor). |
| Relations | Existing `blocks` (stored blocker -> blocked) and `related` links between snapshot tasks. |

Assignees are recorded with the user id and the project role they held.
Watchers, comments, attachments and activity are **not** part of a template.

Limits: 500 tasks, 100 statuses, 100 boards, 100 custom fields, 500 distinct
tags, 5000 relations, 200 project templates per workspace.

## Instantiating a project template

`POST /api/v1/workspaces/{workspace_id}/project-templates/{template_id}/instantiate`
(workspace member+) with:

```json
{
  "name": "Q3 launch",
  "start_date": "2026-07-01",
  "owner_id": 3,
  "skip_weekends": true,
  "assignee_policy": "owner",
  "key_prefix": "Q3L"
}
```

Every option is optional. The result carries the new project, per-entity
counts, non-fatal warnings, a `task_keys` map (snapshot ref -> new key) and
`replayed`.

- **Identity**: the project name defaults to the template name. The slug is
  derived from the name and suffixed (`-2`, `-3`, ...) on collision. The key
  prefix reuses the requested/source prefix when free and otherwise appends
  the shortest free numeric suffix (`DSP2`, ...). Task numbers always start
  from the new project's own sequence, so task keys never collide.
- **Dates**: the anchor is the earliest `start_date`/`due_date` in the source
  project, so offsets are never negative. On instantiation each non-null date
  becomes `base + offset` where `base` is `start_date` (today when omitted).
  `skip_weekends=true` counts Monday-Friday days only in the direction of the
  offset; the base day itself is not counted and a weekend base is skipped.
  Dates are timezone-free `date` values, so DST transitions cannot change a
  result; leap days and month boundaries follow the calendar.
- **Assignees**: `drop` (default) leaves tasks unassigned; `owner` assigns the
  new project owner; `caller` assigns the instantiating user; `preserve`
  keeps the source user only when they can access the new project (project
  role `owner` in the snapshot maps to the new owner under the `owner`
  policy). Unassignable references are dropped with a warning.
- **Owner**: `owner_id` must be an active member of the target workspace
  (422 `invalid_owner` otherwise); it defaults to the caller. The owner gets a
  project `owner` membership; a different caller is added as `admin` so they
  keep access.
- **Fields**: a definition is reused by name when its type matches; a missing
  definition is created in the workspace library, and a mismatched or
  archived one is skipped with a warning. Required flags are applied after
  the tasks exist, so a task that predates a later-required field still
  instantiates.

## Task templates

Library CRUD lives under `/workspaces/{workspace_id}/task-templates`
(reads viewer+, create member+, update/delete admin+). A template stores a
name, optional description, default title, description JSON, priority,
estimate, status name, custom-field values keyed by field name, tag names and
subtask definitions (title, priority, description JSON, estimate).

`POST /api/v1/projects/{project_id}/task-templates/{template_id}/instantiate`
(project member+) creates the task and every subtask. Overrides: `title`,
`status_id`, `board_id`, `assignee_id`, `parent_task_id`, `start_date`,
`due_date`. Without `status_id` the stored status name is matched in the
project, falling back to its default status with a warning. Custom-field
values resolve against fields enabled in that project; unknown or invalid
ones are dropped with a warning. Tag names are matched in the workspace and
created when missing. In the web UI the New task dialog has the template
picker.

## Idempotency

Both instantiate endpoints accept an optional `Idempotency-Key` header
(1-255 characters, 7-day ledger, SHA-256 at rest). The same key and request
body replays the stored response with `Idempotency-Replayed: true` and
`replayed: true` in the body; a different body is 422
`idempotency_key_reused`, an in-flight claim is 409 `idempotency_in_progress`
and a malformed key is 400 `idempotency_key_invalid`. The ledger row and the
created project/task commit in one transaction.

## Permissions

| Action | Minimum role |
| --- | --- |
| List project templates | Workspace viewer; only templates from projects you can see |
| Read one project template (snapshot) | Source project viewer+ |
| Save a project as a template | Workspace member + project member |
| Instantiate a project template | Workspace member + source project member |
| Create a task template | Workspace member |
| Instantiate a task template | Project member |
| Update/archive/delete a template | Workspace admin |

A project template is derived project content, so it inherits the source
project's visibility: a workspace viewer or member who cannot see the source
project gets an empty listing and the same 404 as a missing template for
detail/instantiate, and no snapshot metadata is returned. Instantiation checks
project visibility first (a non-member always gets the same 404), then the
workspace/project member gates (a project viewer gets 403). Invisible
workspaces/projects/templates are 404; visible resources with an insufficient
role are 403 (the usual project-private rule).

## Surfaces

- REST: `/api/v1/workspaces/{workspace_id}/project-templates`,
  `/api/v1/workspaces/{workspace_id}/task-templates` and the two
  `.../instantiate` routes; OpenAPI and the TypeScript schema are generated.
  Both list routes accept optional `limit`/`offset` (omitting `limit` returns
  the rest, capped at 500 rows).
- Python client: `client.templates.*` (`dispatch_client.resources.templates`).
- MCP: `list_project_templates`, `get_project_template`,
  `create_project_template`, `update_project_template`,
  `delete_project_template`, `instantiate_project_template` and the six
  matching `*_task_templates` tools.
- Web: `/workspaces/:workspaceId/templates` (library, instantiate and task
  template creation), the Save as template action in project settings and
  the template picker in the New task dialog.

## Webhook catalogue

Instantiation records a `project.created_from_template` activity verb. It is
deliberately **not** mapped to a webhook event type: the catalogue has no
`project.created` event, and every task the instantiation creates already
emits `task.created`. A test pins that decision so catalogue drift fails
loudly instead of silently dropping deliveries.

## Known limitations

- No template editing UI for the snapshot itself (re-save from the source
  project); task-template updates are API/MCP-only in the web UI.
- Attachment binaries, comments, watchers and activity are not templated.
- Custom-field option drift is not merged into an existing workspace
  definition; task values referencing removed options are dropped with a
  warning at instantiation.
- A project template does not carry project membership beyond the recorded
  assignee roles; instantiation grants the owner and caller only.
- Task-template editing and project-template unarchive/delete are API/MCP
  only in the web UI.
- The NDJSON workspace/instance export includes the template libraries as an
  additive `templates` record, but there is no workspace import to restore
  them yet.
- The expiry ledger behind `Idempotency-Key` replays is purged by the
  retention sweep after its 7-day TTL.