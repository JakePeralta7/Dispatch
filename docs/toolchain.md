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
| `PostgreSQL image` | `postgres:18-alpine@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71` | `.github/workflows/ci.yml`, `compose.yaml` |
| `setup-uv action` | `v10.4.2@36300bab3f61b84e19f32b6bd26b7897f3c7e951` | `.github/workflows/ci.yml` |
| `setup-node action` | `v7.2.0@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce` | `.github/workflows/ci.yml` |
| `uv image (Dockerfile)` | `0.13.7` | `Dockerfile` |
| `ruff target` | `py314` | `pyproject.toml` `[tool.ruff]` |

The Python floor intentionally trails the runtime train: `requires-python` is a
compatibility promise for users, not the interpreter CI and the image run, and
ruff tracks the floor (`py314`) rather than the runtime.

## Exceptions

None. The `dispatch-client` setup-uv pin was aligned with the canonical
baseline, so the ledger is empty.

Per-app exceptions live here until `AGENTS.md` is free again.