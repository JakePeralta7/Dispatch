# AGENTS.md

Guidance for AI agents working on the dispatch-mcp codebase.

## Commands and verification tiers

- Install: `uv sync --group dev` (Python >= 3.14; creates `.venv`).
- `check` (edit loop): `uv run ruff check . && uv run ruff format --check . && uv run mypy src`.
- `check:commit`: the above plus `uv run pytest -q`.
- Local-wheel tier (pre-publish, dispatch-client path): build the wheel in
  the Dispatch repo's `clients/python` (`uv build --no-sources`), then from
  `mcp/dispatch-mcp`:
  `uv pip install --python .venv --no-deps ../../clients/python/dist/dispatch_client-1.0.0-py3-none-any.whl`
  and `uv run --no-sync pytest -q`. `uv run --no-sync python -c "import dispatch_mcp.server"`
  must also succeed. Without the wheel the same suite runs on the legacy
  fallback path; both runs must be green and the golden files identical.
  `pyproject.toml`/`uv.lock` deliberately do not declare the pin yet
  (operator-gated O3 after publication).
- `integration` tier (live, opt-in): seed a local Dispatch first
  (`uv run python evals/seed.py` with `DISPATCH_URL` + a write-scope
  `DISPATCH_API_TOKEN`), then `DISPATCH_INTEGRATION=1 uv run pytest -q -m integration`.
  The one write round-trip additionally requires `DISPATCH_READ_ONLY=false`
  explicitly; read tests run in either mode.
- Run: `uv run python -m dispatch_mcp` with `DISPATCH_URL` and
  `DISPATCH_API_TOKEN`. Logs go to stderr; stdout is MCP stdio only.
- Build image: `docker build -t dispatch-mcp:dev .`.
- `[tool.mypy]` in `pyproject.toml` targets Python 3.14; install deps
  (`uv sync --group dev`) before trusting editor "import could not be
  resolved" diagnostics.
- The dev shell is Windows PowerShell; prefer temp `.py` files over inline
  `python -c "..."` to avoid quoting problems.

## Layout / architecture

- `src/dispatch_mcp/runtime.py` — the single `MCPServer`, the injected
  `DispatchClient`, the `ContextVar` correlation ID, tool annotations
  (`READ_ONLY`, `WRITE_SAFE`, `WRITE_DESTRUCTIVE`), `DispatchMcpError`,
  `require_confirm`, `ensure_writes_allowed`, the log-safe argument/error
  helpers, and the `dispatch_errors` decorator. Helpers import this module;
  it imports no helpers, so there is no cycle.
- `src/dispatch_mcp/server.py` — `load_settings(env)` -> frozen `Settings`
  -> `create_client` -> stderr logging -> `register_helpers(read_only)` ->
  `mcp.run(transport="stdio")`. `api_token` is `field(repr=False)`.
- `src/dispatch_mcp/client.py` — the compatibility facade and the ONLY module
  that imports `httpx` (plus `runtime` for exception types). It exposes
  `DispatchClient` (`request`, `request_response`, `list_page`, `execute`,
  `close`), `create_transport`, `json_body`, `validate_page`,
  `pagination_params` and `list_page`. When `dispatch_client` is importable the
  facade is backed by the shared client; otherwise the original httpx
  implementation runs unchanged as the pre-publish fallback.
- `src/dispatch_mcp/operations.py` — the route table. Every helper route maps
  to a `dispatch-client` operation id (`Operations.*`); routes missing from the
  client's default table are appended with `OperationRegistry.extend(...)`.
  `operations.resolve(method, path)` is how the facade and `_shared` find the
  id, and `build_registry()` is the only function that imports
  `dispatch_client`.
- `src/dispatch_mcp/plugins.py` — `ReadOnlyGuard`, the consumer plugin that
  blocks writes at the client seam (validated by
  `PluginChain.build(required={"read_only_guard"})`). It is inert on the
  legacy fallback path, where `client.request_response` enforces the same gate.
- `src/dispatch_mcp/schema.py` — shared `Annotated` argument aliases
  (`WorkspaceId`, `ProjectId`, `BoardId`, `StatusId`, `TaskId`,
  `TaskKey`, `CommentId`, `TagId`, `UserId`, `Page`, `Limit`,
  `Confirm`) so descriptions and constraints live in one place.
- `src/dispatch_mcp/results.py` — `ListResult`, `DeletedResult`,
  `SuccessResult` TypedDicts. Returning these gives the SDK a real
  `outputSchema`.
- `src/dispatch_mcp/helpers/` — one module per domain plus `_shared.py`
  (`paged`, `one`, `write`, `deleted`, `success`). `_shared` resolves each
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
  `total_count`, `returned_count`, `has_more`, `next_page`, `query_id`.
- Errors are `{code, message, fields?}`; `fields` maps a field path to its
  validation messages. The client surfaces code+message+fields (redacted).
- Updates use `PATCH`; deletes return `204` with no body.
- Attachment upload/download and ALL admin/setup/token-management endpoints
  are deliberately excluded: binary payloads do not belong in tool results,
  and Dispatch Bearer tokens are forbidden on `/api/v1/admin/`,
  `/api/v1/setup/` and `/api/v1/auth/tokens` anyway. `/auth/me` IS
  included.

## Tool conventions

- Every tool has annotations: `READ_ONLY` for reads, `WRITE_SAFE` for
  non-destructive writes, `WRITE_DESTRUCTIVE` for deletes and similar.
- Destructive tools take `confirm: bool = False` and call
  `runtime.require_confirm(confirm, "<tool>")` before touching the client.
- Free-form update payloads use explicit keyword arguments, not `**kwargs`
  (which the SDK renders as one unusable string parameter).
- Tool docstrings are one line; parameter descriptions come from `schema.py`.
- Never log API tokens or request bodies. `runtime._safe_args` redacts by
  parameter name (`token`, `password`, `content`, `body`, `data`);
  add sensitive names to `runtime._SENSITIVE_KEY` if you introduce one.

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
  (default `100`).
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
  (`tests/golden/tools.json`: input/output schema, annotations, description)
  and the HTTP status -> error code mapping (`tests/golden/error_codes.json`).
  Both files are deterministic (sorted keys, no timestamps) and must not
  change between the fallback and dispatch-client runs. Regenerate
  `tools.json` only after an intentional tool-surface change:
  `python tests/test_golden_parity.py`.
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
3. Add a thin synchronous `@runtime.mcp.tool(annotations=...)` wrapper with a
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

Code and this instruction file win over Live docs; Live docs win over
`README.md` prose where they disagree. If you change a convention, change
this file in the same commit.

## Releasing

Dispatch is local-only with no remote: build `dispatch-mcp:local`, pin its
digest in the mcp-gateway catalog, and commit locally on the
`dispatch-mcp` branch. Nothing is pushed or published. Bump `version` in
`pyproject.toml` and `_version.py` together for a release.
