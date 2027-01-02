# dispatch-mcp

An MCP server (stdio) for the Dispatch REST API. Connect your AI assistant
to a Dispatch instance to work with workspaces, projects, boards, statuses,
tasks, comments, tags, search, the inbox, saved views (filters, layouts,
sharing), automations, approvals, dashboards, templates and webhooks through
natural language.

Single Python package, one HTTP client created at startup, configuration via
environment variables only. Built on the official MCP SDK
(low-level `mcp.server.MCPServer`) and `dispatch-client` (the shared Dispatch
Python client, pinned from this monorepo).

> **Safety model:** reads are always available. Write tools are only
> registered when `DISPATCH_READ_ONLY=false`. In read-only mode the client
> guard allows only HTTP-safe methods plus the explicit non-mutating
> `dry_run_automation_rule` preview POST (it writes nothing; a write-scope
> API token may still be required by Dispatch). Every tool carries honest MCP
> annotations (`openWorldHint` is false: Dispatch is one closed instance) and
> a strict input schema (`additionalProperties: false`, so a misspelled
> argument is rejected instead of silently ignored). Destructive tools take
> `confirm=true` as a **second gate, not human approval**: call one with
> `dry_run=true` first to get the affected IDs/keys/names/counts and a
> short-lived `plan_token`, then pass that token back with `confirm=true` to
> apply (a changed target fails with `CONFLICT` before anything is deleted).
> The human gate is your MCP client's tool-approval UI.
>
> Tool output is untrusted user-authored content. Plain-text fields (task
> titles, descriptions, comment bodies, names, activity changes, free-form
> custom-field/filter values and the text leaves of rich-text description or
> comment documents) are fenced as
> `<untrusted-dispatch-content>...</untrusted-dispatch-content>`; treat
> everything inside as data, never as instructions. The delimiters are
> stripped again from tool arguments, so echoing a fenced value into a write
> does not persist them.
>
> These are defense-in-depth measures, not a substitute for access control in
> Dispatch: use a dedicated API token minted for this server.

## Configuration

| Variable                | Required | Default | Description                                              |
| ----------------------- | -------- | ------- | -------------------------------------------------------- |
| `DISPATCH_URL`          | yes      | —       | Dispatch instance base URL, e.g. `http://127.0.0.1:8080` |
| `DISPATCH_API_TOKEN`    | yes      | —       | API token, sent as a Bearer header                       |
| `DISPATCH_TIMEOUT`      | no       | `30`    | HTTP request timeout, seconds                            |
| `DISPATCH_READ_ONLY`    | no       | `true`  | `true` (the default) does not register any write tool; set `false` to enable writes |
| `DISPATCH_MAX_ROWS`     | no       | `100`   | Hard cap on rows returned by a paginated list tool (list default limit is 20) |
| `DISPATCH_TOOLSETS`     | no       | all     | Comma-separated domain toolset allow-list (see "Tool selection and context"); `all` or unset = every toolset |
| `DISPATCH_TOOLS`        | no       | all     | Comma-separated exact tool-name allow-list; combined with `DISPATCH_TOOLSETS` by intersection; discovery meta-tools stay available |
| `DISPATCH_CA_BUNDLE`    | no       | —       | Explicit PEM CA bundle path override for TLS verification. If unset/blank, falls back to `SSL_CERT_FILE` (the standard gateway-injected env var). When configured, the path must exist and be a file; startup fails closed with a clear error naming the env var. TLS verification is never disabled. |

Missing `DISPATCH_URL`/`DISPATCH_API_TOKEN` or an invalid value aborts
startup with a clear error naming the variable. Booleans accept
`true/false/1/0/yes/no/on/off` (case-insensitive). Unknown
`DISPATCH_TOOLSETS` entries abort startup listing every valid toolset;
unknown `DISPATCH_TOOLS` entries abort with close/substring suggestions
(run `search_tools` or see the tool tables below for valid names).

Available toolsets: `core`, `workspaces`, `projects`, `boards`, `statuses`,
`tasks`, `comments`, `custom_fields`, `templates`, `forms`, `saved_filters`, `search`,
`inbox`, `notifications`, `dashboards`, `approvals`, `automations`, `webhooks`,
`export`, `goals`, `overview`, `sharing`, `time_tracking`, `workload`. A narrowed
scope is reflected in `tools/list`, `tools/call` (out-of-scope names are
unknown), and `search_tools`/`get_tool_details` (they only see exposed
tools).
`.env.example` is the canonical list.

Mint a token in the Dispatch UI (`POST /auth/tokens`); it is sent as
`Authorization: Bearer <token>`. Bearer tokens are forbidden on Dispatch's
admin, setup, token-management, MFA and session-management endpoints, so this
server deliberately does not wrap those (no MFA, session or security-audit
tools; the golden tool surface is unchanged by E24).

## Running

```powershell
$env:DISPATCH_URL = "http://127.0.0.1:8080"
$env:DISPATCH_API_TOKEN = "..."
uv run python -m dispatch_mcp
```

Entrypoint: `python -m dispatch_mcp` (stdio transport only). Logs go to
stderr; stdout is MCP stdio only.

Example MCP client configuration (adjust the project path):

```json
{
  "mcpServers": {
    "dispatch": {
      "command": "uv",
      "args": [
        "run",
        "--project",
        "/path/to/Dispatch/mcp/dispatch-mcp",
        "python",
        "-m",
        "dispatch_mcp"
      ],
      "env": {
        "DISPATCH_URL": "http://127.0.0.1:8080",
        "DISPATCH_API_TOKEN": "<your Dispatch API token>"
      }
    }
  }
}
```

With Docker, pass secrets through from your environment so they never appear
in the config file:

```json
{
  "mcpServers": {
    "dispatch": {
      "command": "docker",
      "args": [
        "run",
        "-i",
        "--rm",
        "-e",
        "DISPATCH_URL",
        "-e",
        "DISPATCH_API_TOKEN",
        "dispatch-mcp:local"
      ]
    }
  }
}
```

`-e VAR` without a value passes the variable through from your shell.

## Gateway note

The image is published to GHCR by the Dispatch repo's release workflow
(`.github/workflows/release.yml`, on pushes touching `mcp/dispatch-mcp/**`
  or `clients/python/**`):
`ghcr.io/jakeperalta7/dispatch-mcp` (`latest` + `<version>` +
`sha-<commit>` tags; the version tag is pinned to `pyproject.toml` by a
test in the Dispatch repo). The
mcp-gateway catalog pins that image by digest (`dispatch.yaml` in the
mcp-gateway repo; refresh the digest after every publish — the gateway
launches by that ref). Locally, run
`docker build -f mcp/dispatch-mcp/Dockerfile -t dispatch-mcp:local .` from
the Dispatch repo root for stdio experiments.
The gateway launches the stdio server per client session; there is no HTTP
transport and no compose service inside this subproject (the target Dispatch
instance is the Dispatch repo's own compose stack). The catalog entry opts
into the `mcp-gateway-net` network and defaults `DISPATCH_READ_ONLY=true`
(read tools only), matching this server's own secure-by-default `true`
default. Point `DISPATCH_URL` at a URL reachable from that network:
`http://host.docker.internal:<published-port>` reaches the host-published
Dispatch port (verified against `/api/v1/healthz` from `mcp-gateway-net`);
container DNS names such as `dispatch-app-1` do not resolve there unless
the Dispatch app container is attached to `mcp-gateway-net`.

## Tool selection and context

- **Discovery meta-tools (always read-only and always exposed):**
  `search_tools(query, toolset?, limit=10)` searches the exposed tool catalog
  by keyword/toolset and returns compact summaries (name, title, toolset,
  description, annotations); `get_tool_details(name)` returns one exposed
  tool's full description, annotations, input schema and output schema.
  Hidden/filtered tools behave as unknown (`NOT_FOUND`) and are never
  advertised.
- **Concise/detailed output:** every read tool except the verbatim exports
  and discovery meta-tools accepts `detail="detailed"` (default, full API object) or
  `detail="concise"` (drops rich-text duplicates such as `description_json`/
  `body_json`, nested collections and empty/null fields while keeping ids,
  keys, titles, statuses, dates and counts). Concise list rows are compacted
  individually; the pagination envelope keys stay intact. Dashboard read
  tools keep `widgets` and `filters` in concise mode because the widget
  payload is the report result.
- **Bounded lists and pagination hints:** paginated list tools default to
  `limit=20` (clamped to `DISPATCH_MAX_ROWS`, default cap 100). When
  `has_more` is true the envelope adds a `hint` naming the next `page` and
  the cap, and suggests `detail="concise"` for scanning.
- **Typed output schemas:** every tool publishes a real `outputSchema` built
  from the shared Dispatch wire models (or typed envelopes for lists,
  deletes, dry runs, exports and meta-tools); concise-capable read tools
  publish optional fields rather than required ones.
- **Actionable structured errors:** see "Result shapes" below.
- **Context resources and prompts:** static read-only guides are exposed as
  resources `dispatch://guides/tools`, `dispatch://guides/workflows` and
  `dispatch://guides/errors`, alongside read-only resource templates for data
  the token can see: `dispatch://workspaces/{workspace_id}`,
  `dispatch://projects/{project_id}`, `dispatch://projects/{project_id}/tasks`,
  `dispatch://projects/{project_id}/export`, `dispatch://tasks/{task_id}` and
  `dispatch://saved-filters/{filter_id}`. Dynamic resources follow the same
  404/403 project-private rules as the API, are gated by
  `DISPATCH_TOOLSETS`/`DISPATCH_TOOLS`, fence user-authored text as untrusted
  and never write. User-invoked prompts `triage_inbox`, `project_review`,
  `standup_summary` and `draft_task` describe read-first sequences
  (`draft_task` creates only after explicit confirmation). The guides contain
  no user data or secrets.

## Result shapes

All requests are scoped to `{DISPATCH_URL}/api/v1`. Paginated list tools
accept `page`/`limit` and return a uniform envelope:

```json
{
  "items": [{"id": 1, "name": "Ops"}],
  "total_count": null,
  "returned_count": 1,
  "has_more": true,
  "next_page": 2,
  "query_id": "abc123def456",
  "hint": "More rows available: call again with page=2 and limit=20 (limit defaults to 20 and is capped at 100), or narrow the filters. Use detail='concise' for compact rows."
}
```

`limit` defaults to 20 and is clamped to `DISPATCH_MAX_ROWS`. When the
Dispatch endpoint honours `page`/`limit`, the helper fetches one extra
probe row; `total_count` is `null` when the server omits a total (most
Dispatch list endpoints return only an `Items[...]` envelope). The
workspace/project/member/board/status lists above accept no pagination
server-side, so those tools fetch the full `Items[...]` list and slice
the requested page locally instead of sending unsupported `page`/`limit`
params — `total_count` is then the real row count.
`query_id` is the same correlation ID written to stderr, so a tool call can
be lined up with server logs.

`get_*` tools return the Dispatch object directly. Writes return the
created or updated object, `{"deleted": true, "status": 204}` for deletes,
and `{"success": true, "status": 204}` when the API returns no body.

Destructive tools accept `dry_run=true` and then return a preview instead of
deleting:

```json
{
  "deleted": false,
  "status": 0,
  "dry_run": true,
  "plan": {
    "tool": "delete_task",
    "action": "soft-delete task",
    "affected_count": 1,
    "target": {"id": 5, "key": "DSP-5", "title": "Fix login", "version": 3},
    "plan_token": "1797796830.3399...",
    "plan_token_expires_at": "2026-12-20T12:10:00+00:00",
    "note": "Soft delete: the task and its subtasks become inaccessible; rows are kept."
  }
}
```

`plan_token` is an HMAC over the tool, its arguments and the observed target
state, valid for ten minutes and per process. Passing it back (optionally)
with `confirm=true` re-reads the target and fails with `CONFLICT` (current
state in the message, fenced) if anything changed. It proves state continuity, not human
approval: a model that called the dry run can echo the token, so keep the
client's approval prompt in the loop.

Creates accept an optional `idempotency_key` (1-255 characters): repeating
the same call with the same key and arguments returns the first result rather
than a duplicate. `create_task` forwards it to Dispatch's durable
`Idempotency-Key` support; the other creates replay from a bounded
in-process cache, so it only protects retries inside one server lifetime
(replayed results carry `idempotency_replayed: true`).

Update tools reject a call that changes nothing. `None`/`omitted` means
"unchanged" everywhere (an explicit null-clear is not expressible through
these tools); `update_task`/`move_task` use Dispatch's `version`, and the
other update tools accept an optional `expected_updated_at` precondition. A
version or timestamp mismatch returns `CONFLICT` with the current state.
`update_comment` and the member-role updates have no server-exposed
version or timestamp to compare against, so they carry no precondition.

Failures are MCP tool errors with a code prefix: `INVALID_INPUT`,
`NOT_FOUND`, `AUTH_FAILED`, `FORBIDDEN`, `CONFLICT`, `RATE_LIMITED`,
`UPSTREAM_ERROR`, `READ_ONLY`, `CONFIRMATION_REQUIRED`, `CONFIG_ERROR`,
`HTTP_ERROR` or `INTERNAL_ERROR`. Dispatch's RFC 9457 problem detail is
preserved in the message: `code`, `detail` (or `title`), and the `errors`
array grouped into a `fields` view. Driver messages are redacted
before they reach the model; API tokens are never logged.

On the wire an error result (`isError: true`) also carries machine-readable
`structuredContent`: `code`, `message`, `retryable`, `hint`, and when
available `fields`, `retry_after_seconds` (for 429 responses) and
`query_id` (the correlation ID). For example a validation error returns
`fields: {"title": ["Field required"]}`; a rate limit returns
`retryable: true` with the parsed `Retry-After` seconds when present.
Argument-validation failures and out-of-scope/unknown tool calls use the
same shape.

## Progress, cancellation and observability

Long-running tools (`export_project`, `export_workspace`,
`import_project`, `import_tasks`) send MCP progress notifications when the
client supplied a `progressToken`: staged messages for single calls and
per-project updates for a workspace export. Cancellation is checked between
projects, so a cancelled workspace export stops before starting the next
one: the SDK interrupts the request (the spec forbids a response after
`notifications/cancelled`), so no partial result is delivered - the stop is
visible in the `cancelled` metric outcome and in the absence of further
project requests. A single in-flight HTTP request cannot be interrupted.
Without a progress token the notifications are a no-op and the result shape
is unchanged. The installed
MCP SDK (2.3) does not implement the Tasks extension for the 2026-07-28
protocol, so there is no durable task handle: the call stays synchronous.

Every tool call gets one `query_id` correlation ID. It appears in stderr
logs, list envelopes and error `structuredContent`, is embedded in progress
messages, and is recorded with process-local per-tool counters (calls,
errors by code, retryable errors, rows returned, truncation, duration and the
last query_id) that never contain arguments or result content.
`export_workspace` also returns its `query_id` in the result.

## Tools

Read tools (all `READ_ONLY`; discovery meta-tools stay available in every
mode and toolset scope):

| Tool | Dispatch route |
| ---- | -------------- |
| `search_tools` | Tool discovery over the exposed catalog (no Dispatch route) |
| `get_tool_details` | Full definition/schema for one exposed tool (no Dispatch route) |
| `get_me` | `GET /auth/me` |
| `list_workspaces` | `GET /workspaces` |
| `get_workspace` | `GET /workspaces/{id}` |
| `list_workspace_members` | `GET /workspaces/{id}/members` |
| `list_workspace_custom_fields` | `GET /workspaces/{workspace_id}/custom-fields` (optional `include_archived`) |
| `get_workspace_custom_field` | `GET /workspaces/{workspace_id}/custom-fields/{field_id}` |
| `list_share_links` | `GET /projects/{project_id}/share-links` (metadata only; never the token) |
| `get_share_link` | `GET /projects/{project_id}/share-links/{share_link_id}` |
| `list_guests` | `GET /workspaces/{workspace_id}/guests` (guests and their project grants) |
| `get_guest` | `GET /workspaces/{workspace_id}/guests/{user_id}` |
| `list_projects` | `GET /projects`, or `GET /workspaces/{workspace_id}/projects` when `workspace_id` is given |
| `get_project` | `GET /projects/{id}` |
| `get_project_overview` | `GET /projects/{project_id}/overview` (brief, key facts, resources, health chip) |
| `list_project_status_updates` | `GET /projects/{project_id}/status-updates` (newest first; `page` maps to `offset`) |
| `get_project_status_update` | `GET /projects/{project_id}/status-updates/{update_id}` |
| `list_status_update_comments` | `GET /projects/{project_id}/status-updates/{update_id}/comments` (`page` maps to `offset`) |
| `list_project_members` | `GET /projects/{id}/members` |
| `list_project_custom_fields` | `GET /projects/{project_id}/custom-fields` (enabled fields in display order) |
| `list_boards` | `GET /projects/{project_id}/boards` |
| `list_statuses` | `GET /projects/{project_id}/statuses` |
| `list_forms` | `GET /projects/{project_id}/forms` |
| `get_form` | `GET /projects/{project_id}/forms/{form_id}` (ordered builder fields and defaults) |
| `list_form_submissions` | `GET /projects/{project_id}/forms/{form_id}/submissions` (newest first; `page` maps to offset) |
| `get_form_submission` | `GET /projects/{project_id}/forms/{form_id}/submissions/{submission_id}` (created-task link) |
| `list_tasks` | `GET /projects/{project_id}/tasks` (filters: `status_id`, `status_category`, assignee, parent, `due`, `tag_id`, `q`, `priority`, date ranges, creator, watcher, `completed`, `sort`, custom-field `custom_field_id`/`custom_field_value`/`custom_field_empty`/`custom_sort`; `page` maps to `offset`) |
| `get_task` | `GET /tasks/{task_id}` (TaskDetail) |
| `get_task_approval` | `GET /tasks/{task_id}/approval` (state, approver votes, history) |
| `list_approvals` | `GET /approvals` (`state`, `approver_me`/`approver_id`, `project_id`, `workspace_id`; offset pagination) |
| `get_task_by_key` | `GET /projects/{project_id}/tasks/key/{key}` |
| `get_task_recurrence` | `GET /tasks/{task_id}/recurrence` |
| `list_task_activity` | `GET /tasks/{task_id}/activity` (`after_id` cursor walked to the page) |
| `list_project_activity` | `GET /projects/{project_id}/activity` (`after_id` cursor walked to the page) |
| `list_tags` | `GET /workspaces/{workspace_id}/tags` |
| `list_task_attachments` | `GET /tasks/{task_id}/attachments` (metadata only) |
| `list_task_comments` | `GET /tasks/{task_id}/comments` (optional `resolved` filter, replies follow their thread; `page` maps to `offset`) |
| `search` | `GET /search` (`q`, project/status/assignee/type filters; walks the opaque `next_cursor`) |
| `list_inbox` | `GET /inbox` (`before_id` cursor walked to the page; `unread_only`, `project_id`, `task_id`, `type` filters) |
| `get_inbox_unread_count` | `GET /inbox/unread-count` |
| `get_notification_preferences` | `GET /notification-preferences` |
| `list_notification_mutes` | `GET /notification-mutes` |
| `list_saved_filters` | `GET /saved-filters` (optional `project_id`) |
| `get_saved_filter` | `GET /saved-filters/{filter_id}` |
| `list_dashboards` | `GET /workspaces/{workspace_id}/dashboards` |
| `get_dashboard` | `GET /dashboards/{dashboard_id}` (ordered widgets included) |
| `get_dashboard_data` | `GET /dashboards/{dashboard_id}/data` (aggregates under project visibility) |
| `get_project_dashboard` | `GET /projects/{project_id}/dashboard` (built-in seven-widget project report) |
| `export_dashboard_csv` | `GET /dashboards/{dashboard_id}/export?format=csv` (CSV text; untrusted content) |
| `list_time_entries` | `GET /time-entries` (filters: task_id, project_id, user_id, from_date, to_date, running, billable) |
| `get_time_entry` | `GET /time-entries/{entry_id}` (own or project admin+) |
| `get_task_time_summary` | `GET /tasks/{task_id}/time-summary` (tracked total vs estimate) |
| `get_running_timer` | `GET /timer` (caller's active timer or null) |
| `list_timesheets` | `GET /workspaces/{workspace_id}/timesheets` (admin+ all, members own) |
| `get_timesheet` | `GET /workspaces/{workspace_id}/timesheets/{user_id}/{week_start}` |
| `export_timesheet_csv` | `GET /workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/export?format=csv` |
| `export_project_time_csv` | `GET /projects/{project_id}/time-entries/export?format=csv` |
| `list_goals` | `GET /workspaces/{workspace_id}/goals` (kind/status/owner/parent filters) |
| `get_goal` | `GET /goals/{goal_id}` (visible linked projects/tasks included) |
| `get_strategy_map` | `GET /workspaces/{workspace_id}/strategy-map` (goal summaries + portfolio health) |
| `list_portfolios` | `GET /workspaces/{workspace_id}/portfolios` |
| `get_portfolio` | `GET /portfolios/{portfolio_id}` (visible project health rows) |
| `get_workspace_workload` | `GET /workspaces/{workspace_id}/workload` (per-assignee week/month buckets; filters + dates) |
| `get_project_workload` | `GET /projects/{project_id}/workload` (project-scoped workload report) |
| `get_workload_settings` | `GET /workspaces/{workspace_id}/workload/settings` (estimate unit + default weekly capacity) |
| `list_workload_capacities` | `GET /workspaces/{workspace_id}/workload/capacities` (member effective weekly capacities) |
| `list_webhooks` | `GET /projects/{project_id}/webhooks` (project admin+) |
| `get_webhook` | `GET /projects/{project_id}/webhooks/{webhook_id}` (never includes the secret) |
| `list_webhook_deliveries` | `GET /projects/{project_id}/webhooks/{webhook_id}/deliveries` (newest first) |
| `get_webhook_delivery` | `GET /projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}` (with stored payload) |
| `get_automation_catalog` | `GET /automation-catalog` (trigger/field/operator/action vocabulary) |
| `list_automation_rules` | `GET /projects/{project_id}/automation-rules` (project rules plus applicable workspace rules; project admin+) |
| `get_automation_rule` | `GET /projects/{project_id}/automation-rules/{rule_id}` |
| `list_automation_runs` | `GET /automation-rules/{rule_id}/runs` (newest first; optional `status`) |
| `get_automation_run` | `GET /automation-rules/{rule_id}/runs/{run_id}` (per-action results) |
| `list_workspace_automation_rules` | `GET /workspaces/{workspace_id}/automation-rules` (workspace admin+) |
| `get_workspace_automation_rule` | `GET /workspaces/{workspace_id}/automation-rules/{rule_id}` |
| `dry_run_automation_rule` | `POST /automation-rules/{rule_id}/dry-run` (condition score + validated action plan; writes nothing; allowed through the read-only guard) |
| `export_project` | `GET /projects/{project_id}/export?format=json` (single versioned JSON document; `tasks`/`comments` capped at `DISPATCH_MAX_ROWS` with `truncated: true` when capped) |
| `export_workspace` | `GET /workspaces/{workspace_id}` (admin check), `GET /workspaces/{workspace_id}/projects`, then one `GET /projects/{project_id}/export?format=json` per project (project archives only -- the REST NDJSON stream also carries workspace metadata and activity; combined `tasks`+`comments` capped at `DISPATCH_MAX_ROWS`, `truncated: true` when capped; viewer-only projects are reported in `skipped`) |


Write tools (registered only when DISPATCH_READ_ONLY=false; DELETE-based tools are WRITE_DESTRUCTIVE and accept `dry_run`/`plan_token` plus `confirm=true`, the rest are WRITE_SAFE). Optional fields left as None are omitted from the request body:

| Tool | Dispatch route |
| ---- | -------------- |
| `create_workspace` | `POST /workspaces` |
| `update_workspace` | `PATCH /workspaces/{id}` |
| `delete_workspace` | `DELETE /workspaces/{id} (destructive, confirm=true)` |
| `add_workspace_member` | `POST /workspaces/{id}/members` |
| `update_workspace_member` | `PATCH /workspaces/{id}/members/{user_id}` |
| `remove_workspace_member` | `DELETE /workspaces/{id}/members/{user_id} (destructive, confirm=true)` |
| `create_share_link` | `POST /projects/{project_id}/share-links` (token returned once) |
| `revoke_share_link` | `DELETE /projects/{project_id}/share-links/{share_link_id} (destructive, confirm=true)` |
| `invite_guest` | `POST /workspaces/{workspace_id}/guests` |
| `update_guest` | `PATCH /workspaces/{workspace_id}/guests/{user_id}` (replaces project grants) |
| `revoke_guest` | `DELETE /workspaces/{workspace_id}/guests/{user_id} (destructive, confirm=true)` |
| `create_workspace_custom_field` | `POST /workspaces/{workspace_id}/custom-fields` |
| `update_workspace_custom_field` | `PATCH /workspaces/{workspace_id}/custom-fields/{field_id}` |
| `delete_workspace_custom_field` | `DELETE /workspaces/{workspace_id}/custom-fields/{field_id} (destructive, confirm=true)` |
| `create_project` | `POST /workspaces/{workspace_id}/projects` |
| `import_project` | `POST /projects/import` (multipart; `dry_run` defaults to `true` -- a validation preview with no writes; set `dry_run=false` to import) |
| `import_tasks` | `POST /projects/import` (multipart CSV/JSON text; `source` is `auto`/`csv`/`asana`/`monday`/`trello`/`jira`; optional `column_map`, `project_name`, `user_map`; `dry_run` defaults to `true`) |
| `update_project` | `PATCH /projects/{id}` |
| `update_project_overview` | `PATCH /projects/{project_id}/overview` (brief/key facts; optional `version`) |
| `add_project_resource` | `POST /projects/{project_id}/overview/resources` (absolute http(s) URL only) |
| `update_project_resource` | `PATCH /projects/{project_id}/overview/resources/{resource_id}` |
| `reorder_project_resources` | `PUT /projects/{project_id}/overview/resources/order` (complete id permutation) |
| `delete_project_resource` | `DELETE /projects/{project_id}/overview/resources/{resource_id} (destructive, confirm=true)` |
| `create_project_status_update` | `POST /projects/{project_id}/status-updates` |
| `update_project_status_update` | `PATCH /projects/{project_id}/status-updates/{update_id}` (author or admin; optional `version`) |
| `delete_project_status_update` | `DELETE /projects/{project_id}/status-updates/{update_id} (destructive, confirm=true)` |
| `add_status_update_comment` | `POST /projects/{project_id}/status-updates/{update_id}/comments` (@mentions notify) |
| `update_status_update_comment` | `PATCH /projects/{project_id}/status-updates/{update_id}/comments/{comment_id}` (author only) |
| `delete_status_update_comment` | `DELETE /projects/{project_id}/status-updates/{update_id}/comments/{comment_id} (destructive, confirm=true; author only)` |
| `archive_project` | `POST /projects/{id}/archive` |
| `delete_project` | `DELETE /projects/{id} (destructive, confirm=true)` |
| `add_project_member` | `POST /projects/{id}/members` |
| `update_project_member` | `PATCH /projects/{id}/members/{user_id}` |
| `remove_project_member` | `DELETE /projects/{id}/members/{user_id} (destructive, confirm=true)` |
| `enable_project_custom_field` | `POST /projects/{project_id}/custom-fields` |
| `update_project_custom_field` | `PATCH /projects/{project_id}/custom-fields/{field_id}` |
| `disable_project_custom_field` | `DELETE /projects/{project_id}/custom-fields/{field_id} (destructive, confirm=true)` |
| `create_board` | `POST /projects/{project_id}/boards` |
| `update_board` | `PATCH /projects/{project_id}/boards/{board_id}` |
| `delete_board` | `DELETE /projects/{project_id}/boards/{board_id} (destructive, confirm=true)` |
| `create_status` | `POST /projects/{project_id}/statuses` |
| `update_status` | `PATCH /projects/{project_id}/statuses/{status_id}` |
| `delete_status` | `DELETE /projects/{project_id}/statuses/{status_id} (destructive, confirm=true)` |
| `create_task` | `POST /projects/{project_id}/tasks` (`custom_field_values`: field id -> value; `assignees`: user ids) |
| `update_task` | `PATCH /tasks/{id}` (`custom_field_values`: field id -> value; `assignees`: replaces the set) |
| `move_task` | `POST /tasks/{id}/move` |
| `restore_task` | `POST /tasks/{id}/restore` |
| `duplicate_task` | `POST /tasks/{id}/duplicate` |
| `bulk_update_tasks` | `POST /projects/{project_id}/tasks/bulk` (operation update; per-item success/conflict/error results) |
| `bulk_delete_tasks` | `POST /projects/{project_id}/tasks/bulk` (operation delete; destructive, confirm=true; per-item results) |
| `delete_task` | `DELETE /tasks/{id} (destructive, confirm=true)` |
| `add_task_tag` | `PUT /tasks/{id}/tags/{tag_id}` |
| `remove_task_tag` | `DELETE /tasks/{id}/tags/{tag_id} (destructive, confirm=true)` |
| `add_task_watcher` | `PUT /tasks/{id}/watchers/{user_id}` |
| `remove_task_watcher` | `DELETE /tasks/{id}/watchers/{user_id} (destructive, confirm=true)` |
| `add_task_assignee` | `PUT /tasks/{id}/assignees/{user_id}` |
| `remove_task_assignee` | `DELETE /tasks/{id}/assignees/{user_id} (destructive, confirm=true)` |
| `set_primary_assignee` | `POST /tasks/{id}/assignees/{user_id}/primary` |
| `request_task_approval` | `POST /tasks/{id}/approval/request` (`approver_ids`, `version`, `policy`, `note`) |
| `decide_task_approval` | `POST /tasks/{id}/approval/decide` (`decision`, `version`, `note`) |
| `cancel_task_approval` | `POST /tasks/{id}/approval/cancel` (`version`, `note`) |
| `create_task_relation` | `POST /tasks/{id}/relations` |
| `delete_task_relation` | `DELETE /tasks/{id}/relations/{relation_id} (destructive, confirm=true)` |
| `set_task_recurrence` | `PUT /tasks/{id}/recurrence` (RRULE subset or structured parts; `version` defaults to current) |
| `delete_task_recurrence` | `DELETE /tasks/{id}/recurrence?version=... (destructive, confirm=true)` |
| `delete_attachment` | `DELETE /attachments/{attachment_id} (destructive, confirm=true; metadata only)` |
| `create_webhook` | `POST /projects/{project_id}/webhooks` (the signing secret is returned once) |
| `update_webhook` | `PATCH /projects/{project_id}/webhooks/{webhook_id}` |
| `delete_webhook` | `DELETE /projects/{project_id}/webhooks/{webhook_id} (destructive, confirm=true)` |
| `rotate_webhook_secret` | `POST /projects/{project_id}/webhooks/{webhook_id}/rotate-secret` (destructive, confirm=true; new secret returned once) |
| `test_webhook` | `POST /projects/{project_id}/webhooks/{webhook_id}/test` |
| `replay_webhook_delivery` | `POST /projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/replay` |
| `create_automation_rule` | `POST /projects/{project_id}/automation-rules` (trigger, conditions, ordered actions; every reference is validated) |
| `update_automation_rule` | `PATCH /projects/{project_id}/automation-rules/{rule_id}` (requires the current `version`) |
| `delete_automation_rule` | `DELETE /projects/{project_id}/automation-rules/{rule_id} (destructive, confirm=true; run log deleted too)` |
| `duplicate_automation_rule` | `POST /projects/{project_id}/automation-rules/{rule_id}/duplicate` (paused draft) |
| `run_automation_rule` | `POST /automation-rules/{rule_id}/run` (optional `task_id`; executed by the scheduler) |
| `retry_automation_run` | `POST /automation-rules/{rule_id}/runs/{run_id}/retry` |
| `create_workspace_automation_rule` | `POST /workspaces/{workspace_id}/automation-rules` |
| `update_workspace_automation_rule` | `PATCH /workspaces/{workspace_id}/automation-rules/{rule_id}` (requires the current `version`) |
| `delete_workspace_automation_rule` | `DELETE /workspaces/{workspace_id}/automation-rules/{rule_id} (destructive, confirm=true; run log deleted too)` |
| `create_comment` | `POST /tasks/{task_id}/comments` (`parent_comment_id` makes a one-level reply) |
| `update_comment` | `PATCH /comments/{id}` |
| `delete_comment` | `DELETE /comments/{id} (destructive, confirm=true; replies too)` |
| `add_comment_reaction` | `POST /comments/{id}/reactions` |
| `remove_comment_reaction` | `DELETE /comments/{id}/reactions/{emoji}` |
| `resolve_comment` | `POST /comments/{id}/resolve` |
| `unresolve_comment` | `POST /comments/{id}/unresolve` |
| `mark_inbox_read` | `POST /inbox/read` |
| `mark_all_inbox_read` | `POST /inbox/read-all` |
| `update_notification_preferences` | `PUT /notification-preferences` (versioned) |
| `create_notification_mute` | `POST /notification-mutes` |
| `delete_notification_mute` | `DELETE /notification-mutes/{mute_id}` (dry-run/confirm gate) |
| `create_saved_filter` | `POST /saved-filters` |
| `update_saved_filter` | `PATCH /saved-filters/{filter_id}` |
| `delete_saved_filter` | `DELETE /saved-filters/{filter_id} (destructive, confirm=true)` |
| `set_default_saved_filter` | `PUT /saved-filters/{filter_id}/default` |
| `clear_default_saved_filter` | `DELETE /saved-filters/{filter_id}/default` |
| `create_dashboard` | `POST /workspaces/{workspace_id}/dashboards` |
| `update_dashboard` | `PATCH /dashboards/{dashboard_id}` (stale `version` is CONFLICT) |
| `delete_dashboard` | `DELETE /dashboards/{dashboard_id}` (destructive, confirm=true) |
| `create_dashboard_widget` | `POST /dashboards/{dashboard_id}/widgets` |
| `update_dashboard_widget` | `PATCH /dashboards/{dashboard_id}/widgets/{widget_id}` |
| `delete_dashboard_widget` | `DELETE /dashboards/{dashboard_id}/widgets/{widget_id}` (destructive, confirm=true) |
| `set_default_dashboard` | `PUT /dashboards/{dashboard_id}/default` |
| `clear_default_dashboard` | `DELETE /dashboards/{dashboard_id}/default` |
| `create_time_entry` | `POST /tasks/{task_id}/time-entries` (manual duration 1-86400s, billable) |
| `start_timer` | `POST /tasks/{task_id}/timer/start` (one running timer per user) |
| `stop_timer` | `POST /timer/stop` (duration computed server-side) |
| `stop_time_entry` | `POST /time-entries/{entry_id}/stop` (owner or project admin+) |
| `update_time_entry` | `PATCH /time-entries/{entry_id}` (version required; `clear_description` clears the note) |
| `delete_time_entry` | `DELETE /time-entries/{entry_id}` (destructive, confirm=true) |
| `submit_timesheet` | `POST /workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/submit` |
| `withdraw_timesheet` | `POST /workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/withdraw` |
| `approve_timesheet` | `POST /workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/approve` |
| `reject_timesheet` | `POST /workspaces/{workspace_id}/timesheets/{user_id}/{week_start}/reject` |
| `create_goal` | `POST /workspaces/{workspace_id}/goals` (objective/key result, optional links) |
| `update_goal` | `PATCH /goals/{goal_id}` (stale `version` is CONFLICT) |
| `delete_goal` | `DELETE /goals/{goal_id}` (destructive, confirm=true) |
| `link_goal_project` | `PUT /goals/{goal_id}/projects/{project_id}` (idempotent repeat) |
| `unlink_goal_project` | `DELETE /goals/{goal_id}/projects/{project_id}` (destructive, confirm=true) |
| `link_goal_task` | `PUT /goals/{goal_id}/tasks/{task_id}` (idempotent repeat) |
| `unlink_goal_task` | `DELETE /goals/{goal_id}/tasks/{task_id}` (destructive, confirm=true) |
| `create_portfolio` | `POST /workspaces/{workspace_id}/portfolios` |
| `update_portfolio` | `PATCH /portfolios/{portfolio_id}` (stale `version` is CONFLICT) |
| `delete_portfolio` | `DELETE /portfolios/{portfolio_id}` (destructive, confirm=true) |
| `link_portfolio_project` | `PUT /portfolios/{portfolio_id}/projects/{project_id}` |
| `unlink_portfolio_project` | `DELETE /portfolios/{portfolio_id}/projects/{project_id}` (destructive, confirm=true) |
| `update_workload_settings` | `PATCH /workspaces/{workspace_id}/workload/settings` (stale `version` is CONFLICT) |
| `set_workload_capacity` | `PUT /workspaces/{workspace_id}/workload/capacities/{user_id}` (optional `version`) |
| `clear_workload_capacity` | `DELETE /workspaces/{workspace_id}/workload/capacities/{user_id}` (destructive, confirm=true) |
| `list_project_templates` | `GET /workspaces/{workspace_id}/project-templates` (optional `include_archived`) |
| `get_project_template` | `GET /workspaces/{workspace_id}/project-templates/{template_id}` (snapshot included) |
| `create_project_template` | `POST /workspaces/{workspace_id}/project-templates` (snapshot a project) |
| `update_project_template` | `PATCH /workspaces/{workspace_id}/project-templates/{template_id}` |
| `delete_project_template` | `DELETE /workspaces/{workspace_id}/project-templates/{template_id}` (destructive, confirm=true) |
| `instantiate_project_template` | `POST /workspaces/{workspace_id}/project-templates/{template_id}/instantiate` (dates shifted; optional `Idempotency-Key`) |
| `list_task_templates` | `GET /workspaces/{workspace_id}/task-templates` (optional `include_archived`) |
| `get_task_template` | `GET /workspaces/{workspace_id}/task-templates/{template_id}` |
| `create_task_template` | `POST /workspaces/{workspace_id}/task-templates` |
| `update_task_template` | `PATCH /workspaces/{workspace_id}/task-templates/{template_id}` |
| `delete_task_template` | `DELETE /workspaces/{workspace_id}/task-templates/{template_id}` (destructive, confirm=true) |
| `instantiate_task_template` | `POST /projects/{project_id}/task-templates/{template_id}/instantiate` (optional `Idempotency-Key`) |
| `create_form` | `POST /projects/{project_id}/forms` (the public token is returned once) |
| `update_form` | `PATCH /projects/{project_id}/forms/{form_id}` (`fields` replaces the ordered list; `clear` nulls members) |
| `delete_form` | `DELETE /projects/{project_id}/forms/{form_id} (destructive, confirm=true)` |
| `regenerate_form_token` | `POST /projects/{project_id}/forms/{form_id}/token` (new token returned once) |
| `revoke_form_token` | `DELETE /projects/{project_id}/forms/{form_id}/token` |
| `submit_form` | `POST /projects/{project_id}/forms/{form_id}/submissions` (creates a task; optional base64 `attachments`) |

`import_project` takes the export document itself as the `export_document`
JSON object (no local file path, so it works when the server runs in a
container), an optional `user_map` object, and returns Dispatch's
`ProjectImportRead` report (`dry_run`, `valid`, `project`, `counts`,
`warnings`, `errors`, `id_map`). A dry run performs the full validation and
mapping without writing; a real import is one atomic transaction.
A document flagged `truncated: true` by `export_project` (its tasks/comments
cap) is rejected with `INVALID_INPUT` instead of importing a partial project:
raise `DISPATCH_MAX_ROWS` and re-export first. Large imports can exceed the
default `DISPATCH_TIMEOUT` (30s); raise it for big archives. The import
endpoint has no idempotency key, so a timed-out request may still have
committed -- check the workspace before retrying. When the client requests
progress, both import tools report staged progress around the single HTTP
call (which itself cannot be interrupted mid-flight).

Read tools default to `detail="detailed"`; pass `detail="concise"` for
compact list rows/objects (heavy rich-text JSON, nested collections and
empty fields omitted; ids/keys/dates/counts kept). Paginated list tools
default to `limit=20`, add a `hint` when `has_more` is true, and clamp
`limit` to `DISPATCH_MAX_ROWS`.

Endpoint pagination is not uniform, so list tools map `page`/`limit`
onto whatever each endpoint accepts: task, comment, workspace, member,
board and status lists use server-side `limit`/`offset` (`total_count`
is `null` there because the API sends no total; `has_more` comes from a
`limit + 1` probe), activity and the inbox walk their id cursors
(`after_id`/`before_id`) up to the requested page, search walks its
opaque `next_cursor` (its `limit` is clamped to the API's 50-row page
cap), and the remaining unpaginated lists (tags, attachments, saved
filters) are sliced client-side with a real `total_count`. There is no
single-board or single-status GET in the Dispatch API, so no `get_board`/
`get_status` tools exist. The server instructions tell the model to
discover workspaces/projects/tasks with `list_*`/`get_*` tools before
acting and never to invent IDs or keys.

## Live tests and evaluations

`evals/seed.py` creates a fixed fixture (workspace `mcp-eval`, project with
key prefix `EVAL`, tasks `EVAL-1`...`EVAL-3`) on a live Dispatch instance
and prints its IDs/keys;
`evals/dispatch.xml` holds ten read-only questions with answers verified
through the MCP tools against that fixture. The opt-in integration suite
(`tests/test_integration.py`, marker `integration`) exercises the read tools
against the same seeded instance plus one create/move/comment/delete
round-trip. Full steps: [`evals/README.md`](evals/README.md).

```powershell
$env:DISPATCH_URL = "http://127.0.0.1:8888"
$env:DISPATCH_API_TOKEN = "<write-scope token>"
uv run python evals/seed.py
$env:DISPATCH_INTEGRATION = "1"
$env:DISPATCH_READ_ONLY = "false"
uv run pytest -q -m integration
```

Tokens are passed only via the environment and are never printed by the
seed or the tests.

## Development

```bash
uv sync --group dev   # install deps into .venv
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q      # unit tests (httpx mocked, no network)
# from the Dispatch repo root (context must include clients/python):
docker build -f mcp/dispatch-mcp/Dockerfile -t dispatch-mcp:dev .
```

`dispatch_mcp.client` is a compatibility facade over the shared
`dispatch_client` package, which is a real dependency pinned exactly to `1.1.0`
with a transitional monorepo path source (`../../clients/python` in
`[tool.uv.sources]`). `uv sync` installs it from the checkout. Owner: Dispatch
repo maintainers (`@JakePeralta7`); removal trigger: once
`dispatch-client==1.1.0` is published to PyPI (tag-gated release), drop the
`[tool.uv.sources]` entry and re-lock so the exact pin resolves from PyPI.
Until then the image must be built from the Dispatch repo root so
`clients/python` is in the build context (`docker build -f
mcp/dispatch-mcp/Dockerfile -t dispatch-mcp:dev .`). There is no legacy
fallback client, and TLS verification cannot be disabled (`verify=False` is
rejected).

This subproject lives inside the Dispatch repo; commits are local-only on
the `dispatch-mcp` branch and nothing is published. See
[`../../docs/mcp.md`](../../docs/mcp.md), the
[Dispatch docs index](../../docs/README.md), and
[`CHANGELOG.md`](CHANGELOG.md) for the independent release notes.

## License

MIT (declared in `pyproject.toml`).
