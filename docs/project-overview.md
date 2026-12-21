# Project overview and status updates

Every project has an **Overview** tab (`/projects/{id}?view=overview`) with the
context a team needs before opening a task board: a rich-text brief, key facts,
resource links, a members/roles summary and a stream of status updates that
drives the project's health chip.

## Overview content

- **Brief** -- Lexical editor JSON (`brief_json`). The server derives
  `brief_text` (`app.editor_text`) and never trusts a client-sent text, so the
  stored document is the single source of truth. A malformed document is a
  `422 invalid_editor_json`.
- **Key facts** -- up to the schema bound of `{label, value}` pairs (for
  example Owner / Target date). Labels are 1-100 characters, values 1-500.
- **Resources** -- ordered external links. `label` is 1-150 characters and
  `url` must be an absolute `http(s)` URL (max 2048 characters, no embedded
  credentials, no whitespace/control characters). `javascript:`, `data:`,
  `ftp:` and relative URLs are rejected with `422 invalid_resource_url`, so a
  stored link can never become a script target when rendered as an anchor.
  A project holds at most 100 resources. Order is a fractional `position_key`
  rewritten from a complete id permutation.

A project without an overview row reads as an empty overview (version 1); the
row is created on the first write.

## Status updates

A status update is one entry in the project's health history:

| Field | Meaning |
| --- | --- |
| `state` | `on_track`, `at_risk`, `off_track`, `on_hold` or `complete` |
| `title` | Short headline (1-200 characters) |
| `body_json` / `body_text` | Rich-text detail, text derived server-side |
| `author` / timestamps | Who posted it, when, and when it was last edited |
| `version` | Optimistic concurrency token for edits |

The project header chip shows the **latest** update's state (and falls back to
the previous update after a delete). Editing or deleting an update is allowed
to its author or a project admin+; everyone who can see the project reads the
history. Edits accept an optional `version`; a stale one is a
`409 version_conflict`.

### Discussion

Status-update comments reuse the EAB-85 `comment` table: a comment now targets
exactly one object, a task (`task_id`) or a status update (`status_update_id`),
enforced by a CHECK. Status-update discussion supports one-level replies and the
same server-side mention resolution as task comments (the task-only reaction
and resolution endpoints stay on tasks). `@username`
mentions resolve only against users who can already see the project; they write
`comment.mentioned` activity and durable `notification` rows (EAB-86), which
the email/digest pipeline delivers. A comment on someone else's update also
notifies the update author.

## Permissions

Project visibility is unchanged: an invisible project is `404` on every
overview path; a visible project the caller cannot modify is `403`.

| Action | Minimum |
| --- | --- |
| Read overview, history, discussion | project viewer |
| Edit brief/key facts, resources, post updates and comments | project member |
| Edit/delete a status update | its author or project admin+ |
| Edit/delete a comment | its author |

## Activity, webhooks and notifications

| Activity verb | Webhook event |
| --- | --- |
| `project.overview_updated`, `project.resource_*`, `project.resources_reordered` | `project.updated` |
| `project.status_update_created` / `_edited` / `_deleted` | `project.status_updated` |
| `comment.added` / `comment.mentioned` on a status update | `comment.created` / `comment.mentioned` |

Activity changes never carry editor content (brief/body are recorded as
boolean markers). Posting an update notifies project members (durable
`project_update` notification, `task_id` null, `url_path`
`/projects/{id}?view=overview`); mentions notify as `mention` and a comment on
another author's update as `comment`. Immediate email renders the
project-scoped templates (never requiring `task_key`), and the same durable
rows surface in the in-app inbox as project entries (`GET /inbox`,
`type=project`). Mentions are resolved in the discussion comments; the update
body editor deliberately offers no mention picker.

## Archive export

Project JSON export/import is a task snapshot (format `1.0.0`): overview
content, resource links and status-update history are not carried yet.
Round-tripping them needs a format minor bump and status-update id remapping
for their discussion comments, so it is deliberately out of scope for this
wave.

## API

```
GET/PATCH          /api/v1/projects/{id}/overview
POST               /api/v1/projects/{id}/overview/resources
PATCH/DELETE       /api/v1/projects/{id}/overview/resources/{resource_id}
PUT                /api/v1/projects/{id}/overview/resources/order
GET/POST           /api/v1/projects/{id}/status-updates
GET/PATCH/DELETE   /api/v1/projects/{id}/status-updates/{update_id}
GET/POST           /api/v1/projects/{id}/status-updates/{update_id}/comments
PATCH/DELETE       /api/v1/projects/{id}/status-updates/{update_id}/comments/{comment_id}
```

The `dispatch-mcp` server exposes the same surface (`get_project_overview`,
`list_project_status_updates`, `list_status_update_comments` plus the write
tools) and the Python client registers the overview and status-update
operations on `client.projects`.