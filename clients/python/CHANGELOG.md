# Changelog

All notable changes to `dispatch-client` are documented here. The format is
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html): the
major version tracks the Dispatch API path major (1.x is `/api/v1`).

## [Unreleased]

### Added

- Independent `uv` project for `dispatch-client` under `clients/python`, with
  its own `pyproject.toml`, `uv.lock` and virtual environment (not a workspace).
- Transport protocols (`SyncTransport`, `AsyncTransport`), httpx-backed
  implementations with pooling, redirects disabled and TLS verification that
  cannot be turned off, plus bounded `Timeout` values.
- `normalize_base_url` validating absolute https URLs (http only with an
  explicit opt-in) and normalizing them to end in `/api/v1`.
- Error hierarchy mapped to Dispatch's `{code, message, fields?}` envelope,
  including version-conflict and idempotency-in-progress conflicts, rate
  limiting with `Retry-After`, and protocol errors carrying the request id.
- Retry policy with operation-aware classification, exponential backoff and
  full jitter, a total elapsed budget and a capped `Retry-After`.
- Pagination normalization for `Items[...]` envelopes, bare arrays,
  `x-total-count` and body `total_count`, with `limit + 1` probing and a hard
  row cap.
- Generated Pydantic wire models from Dispatch's committed `web/openapi.json`
  plus the task-model re-exports used by the registry.
- Test doubles (`FakeTransport`, `RecordedTransport`, `make_response`) in
  `dispatch_client.testing`.
