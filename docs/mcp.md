# dispatch-mcp (MCP server)

`mcp/dispatch-mcp/` is a standalone stdio MCP server subproject wrapping the
Dispatch REST API (workspaces, projects, boards, statuses, tasks, comments,
search, inbox, saved filters, automations, approvals, dashboards, templates,
webhooks) for MCP clients such as coding assistants. It is independently
packaged and versioned; see [`../mcp/dispatch-mcp/README.md`](../mcp/dispatch-mcp/README.md),
[`../mcp/dispatch-mcp/AGENTS.md`](../mcp/dispatch-mcp/AGENTS.md) and
[`../mcp/dispatch-mcp/CHANGELOG.md`](../mcp/dispatch-mcp/CHANGELOG.md).

Read tools are always available, write tools register only with
`DISPATCH_READ_ONLY=false`, and destructive tools additionally require
`confirm=true`. The surface can be narrowed with
`DISPATCH_TOOLSETS`/`DISPATCH_TOOLS`; `search_tools` and `get_tool_details`
discover only exposed tools, list tools default to 20 rows with pagination
hints, read tools accept `detail="concise"`, and tool errors carry structured
`code`/`fields`/`retryable`/`hint` details.

## Path dependency transition

`dispatch-mcp` currently depends on `dispatch-client` with an exact pin
(`dispatch-client==1.1.0`) plus a transitional monorepo path source in
`pyproject.toml`:

```toml
[tool.uv.sources]
dispatch-client = { path = "../../clients/python" }
```

- **Owner:** Dispatch repo maintainers (`@JakePeralta7`).
- **Removal trigger:** remove the `[tool.uv.sources]` entry, refresh
  `uv.lock` and rebuild from the published PyPI package once
  `dispatch-client==1.1.0` is published (the tag-gated release workflow has
  run) and the exact pin resolves from PyPI. Keep the exact pin in
  `dependencies`.
- **Build context:** until the path source is removed, the MCP image must be
  built from the Dispatch repo root with `clients/python` in scope:
  `docker build -f mcp/dispatch-mcp/Dockerfile -t dispatch-mcp:dev .`
  (the Dockerfile copies `clients/python` into the builder layout). The
  release workflow uses `context: .` for the same reason.

The package README remains the configuration/tool reference; this page is the
subproject overview and docs-portal entry.
