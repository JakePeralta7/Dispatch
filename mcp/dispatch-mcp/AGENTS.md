# AGENTS.md

Guidance for AI agents working on the dispatch-mcp codebase.

## Commands and verification tiers

- Install: `uv sync --group dev` (Python >= 3.14; creates `.venv`).
- `check` (edit loop): `uv run ruff check . && uv run ruff format --check . && uv run mypy src`.
- `check:commit`: the above plus `uv run pytest -q`.
- `dispatch-client` is a real dependency pinned exactly to `1.1.0` with a
  transient monorepo path source (`../../clients/python` in
  `[tool.uv.sources]`); `uv sync` installs it from the checkout. Transition:
  owner is the Dispatch repo maintainers (`@JakePeralta7`); removal trigger is
  publishing `dispatch-client==1.1.0` to PyPI (via the tag-gated client
  release) and then dropping the `[tool.uv.sources]` entry and re-locking so
  the exact pin resolves from PyPI. Until then the MCP image must be built
  from the Dispatch repo root so `clients/python` is inside the build context.
  There is no legacy fallback: the suite always runs against the shared
  client. TLS verification cannot be disabled: `verify=False` is rejected by
  the facade and `create_transport`. A custom CA bundle may be configured
  explicitly with `DISPATCH_CA_BUNDLE` (or the standard gateway-injected
  `SSL_CERT_FILE` fallback, precedence in that order); when set, the path must
  exist and is loaded into a verifying `ssl.create_default_context(cafile=...)`
  passed via an explicit `httpx.HTTPTransport` (hostname/CERT_REQUIRED on,
  `trust_env=False` preserved) so only the configured bundle is trusted.
- `integration` tier (live, opt-in): seed a local Dispatch first
  (`uv run python evals/seed.py` with `DISPATCH_URL` + a write-scope
  `DISPATCH_API_TOKEN`), then `DISPATCH_INTEGRATION=1 uv run pytest -q -m integration`.
  The one write round-trip additionally requires `DISPATCH_READ_ONLY=false`
  explicitly; read tests run in either mode.
- Run: `uv run python -m dispatch_mcp` with `DISPATCH_URL` and
  `DISPATCH_API_TOKEN`. Logs go to stderr; stdout is MCP stdio only.
- Structural evals (no live server, real in-process MCP surface over the fake
  HTTP client): `uv run python evals/structural.py`. The live Q&A set is
  `evals/dispatch.xml` (needs a seeded instance; see `evals/README.md`).
- Build image from the Dispatch repo root (the context must include
  `clients/python` for the path dependency):
  `docker build -f mcp/dispatch-mcp/Dockerfile -t dispatch-mcp:dev .`.
- `[tool.mypy]` in `pyproject.toml` targets Python 3.14; install deps
  (`uv sync --group dev`) before trusting editor "import could not be
  resolved" diagnostics.
- The dev shell is Windows PowerShell; prefer temp `.py` files over inline
  `python -c "..."` to avoid quoting problems.

## Layout / architecture

- `src/dispatch_mcp/runtime.py` — the single `MCPServer`, the injected
  `DispatchClient`, the `ContextVar` correlation ID (`correlation_scope`
  reuses an outer ID so a tool wrapper and its `dispatch_errors` helper share
  one `query_id`), tool annotations (`READ_ONLY`, `WRITE_SAFE`,
  `WRITE_SAFE_IDEMPOTENT`, `WRITE_DESTRUCTIVE`,
  `WRITE_DESTRUCTIVE_IDEMPOTENT`), the `tool()` registration wrapper (title,
  strict input schema, untrusted-content fencing, async support, per-tool
  metrics), the process-local metric registry (`metrics_snapshot`/
  `reset_metrics`), progress/cancellation helpers (`report_progress`,
  `progress_message`, `cancellation_requested`), `DispatchMcpError`,
  `require_confirm`, `ensure_writes_allowed`, the log-safe argument/error
  helpers, and the `dispatch_errors` decorator. Helpers import this module;
  it imports no helpers, so there is no cycle.
- `src/dispatch_mcp/toolsets.py` — the tool -> domain-toolset catalog
  (`core`, `workspaces`, `projects`, `boards`, `statuses`, `tasks`,
  `comments`, `custom_fields`, `templates`, `saved_filters`, `search`,
  `inbox`, `notifications`, `dashboards`, `approvals`, `automations`,
  `webhooks`, `export`), plus
  `DISPATCH_TOOLSETS`/`DISPATCH_TOOLS` parsing and scope checks. The
  canonical sorted order is `TOOLSETS`; every published list (tools,
  resources, templates, prompts, search hits) is deterministically sorted.
- `src/dispatch_mcp/outputs.py` — maps every tool to a typed output schema
  (shared `dispatch_client.models` wire models, typed list envelopes,
  dry-run/delete envelopes and composed export TypedDicts). Concise-capable
  read tools drop root `required` because concise omits fields.
- `src/dispatch_mcp/context.py` — static read-only MCP resources
  (`dispatch://guides/{tools,workflows,errors}`), dynamic read-only resource
  templates backed by Dispatch reads (`dispatch://workspaces/{id}`,
  `dispatch://projects/{id}`, `dispatch://projects/{id}/tasks`,
  `dispatch://projects/{id}/export`, `dispatch://tasks/{id}`,
  `dispatch://saved-filters/{id}`; same 404/403 visibility, gated per
  backing tool, untrusted-fenced) and user prompts (`triage_inbox`,
  `project_review`, `standup_summary`, `draft_task`).
  `RESOURCE_TEMPLATE_TOOLS` maps each template to the exact tool that backs
  and gates it.
- `src/dispatch_mcp/helpers/meta.py` — `search_tools` and
  `get_tool_details` over the exposed tool catalog (`untrusted=False`:
  definitions are static server content, not user data).
- `src/dispatch_mcp/trust.py` — untrusted-content delimiting
  (`<untrusted-dispatch-content>`): the `tool()` wrapper fences plain-text
  content fields (`title`/`task_title`/`other_title`, `description_text`,
  `body_text`, `name`, `description`), string leaves under
  `changes`/`custom_fields`/`criteria`, and the `text` leaves of rich-text
  `description_json`/`body_json` documents (structure keys stay intact), and
  unfences tool arguments before a write.
- `src/dispatch_mcp/safety.py` — dry-run `Plan` objects and HMAC `plan_token`
  issue/verify for destructive tools (per-process secret, 10-minute TTL).
- `src/dispatch_mcp/idempotency.py` — the bounded in-process replay cache
  behind `idempotency_key` on create tools that have no API-side support
  (`create_task` forwards the key to Dispatch instead).
- `src/dispatch_mcp/server.py` — `load_settings(env)` -> frozen `Settings`
  -> `create_client` -> stderr logging -> `register_helpers(read_only)` ->
  `mcp.run(transport="stdio")`. `api_token` is `field(repr=False)`.
- `src/dispatch_mcp/client.py` — the compatibility facade over the shared
  `dispatch_client` package. It exposes `DispatchClient` (`request`,
  `request_response`, `list_page`, `execute`, `close`), `create_transport`,
  `json_body`, `validate_page`, `pagination_params` and `list_page`. The
  shared client is the only backend; `httpx` stays imported for the
  httpx-shaped compatibility response.
- `src/dispatch_mcp/operations.py` — the route table, derived from the
  `dispatch-client` registry: the client's default table plus the MCP-only
  routes declared in `_EXTENSION_ROUTES` and appended with
  `OperationRegistry.extend(...)`. Every helper route maps to an operation id
  (`Operations.*`); `operations.resolve(method, path)` is how the facade and
  `_shared` find it.
- `src/dispatch_mcp/plugins.py` — the consumer plugins: `ReadOnlyGuard`
  blocks writes at the client seam (validated by
  `PluginChain.build(required={"read_only_guard"})`; allowlists only the
  non-mutating `automation_rules.dry_run` POST via
  `READ_ONLY_SAFE_POST_OPERATIONS`), and
  `MultipartContentType` restores the multipart Content-Type/boundary for the
  raw-body import request.
- `src/dispatch_mcp/multipart.py` — dependency-free `multipart/form-data`
  encoder used by the one multipart endpoint (`POST /projects/import`).
- `src/dispatch_mcp/schema.py` — shared `Annotated` argument aliases
  (`WorkspaceId`, `ProjectId`, `BoardId`, `StatusId`, `TaskId`,
  `TaskKey`, `CommentId`, `TagId`, `UserId`, `Page`, `Limit`,
  `Confirm`) so descriptions and constraints live in one place.
- `src/dispatch_mcp/results.py` — `ListResult`, `DeletedResult`,
  `SuccessResult` TypedDicts. Returning these gives the SDK a real
  `outputSchema`.
- `src/dispatch_mcp/helpers/` — one module per domain plus `_shared.py`
  (`paged`, `one`, `write`, `deleted`, `success`, `upload`). `_shared` resolves each
  route through `operations.resolve` and calls `client.execute(<operation
  id>, ...)`, so a domain helper executes an operation instead of building
  an HTTP request. Domain modules land incrementally;
  `register_writes()` is the write-registration entry point.
- Read tools register when `dispatch_mcp.helpers` is imported. Write tools
  register through `helpers.register_writes()`, called by
  `server.register_helpers` only after settings load and only when
  `DISPATCH_READ_ONLY` is false. **Never** call write registration at module
  import time, and never copy `runtime.READ_ONLY_MODE` into a helper module:
  that is how the old code silently ignored read-only mode.

## Dispatch API conventions

- Base path is `{DISPATCH_URL}/api/v1`; `DispatchClient` appends `/api/v1`
  when the configured URL does not already end with it, and sends the token
  as `Authorization: Bearer ...`.
- List endpoints return `Items[...]`: `{"items": [...]}` with no total.
  `client.list_page` unwraps that (and bare arrays) into the standard
  envelope; `total_count` prefers `x-total-count`, then a body
  `total_count`, else `null`.
- Pagination is not uniform in Dispatch: many lists return everything, task
  lists take `limit`/`offset`, activity takes `limit`/`after_id`. Pass
  through whatever the endpoint actually accepts (check `app/api/` in the
  Dispatch repo) — the page/limit probe in `list_page` relies on the server
  honouring `limit`.
- Paginated list tools request `limit + 1` rows and return `items`,
  `total_count`, `returned_count`, `has_more`, `next_page`, `query_id`
  and (when `has_more`) a `hint` pointing at the next page/cap/concise
  mode. Default list limit is `DEFAULT_LIST_LIMIT = 20`; cap stays
  `DISPATCH_MAX_ROWS` (default 100).
- Errors are the canonical RFC 9457 problem envelope
  (`application/problem+json`): `code`, `detail` (message), optional `title`,
  `errors` (`[{field, code, detail}]`) and `request_id`. The shared client
  parses it once; its `fields` view groups `errors` by field. Legacy
  `message`/`fields` members are ignored.
- Updates use `PATCH`; deletes return `204` with no body.
- Attachment upload/download and ALL admin/setup/token-management endpoints
  are deliberately excluded: binary payloads do not belong in tool results,
  and Dispatch Bearer tokens are forbidden on `/api/v1/admin/`,
  `/api/v1/setup/` and `/api/v1/auth/tokens` anyway. `/auth/me` IS
  included.

## Tool conventions

- Register every tool with `@runtime.tool(annotations=...)`, never
  `runtime.mcp.tool` directly: the wrapper adds the human `title`, the strict
  input schema (`additionalProperties: false`), the typed output schema from
  `outputs.py` and the untrusted-content fencing. Pass `untrusted=False` only
  for verbatim data exports that must round-trip (`export_project`) and
  static server-authored meta-tool definitions.
- Read tools take `detail: Detail = "detailed"`; when the caller passes
  `detail="concise"` the wrapper compacts the result (`results.compact_result`)
  before fencing. Export tools and discovery meta-tools are excluded.
- Tool definitions live in the catalog (`toolsets.TOOL_TOOLSET`); update it
  (and README/test sets) whenever you add or rename a tool. The runtime
  `_DispatchMCPServer` filters `tools/list` and `tools/call` by the
  configured scope and returns structured tool errors (see below).
- Annotations must be honest: `READ_ONLY` for reads,
  `WRITE_SAFE`/`WRITE_SAFE_IDEMPOTENT` for non-destructive writes,
  `WRITE_DESTRUCTIVE`/`WRITE_DESTRUCTIVE_IDEMPOTENT` for deletes and similar.
  `open_world_hint` is false everywhere (one closed Dispatch instance).
- Destructive tools take `confirm: bool = False`, `dry_run: bool = False` and
  `plan_token: str | None = None`, and call
  `_shared.destructive_gate(...)` before touching the client. `confirm` is a
  second gate, never human approval: the dry run returns the plan + token.
- Update tools call `_shared.require_mutable(...)` (a PATCH with no mutable
  field is an error) and accept `expected_updated_at` where the resource
  exposes it; tasks keep Dispatch's `version`.
- Create-style tools accept `idempotency_key` (including
  `import_project`/`duplicate_task`): `create_task` forwards it to the API,
  the rest go through `idempotency.run(...)` (single-flight, bounded,
  process-local).
- Free-form update payloads use explicit keyword arguments, not `**kwargs`
  (which the SDK renders as one unusable string parameter).
- Tool docstrings are one line (confusable pairs include purpose, when not
  to use and the related tool); parameter descriptions come from `schema.py`.
- Never log API tokens or request bodies. `runtime._safe_args` redacts by
  parameter name (`token`, `password`, `content`, `body`, `data`);
  add sensitive names to `runtime._SENSITIVE_KEY` if you introduce one.
- Long-running tools (imports/exports) may be async: take `ctx: Context` and
  report staged progress with `runtime.report_progress` (a no-op without a
  client progress token), and run the blocking client call with
  `anyio.to_thread.run_sync`. Multi-step loops check
  `runtime.cancellation_requested` between steps. Note that the SDK
  interrupts the request on `notifications/cancelled` (the spec forbids a
  response afterwards), so a cancelled call's partial result is not
  delivered; document cancellation as "stops work", not "returns partial".
  Progress is best-effort and must never change the result shape or fail
  the call.
- Metrics are recorded by the `tool()` wrapper (no arguments or result
  content); keep `runtime.metrics_snapshot()` bounded and reset it in tests.

## Error handling

- Decorate every `do_*` helper with `@runtime.dispatch_errors` so failures
  become coded `ToolError`s. Confirmation errors raised in a tool wrapper
  are already `DispatchMcpError` (a `ToolError`), so they pass through
  unchanged.
- Raise `runtime.DispatchMcpError(code, message)` for anticipated failures.
  Codes: `INVALID_INPUT`, `AUTH_FAILED`, `FORBIDDEN`, `NOT_FOUND`,
  `CONFLICT`, `RATE_LIMITED`, `UPSTREAM_ERROR`, `HTTP_ERROR`,
  `READ_ONLY`, `CONFIRMATION_REQUIRED`, `CONFIG_ERROR`,
  `INTERNAL_ERROR`. HTTP status maps to this table: 400 INVALID_INPUT,
  401 AUTH_FAILED, 403 FORBIDDEN, 404 NOT_FOUND, 409 CONFLICT,
  422 INVALID_INPUT, 429 RATE_LIMITED, else HTTP_ERROR.
- `DispatchMcpError` also carries `fields`, `hint`, `retryable`,
  `retry_after_seconds` and `query_id`. The server's `_handle_call_tool`
  returns `CallToolResult(is_error=True, structuredContent={code, message,
  retryable, hint, fields?, retry_after_seconds?, query_id?})`; direct
  `mcp.call_tool` still raises the coded error. Keep direct helper tests
  asserting messages/codes.
- The decorator sets and resets the correlation ID, logs safe arguments, and
  redacts credentials from messages. A plain `RuntimeError` reaches the
  model as a generic "Error executing tool <name>", so never raise one from
  a helper.

## Config / env conventions

- `.env.example` is the canonical list. `load_settings(env)` accepts a mapping
  so tests do not monkeypatch `os.environ`.
- Required: `DISPATCH_URL` + `DISPATCH_API_TOKEN`. Optional:
  `DISPATCH_TIMEOUT` (default `30`), `DISPATCH_READ_ONLY` (default
  `true`; writes require an explicit `false`), `DISPATCH_MAX_ROWS`
  (default `100`), `DISPATCH_TOOLSETS` (comma-separated toolset allow-list,
  `all`/unset = all), `DISPATCH_TOOLS` (comma-separated exact tool names,
  intersected with toolsets; meta-tools stay available). Unknown toolset
  entries abort with the valid toolset list; unknown tool names abort with
  bounded close/substring suggestions. `server.register_helpers` takes optional
  `toolset_filter`/`tool_filter` keywords and applies them via
  `runtime.configure_tool_scope`.
- Booleans accept `true/false/1/0/yes/no/on/off` (case-insensitive); invalid
  values abort startup naming the variable.

## Testing rules

- No network calls in unit tests. `tests/fakes.py` provides `FakeClient`,
  `make_response`, `make_settings` and `call_tool`; `tests/conftest.py`
  clears the injected client and resets runtime flags after every test.
- `tests/test_client.py` uses respx against a real `DispatchClient` (base
  URL join, Bearer header, error mapping, envelope unwrap, write gate,
  pagination validation) plus the `_shared` wrappers against `FakeClient`.
- Domain tests call `do_*` helpers directly with a recording client and
  assert request path/params plus result shaping.
- `tests/test_runtime.py` covers error codes, redaction, correlation IDs,
  the write/confirm gates, annotations and server metadata.
- `tests/test_golden_parity.py` pins the MCP tool surface
  (`tests/golden/tools.json`: title, input/output schema, annotations,
  description), the deterministic tool order
  (`tests/golden/tool_order.json`, sorted by name), the context surface
  (`tests/golden/context_surface.json`: resources, resource templates and
  prompts) and the HTTP status -> error code mapping
  (`tests/golden/error_codes.json`). All files are deterministic (sorted
  keys, no timestamps). Regenerate the three MCP-surface files only after an
  intentional surface change: `python tests/test_golden_parity.py`.
- `tests/test_m2_context.py` covers M2: default limits/pagination hints,
  concise/detailed projection, typed output schemas, toolset/tool filters,
  meta discovery tools, structured error details, wire error results,
  resources and prompts.
- `tests/test_m3_ops.py` covers M3: deterministic ordering (independent of
  registration order), progress notifications and cancellation/fallback for
  long import/export tools, per-tool metrics (`query_id`, rows, truncation,
  error codes) and the dynamic resource surface (scope, 404/403, fencing,
  unknown URIs) plus the new prompts.
- `tests/test_hardening.py` covers the M1 safety behavior (dry-run previews
  for every destructive tool, plan-token apply/conflict, trust fencing,
  expected_updated_at, version-conflict state, idempotency replay);
  `tests/test_safety.py` unit-tests the plan tokens and the replay cache.
- `tests/test_integration.py` (marker `integration`, skipped unless
  `DISPATCH_INTEGRATION=1`) runs against the seeded live fixture from
  `evals/seed.py`, discovering rows by slug/key prefix — never hardcode IDs.
  It calls `do_*` helpers directly (no write registration), and
  `tests/conftest.py` resets the runtime client/flags around every test, so
  the write round-trip re-enables writes itself via `runtime.set_read_only(False)`.

## Add a new tool (recipe)

1. Add a `do_<tool>(client, ...)` helper in the right domain module; for
   lists use `_shared.paged`, for one object `_shared.one`, for mutations
   `_shared.write`/`deleted`.
2. Validate identifiers through the `schema.py` aliases and page bounds
   through `paged`/`validate_page`.
3. Add a thin synchronous `@runtime.tool(annotations=...)` wrapper with a
   one-line docstring. Reads are module-level; writes go inside
   `helpers.register_writes()` wiring, never at import time.
4. Destructive tools take `confirm: Confirm = False` and call
   `runtime.require_confirm`.
5. Add a helper test and update the README tool table.
6. Run `uv run pytest -q`, then the full `check:commit` tier.

## Docs index

| Doc | Trust | Consult when |
| --- | --- | --- |
| `README.md` | Live | Configuring the server, result envelopes |
| `.env.example` | Live | Adding or renaming an environment variable |
| `pyproject.toml` | Live | Dependencies, scripts, Python version |
| `AGENTS.md` | Live | Commands, layout, conventions, verification tiers |
| `CHANGELOG.md` | Live | Independent `dispatch-mcp` release notes |
| `../../docs/mcp.md` | Live | Subproject overview and path-dependency transition |
| `../../docs/README.md` | Live | Dispatch documentation index |

Code and this instruction file win over Live docs; Live docs win over
`README.md` prose where they disagree. If you change a convention, change
this file in the same commit.

## Releasing

Publishing is CI-owned: a push to `main` that touches `mcp/dispatch-mcp/**`
(or `clients/python/**`) runs `.github/workflows/release.yml`, which gates on
the full CI workflow and then pushes `ghcr.io/jakeperalta7/dispatch-mcp` tags
`latest`, `<version>` and `sha-<commit>`. The `<version>` tag is immutable:
the workflow never overwrites it; when it already exists the image publish is
skipped (graceful no-op) and registry inspect errors still fail closed, so
every publishable change must bump the version first. There are no git release
tags.

To release: bump `version` in `pyproject.toml`, `_version.py`, the
server-metadata assertion in `tests/test_runtime.py`, and the two version
literals in `.github/workflows/release.yml` (the immutable-tag gate and the
build-push tags); refresh `uv.lock` (`uv lock`) and the `CHANGELOG.md` note
(`mcp/dispatch-mcp/CHANGELOG.md`; root `CHANGELOG.md` stays the umbrella); run
the `check:commit` tier; then merge to `main`. `tests/test_release_workflow.py`
fails if the workflow literals drift from `pyproject.toml`.
