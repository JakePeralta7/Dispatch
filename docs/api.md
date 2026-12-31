# API conventions

## Canonical contract and generated surfaces

The committed canonical API contract is `contracts/openapi-v1.json`. Export it
with `python -m app export-openapi` (or `uv run python -m app export-openapi`),
which prints `wrote <path>`. `python -m app export-openapi --check` prints
`<path> is up to date` when current and fails (exit 1, with the shared generic
stale hint on stderr) when the file is stale. Generated consumers are produced
from the same file and guarded by freshness checks:

- web types: `pnpm --dir web run gen:api` / `pnpm --dir web run check:api`
  writes and diffs `web/src/api/schema.d.ts` and
  `contracts/openapi-v1.json`;
- Python client wire models: `cd clients/python && uv run python
  scripts/generate_models.py` writes `src/dispatch_client/models/_generated.py`
  (`--check` verifies the committed file is current and reports shared
  stale/current status); `uv run python scripts/check_openapi_contract.py`
  cross-checks the registry against the contract (path parameters declared at
  either path-item or operation level are accepted);
- Android DTO contract guard: `OpenApiContractTest` reads
  `contracts/openapi-v1.json` plus `contract/consumed-api.json` in the JVM test
  suite.

Never hand-edit generated outputs or duplicate the contract per client; update
the contract and regenerate every consumer in the same change.

## Task updates require the current version

`PATCH /api/v1/tasks/{id}` and `POST /api/v1/tasks/{id}/move` require the
task's current `version` (optimistic concurrency): read it from a task
payload (`GET /api/v1/tasks/{id}` or a list/board response) and send it
back unchanged. Omitting `version`, sending it as null, or sending a stale
value fails with `409` (`version_conflict`, with the current version in
the `errors` entry for `version`) and changes nothing. Direct API clients that previously
omitted `version` must now fetch the task first and send its current
version with each patch/move.

## Task creation idempotency

Task creation (`POST /api/v1/projects/{project_id}/tasks`) accepts an optional
`Idempotency-Key` header (1-255 chars). The key is scoped per project + caller
+ endpoint and stored only as SHA-256 for 7 days (`task_idempotency`, migration
`0006`): a retry with the same key and body replays the stored 201 response with
`Idempotency-Replayed: true` and no second `task.created` activity; a different
body is 422 `idempotency_key_reused`, an in-flight claim is 409
`idempotency_in_progress`, and a malformed key is 400 `idempotency_key_invalid`.
Without the header nothing changes.

## Multiple assignees

Multiple assignees (E17, migration `0014`): `task_assignee` holds the full set
with exactly one primary row when non-empty. `Task.assignee_id` stays the
API-compatible primary and must mirror that row. PATCH `assignees[]` replaces
the set; `assignee_id` selects the primary, and alone keeps the legacy semantics
(non-null adds, null clears all). Subresource routes
`PUT/DELETE /tasks/{id}/assignees/{user_id}` and
`POST /tasks/{id}/assignees/{user_id}/primary` are idempotent and bump the
task version, so a stale version-checked PATCH conflicts instead of clobbering
them.
