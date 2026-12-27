# Architecture and repository boundaries

Dispatch is a local-only, self-hosted task-board / project-management app
(projects, boards, tasks with human keys like `DSP-123`, comments,
attachments, realtime change events). The repository is a federated
multi-artifact product repo: each subproject is independently buildable or
released and communicates only over public contracts (OpenAPI, package API,
MCP schema, DTOs), never by importing another subproject's internals or
sharing a database/table/volume/session cookie.

## Artifact boundaries

- `app/` is a flat single deployable Python server (`python -m app` ->
  `app/__main__.py` -> `create_app()` under uvicorn), not a distributable
  library; keep it flat (do not rename to `src/`).
- `alembic/` + `alembic.ini` at repo root are the single schema owner. Applied
  migrations are never edited; schema changes are new revisions.
- `contracts/openapi-v1.json` is the canonical committed API contract.
  Generated consumers (web types, Python client wire models, Android DTO
  guard, MCP surface) are refreshed from it in the same change; never
  hand-edit generated files.
- `web/` is the React SPA served by the backend; `clients/python/` is the
  independently released `dispatch-client` package; `mcp/dispatch-mcp/` is a
  standalone stdio MCP server; `android/` is the native Kotlin/Compose client.
  Each has its own manifest/tests and a nested `AGENTS.md`. Subproject docs
  and package READMEs remain the per-area references.

## Runtime and deployment shape

- One FastAPI app process serves the REST API, WebSocket realtime and the
  built web assets (`web/dist` when present), backed by PostgreSQL 19.
  Realtime uses an in-process event bus, so Compose pins a single replica
  (see [`conventions.md`](conventions.md)).
- Bootstrap deployment plumbing is environment-only (`app/config.py`); runtime
  product settings are UI-owned in PostgreSQL (see
  [`configuration.md`](configuration.md)).
- `compose.yaml`, `Dockerfile`, `.dockerignore` and `.env.example` define the
  root-context deployment; the MCP image is also built from the repo root
  while its `dispatch-client` path source exists (see [`mcp.md`](mcp.md)).
  Digest pins are deliberate and bumped deliberately, never floated.

## Sibling repositories worth copying from

Read sibling implementations, then write Dispatch code in this repo's own
patterns:

- `Plogger` — flat `app/` layout, `AGENTS.md` shape, verify/CI parity,
  logging/request-id middleware, trusted-proxy handling, single-process
  WebSocket rationale.
- `Ampy3` — pydantic-settings shape (trusted-proxies parsing, URL
  construction), Alembic-at-startup approach.
- `mcp-gateway` — Dockerfile `uv sync --frozen` builder pattern, per-boot
  setup-token standard, digest pinning.
- `Dossier` — `compose.yaml` `x-hardening`/`x-logging` anchors.
