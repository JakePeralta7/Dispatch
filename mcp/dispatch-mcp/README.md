# dispatch-mcp

An MCP server (stdio) for the Dispatch REST API. Connect your AI assistant
to a Dispatch instance to work with workspaces, projects, boards, statuses,
tasks, comments, tags, search, the inbox and saved filters through natural
language.

Single Python package, one HTTP client created at startup, configuration via
environment variables only. Built on the official MCP SDK
(low-level `mcp.server.MCPServer`) and `httpx`.

> **Safety model:** reads are always available. Write tools are only
> registered when `DISPATCH_READ_ONLY=false`. Destructive tools additionally
> require `confirm=true`, and every tool carries MCP annotations so clients
> can warn before mutating anything. These are defense-in-depth measures, not
> a substitute for access control in Dispatch: use a dedicated API token
> minted for this server.

## Configuration

| Variable              | Required | Default | Description                                              |
| --------------------- | -------- | ------- | -------------------------------------------------------- |
| `DISPATCH_URL`        | yes      | —       | Dispatch instance base URL, e.g. `http://127.0.0.1:8080` |
| `DISPATCH_API_TOKEN`  | yes      | —       | API token, sent as a Bearer header                       |
| `DISPATCH_TIMEOUT`    | no       | `30`    | HTTP request timeout, seconds                            |
| `DISPATCH_READ_ONLY`  | no       | `false` | `true` does not register any write tool                  |
| `DISPATCH_MAX_ROWS`   | no       | `100`   | Hard cap on rows returned by a paginated list tool       |

Missing `DISPATCH_URL`/`DISPATCH_API_TOKEN` or an invalid value aborts
startup with a clear error naming the variable. Booleans accept
`true/false/1/0/yes/no/on/off` (case-insensitive).
`.env.example` is the canonical list.

Mint a token in the Dispatch UI (`POST /auth/tokens`); it is sent as
`Authorization: Bearer <token>`. Bearer tokens are forbidden on Dispatch's
admin, setup and token-management endpoints, so this server deliberately
does not wrap those.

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
        "E:\\Git\\Dispatch\\mcp\\dispatch-mcp",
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

Dispatch has no remote registry, so this server is published nowhere: build
the image locally (`docker build -t dispatch-mcp:local .`) and register
that local image with mcp-gateway, pinned by digest in the gateway catalog.
The gateway launches the stdio server per client session; there is no HTTP
transport and no compose service inside this subproject (the target Dispatch
instance is the Dispatch repo's own compose stack).

## Result shapes

All requests are scoped to `{DISPATCH_URL}/api/v1`. Paginated list tools
accept `page`/`limit` and return a uniform envelope:

```json
{
  "items": [{"id": 1, "name": "Ops"}],
  "total_count": null,
  "returned_count": 1,
  "has_more": false,
  "next_page": null,
  "query_id": "abc123def456"
}
```

`limit` defaults to 50 and is clamped to `DISPATCH_MAX_ROWS`. When the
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

Failures are MCP tool errors with a code prefix: `INVALID_INPUT`,
`NOT_FOUND`, `AUTH_FAILED`, `FORBIDDEN`, `CONFLICT`, `RATE_LIMITED`,
`UPSTREAM_ERROR`, `READ_ONLY`, `CONFIRMATION_REQUIRED`, `CONFIG_ERROR`,
`HTTP_ERROR` or `INTERNAL_ERROR`. Dispatch's own `{code, message, fields}`
error detail is preserved in the message. Driver messages are redacted
before they reach the model; API tokens are never logged.

## Tools

Read tools registered so far (all `READ_ONLY`):

| Tool | Dispatch route |
| ---- | -------------- |
| `get_me` | `GET /auth/me` |
| `list_workspaces` | `GET /workspaces` |
| `get_workspace` | `GET /workspaces/{id}` |
| `list_workspace_members` | `GET /workspaces/{id}/members` |
| `list_projects` | `GET /projects`, or `GET /workspaces/{workspace_id}/projects` when `workspace_id` is given |
| `get_project` | `GET /projects/{id}` |
| `list_project_members` | `GET /projects/{id}/members` |
| `list_boards` | `GET /projects/{project_id}/boards` |
| `list_statuses` | `GET /projects/{project_id}/statuses` |

Tasks/comments/search/inbox/saved-filter reads and all write tools (behind
the `DISPATCH_READ_ONLY=false` gate) land in later tasks. There is no
single-board or single-status GET in the Dispatch API, so no `get_board`/
`get_status` tools exist. The server instructions tell the model to
discover workspaces/projects/tasks with `list_*`/`get_*` tools before
acting and never to invent IDs or keys.

## Development

```bash
uv sync --group dev   # install deps into .venv
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q      # unit tests (httpx mocked, no network)
docker build -t dispatch-mcp:dev .
```

This subproject lives inside the Dispatch repo; commits are local-only on
the `dispatch-mcp` branch and nothing is published.

## License

MIT (declared in `pyproject.toml`).
