# Import and export

Dispatch moves data in and out through three surfaces:

- **Project archive import/export** - the native, versioned JSON archive plus a
  flat CSV task export.
- **External importers** - CSV (with column mapping), Asana CSV, Monday
  CSV/XLSX, Trello JSON and Jira CSV, all translated into the native archive
  and validated by the same pipeline.
- **Workspace/instance export** - a streaming NDJSON document with every
  project archive, attachment metadata and activity event.

Every importer is atomic: a real import either creates the whole project or
writes nothing. Dry runs (`dry_run=true`, the default in the web dialog and the
MCP `import_project`/`import_tasks` tools) run the full parse, mapping,
validation and user matching without writing.

## Endpoints

| Method | Path | Who |
| --- | --- | --- |
| `GET` | `/api/v1/projects/{project_id}/export?format=json` | project member+ |
| `GET` | `/api/v1/projects/{project_id}/export?format=csv` | project member+ |
| `POST` | `/api/v1/projects/import` | workspace member+ |
| `GET` | `/api/v1/import-sources` | authenticated user |
| `GET` | `/api/v1/workspaces/{workspace_id}/export` | workspace admin+ |
| `GET` | `/api/v1/export` | instance admin |

Visibility keeps the usual rule: an invisible workspace or project is `404`,
a visible one with an insufficient role is `403` (viewers are read-only).

`POST /api/v1/projects/import` is `multipart/form-data`:

| Field | Meaning |
| --- | --- |
| `file` | The upload (JSON archive, CSV, XLSX or Trello JSON) |
| `workspace_id` | Target workspace |
| `dry_run` | `true` (default `false` on the raw API, `true` in the UIs) validates only |
| `source` | `dispatch` (default), `csv`, `asana`, `monday`, `trello`, `jira` or `auto` (source metadata comes from the in-repo `ImportSourceSpec` registry) |
| `column_map` | Optional JSON object for CSV sources (see below) |
| `project_name` | Optional name override for external sources (default: file name) |
| `user_map` | Optional JSON object mapping source users to target users |

The response is the import report (`ProjectImportRead`): `dry_run`, `valid`,
`project` (null on a dry run), `counts`, `warnings`, `errors` (each with an
optional `row`), `id_map`, `source` and the resolved `mapping`.

Import sources are defined by the internal `ImportSourceSpec` registry in
`app/services/import_sources.py` (`id`, `kind`, `label`, `short`, `accept`,
`extensions`, `hint`, `capabilities`, `detect`, `parse`, `presets`, `aliases`
and `auto_detect_priority`). `GET /api/v1/import-sources` returns only the
public/UI metadata (`id`, `kind`, `label`, `short`, `accept`, `extensions`,
`hint` and `capabilities`) in the standard `Items[ImportSourceSpecRead]`
envelope; the callables, presets, aliases and detection priority stay
server-side. The web client consumes generated metadata
(`web/src/api/import-source-metadata.generated.ts`, refreshed with
`uv run python tools/generate_ui_metadata.py`); the committed file is
drift-tested.

## Column mapping (CSV sources)

`column_map` maps a Dispatch field to the source header:

```json
{
  "title": "Task Name",
  "status": "State",
  "assignee": "Owner",
  "due_date": "Deadline",
  "custom_fields": {"Story Points": "story_points"}
}
```

Supported targets: `title`, `description`, `status`, `priority`, `assignee`,
`assignee_email`, `assignee_username`, `creator`, `due_date`, `start_date`,
`estimate`, `tags`, `parent_key`, `task_key`, `section`, `comment`,
`created_at`, `updated_at`, `completed_at`, and the nested `custom_fields`.
When both `assignee` and `assignee_username` are mapped, the username wins.

Without an explicit map, headers are matched case-insensitively (spaces and
underscores are interchangeable) against common names: `Title`/`Name`/
`Summary`/`Card`, `Status`/`State`/`Stage`/`Column`/`List`, `Assignee`/`Owner`,
`Due`/`Due date`, `Tags`/`Labels`, `Parent`/`Parent key`, `Key`/`Task ID`/
`Issue key`, `Section`/`Group`/`Sprint`, `Comment`, `Created`/`Updated`,
`Completed`, and so on. An explicit map wins over detection. A target naming a
missing column is a `422 import_invalid` with the available headers listed.

`section` maps to a Dispatch board (one board per section/group/sprint);
`status` maps to a board column. Unmapped columns are ignored, except that
headers beginning with `Custom field` (Jira/Asana) become custom fields, and
every unmapped Monday column becomes one (Monday columns are user-defined).

## Row errors

Row-level problems are reported, not raised: each message carries the 1-based
data row (`row`, header is row 1) and appears in the dry-run report. A bad value
in an optional field (date, estimate, priority, unknown tag) is a warning and
the field is skipped; a row that cannot become a task (empty title) is an
error and the row is skipped. A duplicate task key is renamed and reported as
a warning (parent references keep resolving to the first row); a parent that
is not in the file is flattened with a warning. A file with any error is invalid: the dry
run says so and a real import answers `422 import_invalid` without writing.

## Source fidelity

"Full" means the field is imported when the source export carries it.

| Capability | Asana CSV | Monday CSV/XLSX | Trello JSON | Jira CSV |
| --- | --- | --- | --- | --- |
| Tasks (title, description, dates, priority) | Full | Full | Full | Full |
| Subtasks | Parent task column | No (subitems ignored) | No | Parent column |
| Statuses | Section/Column + Completed At -> Done | Status column | List per card, closed -> Done | Status |
| Boards | One board | Group per board | One board | Sprint per board |
| Assignee | Assignee / email | Owner/Person | First card member | Assignee |
| Watchers | No | No | Remaining card members | No |
| Comments | No | `Updates` column | `commentCard` actions | Comment column |
| Tags/labels | Tags | Tags column | Labels | Labels + Issue Type + Components |
| Custom fields | `Custom Field: X` columns | Every unmapped column | `customFieldItems` | `Custom field (X)` columns |
| Attachments | No | No | Metadata skipped (warning) | No |
| Relations/dependencies | No | No | No | No |
| Milestones | No | No | No | No |
| Activity history | No | No | No | No |
| Archived/closed items | Completed tasks keep Done | No | Closed cards -> Done | No |

The Dispatch CSV export additionally appends `assignee_username` (see
"Archive compatibility"); it is not part of the external source formats.
Milestones and the project dependency policy travel only in the versioned
JSON archive (the CSV export is a flat task table and drops both); importing
an archive normalises a milestone without a due date by dropping the flag
with a warning, and skips dependency edges that would close a cycle.

Limitations that follow from the source exports, not from Dispatch:

- **Attachments are never imported from external sources.** CSV/JSON exports
  carry no binaries; Dispatch archive imports restore attachment metadata
  (without files) and workspace exports include that metadata.
- **Users are matched, not created.** The importing caller is the project
  owner. Optional references (assignee, watcher) are dropped with a warning when
  the source user is not a member of the target workspace; required references
  (creator, comment author, attachment uploader) fall back to the caller.
  `user_map` is tried first (`{"source username": "target username"}`), then an
  exact username match, then a case-insensitive email match.
- **Custom fields are stored as unvalidated JSON values** (string values from
  CSV/JSON sources). Typed field definitions are the E02 workstream; the import
  does not depend on it.
- **Status categories are inferred from names** (`Done`/`Closed`/`Resolved` ->
  done, `In Progress`/`Review`/`Doing` -> in progress, otherwise todo) because
  the external exports carry no Dispatch category. WIP limits and status
  colours are not imported.
- **Task numbers are assigned sequentially** in file order; the original key
  (when the source has one) is kept for `id_map.task_keys` and parent lookup.
- **Dates are parsed** as ISO first, then common US/EU/Jira formats. Ambiguous
  `01/02/2026` is read as month/day/year; prefer ISO dates when precision
  matters.

## Workspace and instance export

`GET /api/v1/workspaces/{id}/export` and `GET /api/v1/export` return
`application/x-ndjson` (one JSON object per line, `Content-Disposition`
attachment, `Cache-Control: no-store`). The stream is produced lazily: one
project is materialised at a time and activity is read in id-cursor batches, so
memory stays bounded by the largest project.

Record types, in order:

```text
{"type":"header","kind":"workspace"|"instance","format_version":"1.0.0","exported_at":"...","app_version":"..."}
{"type":"workspace","workspace":{"id":1,"name":"...","slug":"...","description":null,"created_at":"...","updated_at":"..."},
 "members":[{"user_id":1,"username":"...","email":"...","display_name":"...","is_disabled":false,"role":"owner"}],
 "tags":[{"id":1,"name":"...","color":null}]}
{"type":"templates","project_templates":[{"id":1,"workspace_id":1,"source_project_id":2,"name":"...","snapshot":{...}}],
 "task_templates":[{"id":1,"workspace_id":1,"name":"...","title":"...","tag_names":[],"subtasks":[]}]}
{"type":"project","workspace_id":1,"archive":{ ...the full ProjectExportRead envelope... }}
{"type":"activity","id":42,"workspace_id":1,"project_id":2,"task_id":null,"actor_id":1,
 "verb":"project.imported","changes":{...},"created_at":"..."}
{"type":"footer","complete":true,"counts":{"workspaces":1,"projects":2,"tasks":10,"comments":3,"attachments":1,"activity":25,"project_templates":1,"task_templates":1}}
```

- A workspace export contains one `workspace` record and its activity after
  the project records. An instance export repeats the `workspace` record for
  every live workspace, then streams all activity once at the end (the activity
  table has no workspace index, so per-workspace scans would be quadratic).
- Each `project` record embeds exactly the archive `POST /projects/import`
  accepts, so a consumer can extract `archive` and re-import that project.
- The `templates` record carries the workspace template libraries (project
  snapshots and task definitions) once per workspace, after its `workspace`
  record. It is additive: older readers ignore it, and there is no workspace
  import that would restore it yet.
- Attachment records inside the archive are metadata only
  (`download_available: false`); binaries are not part of any export.
- Activity is bounded by a high-water mark: captured when an instance export
  starts, and after the workspace's project records for a workspace export.
  Concurrent writes cannot extend a stream indefinitely. An instance export's
  activity pass is global, so an activity record's `workspace_id` may name a
  soft-deleted workspace that has no `workspace` record in the stream.
- A stream without the final `{"type":"footer","complete":true,...}` line is
  incomplete: the response is already `200` when a mid-stream failure happens,
  and the missing footer is the signal (there is no terminal error record).
- The stream is export-only; importing a whole workspace/instance is not
  supported (import one project archive at a time).
- Streaming holds one pooled database connection for the whole transfer
  (the request session stays open until the response completes). That is
  acceptable for a single-replica admin operation; do not run many exports
  concurrently against a small connection pool.

## Archive compatibility

The project archive is `format_version 1.0.0`, unchanged by the importers and
the export stream:

- Same-major archives import; additive fields keep the major version.
- A newer major is rejected with `format_version_unsupported` (upgrade
  Dispatch), a missing version with `format_version_missing`, and an older
  major is accepted with a `format_version_older` warning.
- Pre-envelope exports (no `format_version`) are rejected with a clear message
  rather than a Pydantic field dump.
- Task assignees are archived as `assignees: [{user_id, is_primary}]` next to
  the legacy `assignee_id`. Older archives without the list import their
  single assignee unchanged; on import every entry is matched to the target
  workspace and the primary falls back to the first matched entry when the
  archived primary cannot be mapped.
- Task approvals are archived as an additive `approval` object
  (`state`, `policy`, `round`, requester/decider ids, decision note and
  approver votes). The archive's `users` list includes approval participants;
  on import each approver is matched to the target workspace and unmapped
  approvers are dropped with a warning (an approval with no mapped approver is
  not restored).

The CSV export (`key,title,status,priority,assignee,due,created,updated,
parent_key,assignee_username,approval_state,approval_approvers`, BOM-prefixed,
formula-injection neutralised)
carries only the primary assignee (the JSON archive round-trips the full set)
and round-trips through the generic CSV importer: `key` becomes `task_key`,
`parent_key` reconnects subtasks, and `assignee_username` (appended, so older
readers keep their column positions) is preferred over the display name in
`assignee` when identifying the user.

## Limits

- Import upload: 64 MiB (`MAX_IMPORT_BYTES`), then the archive item caps
  (10,000 tasks, 50,000 comments, 50,000 attachments, 5,000 tags, 10,000 users,
  100 statuses, 100 boards).
- External sources: 10,000 data rows (`MAX_SOURCE_ROWS`), including Trello
  cards.
- XLSX uploads are additionally bounded before decompression: at most 128 zip
  entries, 32 MiB per entry, 64 MiB uncompressed in total and a 100:1
  compression ratio above 1 MiB. XML carrying a DTD/entity declaration is
  rejected, the first worksheet is parsed incrementally, and parsing stops at
  the row cap. Malformed zips or XML are `422 import_invalid`.
- Reports are bounded (200 warnings, 200 errors) with explicit truncation
  messages.
- Import is **not idempotent**: there is no `Idempotency-Key` for
  `POST /projects/import` (only task creation has one), so a retry after a lost
  response creates a second project. Check the workspace before retrying.
