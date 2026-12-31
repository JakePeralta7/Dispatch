# AGENTS.md

Guidance for AI agents working on `dispatch-client` (`clients/python`). The
repo-wide docs index is [`../../docs/README.md`](../../docs/README.md); the
canonical contract/generated-surface rules are in
[`../../docs/api.md`](../../docs/api.md).

## This is an independent uv project

`clients/python` has its own `pyproject.toml`, `uv.lock` and `.venv`, exactly
like `mcp/dispatch-mcp`. It is **not** a uv workspace member: do not add
`[tool.uv.workspace]` anywhere, and run uv commands from this directory.

## Commands

- Install: `uv sync --group dev` (Python >= 3.14).
- Lock: `uv lock` (commit `uv.lock`).
- Lint/format: `uv run ruff check .` and `uv run ruff format --check .`.
- Types: `uv run mypy src`.
- Layering: `uv run lint-imports` (contracts live in `[tool.importlinter]`).
- Registry: `uv run python -m dispatch_client.registry --check` prints the
  operation table and validates it.
- API contract: `uv run python scripts/check_openapi_contract.py` cross-checks
  the registry against `contracts/openapi-v1.json` (registered-but-missing is a failure,
  snapshot-but-unregistered is a warning).
- Tests: `uv run pytest -q` (no network, no real sleeps).
- Regenerate wire models: `uv run python scripts/generate_models.py`; add
  `--check` to verify freshness without rewriting. Commit the result and keep
  `git diff --exit-code -- src/dispatch_client/models/_generated.py` clean.
- Inspect built distributions: `uv run quoin-check-wheel` (after
  `uv build --no-sources`) validates the wheel and sdist shape/metadata.
- Build: `uv build --no-sources`.

## Layout

- `src/dispatch_client/models/` -- generated wire models only (`_generated.py`
  comes from `contracts/openapi-v1.json`; never hand-edit it). `tasks.py` re-exports the
  task models.
- `src/dispatch_client/errors.py` -- the error hierarchy and the single
  envelope parser.
- `src/dispatch_client/transport.py` -- protocols, httpx implementations,
  timeouts and base-URL normalization.
- `src/dispatch_client/retry.py` -- retry classification and backoff policy.
- `src/dispatch_client/pagination.py` -- `Page[T]` and capped iteration.
- `src/dispatch_client/registry.py` -- `Operation`, `OperationRegistry`, scope
  and idempotency enums, validation and the `--check` CLI.
- `src/dispatch_client/operations.py` -- the default operation table as data.
- `src/dispatch_client/executor.py` -- operation resolution, plugin pipeline,
  retry owner, circuit breaker, typed `OperationResult`/error mapping.
- `src/dispatch_client/plugins/` -- `base.py` (protocol, contexts, ordered
  chain) and `builtin/` (six plugins: auth, correlation, idempotency,
  redaction, telemetry, url_guard).
- `src/dispatch_client/resources/` -- typed methods that only call
  `executor.execute(operation_id, ...)`; each class declares `operation_ids`.
- `src/dispatch_client/client.py` -- `DispatchClient` / `AsyncDispatchClient`.
- `src/dispatch_client/testing.py` -- fake transports for consumers' tests.
- `scripts/generate_models.py` -- reads `../../contracts/openapi-v1.json`, writes
  `models/_generated.py`; generic invocation/formatting/freshness come from
  `quoin_devtools.client`.
- `scripts/check_openapi_contract.py` -- registry vs `contracts/openapi-v1.json`
  coverage, path parameters and model/required-field checks via shared
  `quoin_devtools.client` helpers.

Layering (enforced by import-linter): models at the bottom, then errors,
transport, registry/plugins/pagination, executor, resources, client. `models`
never imports the rest of the package; `plugins` never imports `transport`.

## Conventions

- Never import the Dispatch server (`app`), `dispatch_mcp` or any Ampy3
  module: the client talks to a URL, never to in-process server code.
- No network and no sleeps in unit tests; use `tests/fakes.py` and
  `dispatch_client.testing`.
- TLS verification is always on and redirects are always off; do not add a
  switch for either.
- Keep the one-version-source rule: `version` lives in `pyproject.toml`, and
  `dispatch_client.__version__` reads the installed metadata.

## Releasing

Releases are tag-gated (`dispatch-client-v<version>`) and published to PyPI
with Trusted Publishing after the `pypi-dispatch-client` environment is
approved; there is no API token anywhere. The workflow is
`.github/workflows/publish-dispatch-client.yml`: it gates on the reusable
`ci.yml`, rebuilds the wheel from the tag (`uv build --no-sources`), checks the
tag against `pyproject.toml`'s `version` and inspects the built wheel/sdist
with the pinned `quoin-check-wheel` CLI, uploads the artifact, and publishes it
from an environment-protected job that never checks out source. The tag must match `pyproject.toml`'s `version`. SemVer:
the client major equals the API path major, minor adds operations, patch
fixes. Never delete a release -- yank it and publish a patch (PEP 592). The
changelog entry ships in the same change as the code.
