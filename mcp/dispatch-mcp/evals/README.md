# Evaluations

`dispatch.xml` contains ten read-only questions over the seeded fixture that
`seed.py` creates on a local Dispatch instance. Every answer was solved by
hand through the MCP tools (stdio, read-only mode) against the seeded
instance; answers are stable string-comparable values (task keys, counts,
names, categories).

## Untrusted-content fencing (EAB-106)

Tool output now fences user-authored plain text as
`<untrusted-dispatch-content>...</untrusted-dispatch-content>` (task titles,
comment bodies, names, activity changes, ...). The answers in `dispatch.xml`
were recorded before that change, so when re-running them strip one fence
layer before comparing (compare the inner text), or compare on the answer
substring rather than the whole tool payload. The eval set was not re-run
against a live instance in the EAB-106 change: it needs a seeded Dispatch
server and a token.

## Tool selection and context (EAB-107 / M2)

The surface now exposes `search_tools`/`get_tool_details`, defaults list
limits to 20 with a next-page `hint`, supports `detail="concise"` on read
tools, and can be narrowed with `DISPATCH_TOOLSETS`/`DISPATCH_TOOLS`.
The ten recorded read-only answers in `dispatch.xml` remain valid; the eval
runner was not re-run in M2 because it needs a live seeded Dispatch instance.
Structured error payloads (`code`, `fields`, `retryable`, `hint`) are
covered by unit/contract tests instead. The EAB-91 automation tools (17
tools, `automations` toolset) and the EAB-103 approval tools (5 tools,
`approvals` toolset) are included in the typed catalog, detail mode, scoping
and discovery tests.

## Start the fixture

Run Dispatch from the Dispatch repo root (`docker compose up -d`) and use a
write-scope API token for a user who may create workspaces. Mint the token in
the Dispatch UI, or — for a throwaway local test user — inside the app
container with Dispatch's own code: create the `User` row the way
`app/cli.py` does (`hash_password` from `app/auth/passwords.py`) and mint the
token with `app/auth/tokens.py` (`generate_token` / `hash_token` /
`normalize_scopes(["read", "write"])`). Keep the plaintext in the
`DISPATCH_API_TOKEN` environment variable only — never print it to a log,
a report, or a commit.

```powershell
$env:DISPATCH_URL = "http://127.0.0.1:8888"
$env:DISPATCH_API_TOKEN = "<write-scope token>"
uv run python evals/seed.py
```

The script is idempotent: it looks up the `mcp-eval` workspace, the `EVAL`
project, its boards/statuses/tags/tasks/comments by slug, key prefix, name
and title, and only creates what is missing (so task keys `EVAL-1`... stay
stable across runs). It prints the assigned IDs/keys and never the token.

## Run the server against it

```powershell
$env:DISPATCH_URL = "http://127.0.0.1:8888"
$env:DISPATCH_API_TOKEN = "<token>"
$env:DISPATCH_READ_ONLY = "true"
uv run python -m dispatch_mcp
```

Use the evaluation runner from the MCP builder skill, or answer the questions
manually with `list_workspaces`, `list_projects`, `list_tasks`,
`get_task_by_key`, `list_task_comments`, `get_task`, `list_boards`,
`list_statuses`, `list_tags` and `search`. Every answer is stable for the
seeded fixture.

## Live integration checks

The same fixture backs the opt-in integration suite (`tests/test_integration.py`).
Tests discover the fixture by slug/key prefix — no IDs are hardcoded — and the
single write round-trip creates a throwaway task, moves and comments on it,
then deletes it (deleted tasks leave the seeded counts unchanged):

```powershell
$env:DISPATCH_INTEGRATION = "1"
$env:DISPATCH_READ_ONLY = "false"
uv run pytest -q -m integration
```

The read tests also pass with `DISPATCH_READ_ONLY=true`; the write round-trip
test is skipped unless `DISPATCH_READ_ONLY` is explicitly `false`.