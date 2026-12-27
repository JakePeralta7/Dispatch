# Toolchain baseline

Dispatch's toolchain trains and pin exceptions live in this one document.
The two tables below are the single source of truth parsed by
`tests/test_version_trains.py`: a pin bump updates the workflow, Dockerfile or
compose value and this document in the same commit.

## Baseline

| Tool | Baseline | Enforced by |
| --- | --- | --- |
| `Python runtime` | `3.15` | `.github/workflows/ci.yml`, `Dockerfile` |
| `Python floor` | `>=3.14` | `pyproject.toml` `requires-python` |
| `Node runtime` | `26` | `.github/workflows/ci.yml`, `Dockerfile` |
| `pnpm` | `12.21.0` | `.github/workflows/ci.yml`, `web/package.json`, `Dockerfile` |
| `PostgreSQL image` | `postgres:19-alpine@sha256:6b82e2d3451fb17269ec8993e3aaad8e02f8d729c8c207a0a3cb83a3e938b6b8` | `.github/workflows/ci.yml`, `compose.yaml` |
| `setup-uv action` | `v10.4.2@36300bab3f61b84e19f32b6bd26b7897f3c7e951` | `.github/workflows/ci.yml` |
| `setup-node action` | `v7.2.0@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce` | `.github/workflows/ci.yml` |
| `setup-java action` | `v4.9.1@cf277c60eb25467037889841efdb72551f06f6c3` | `.github/workflows/ci.yml` |
| `setup-android action` | `v3.2.2@9fc6c4e9069bf8d3d10b2204b1fb8f6ef7065407` | `.github/workflows/ci.yml` |
| `setup-gradle action` | `v4.4.3@ed408507eac070d1f99cc633dbcf757c94c7933a` | `.github/workflows/ci.yml` |
| `uv image (Dockerfile)` | `0.13.7` | `Dockerfile` |
| `ruff target` | `py314` | `pyproject.toml` `[tool.ruff]` |

The Python floor intentionally trails the runtime train: `requires-python` is a
compatibility promise for users, not the interpreter CI and the image run, and
ruff tracks the floor (`py314`) rather than the runtime.

## Exceptions

None. The `dispatch-client` setup-uv pin was aligned with the canonical
baseline, so the ledger is empty.

Per-app exceptions live here; `AGENTS.md` links to this ledger instead of
duplicating it.

## Dependency automation

Dependency updates are configured in `.github/dependabot.yml`: uv for the
three lockfiles (`/`, `/clients/python`, `/mcp/dispatch-mcp`);
`dispatch-mcp-python` and `dispatch-client-python` subproject groups; npm for
`/web`; Docker for `/` and `/mcp/dispatch-mcp`; docker-compose;
github-actions; gitsubmodule; and gradle for `/android`. There is no Renovate
config; the canonical Renovate groups in the hub doc apply only if this repo
migrates.
