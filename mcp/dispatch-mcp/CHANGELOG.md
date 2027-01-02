# Changelog

All notable changes to `dispatch-mcp` are documented here. The format is
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). The root
[`../../CHANGELOG.md`](../../CHANGELOG.md) remains the umbrella changelog for
the Dispatch repo; this file records the independently versioned/published
`dispatch-mcp` artifact.

## [Unreleased]

## [0.1.7] - 2027-01-02

### Fixed

- Honor an explicitly configured custom CA bundle for Dispatch API TLS
  verification. `dispatch-mcp` now resolves `DISPATCH_CA_BUNDLE` (explicit
  override) then `SSL_CERT_FILE` (standard gateway injection), validates the
  configured path exists, and builds a verifying
  `ssl.create_default_context(cafile=...)` passed via an explicit
  `httpx.HTTPTransport` to the shared `dispatch_client.HttpxSyncTransport`
  (`trust_env=False` preserved, redirects/cookie/bounded-read behavior
  unchanged, `verify=False` still rejected). This fixes gateway-injected
  self-signed/private CA deployments that previously failed with
  `CERTIFICATE_VERIFY_FAILED` while other MCPs trusted the same bundle.

## [0.1.6] - 2027-01-01

### Changed

- Adopted `quoin-client==0.1.0` runtime primitives through the updated
  `dispatch-client` dependency (shared transport, retry, pagination, plugin
  and testing helpers), tracking the updated shared client's generated wire
  models and its cross-project My Tasks (`tasks.list_mine`) operation (a
  `clients/python` addition consumed through the dependency, not a new
  dispatch-mcp tool).
- Refactored the operation route table to derive every MCP route from a
  single operation definition table (client default routes plus MCP-only
  extension routes) instead of duplicating method/path metadata.
- Regenerated deterministic golden snapshots for the notification-preference
  (`push_enabled`) and structured automation capability metadata
  (trigger/condition/action/operator specs) exposed by the shared client
  models.

## [0.1.5] - 2026-12-22

### Added

- Publishes the MCP surface accumulated since `0.1.4`, including toolsets and
  tools for dashboards, forms, goals/portfolios, time tracking, workload,
  external sharing, project overview/status updates, notifications/push,
  templates, approvals and automations, with regenerated deterministic golden
  snapshots and strict schemas/dry-run hardening.

### Changed

- Moved the shared `dispatch-client` pin to `dispatch-client==1.1.0` (exact
  pin; monorepo path source `../../clients/python` remains transitional until
  the client release is published on PyPI).

## [0.1.4] - 2026-12-21

### Changed

- Publishes the MCP surface accumulated since `0.1.3` so the immutable GHCR
  version tag can publish a fresh image.

## [0.1.3] - 2026-12-20

### Added

- EAB-55 project import: `import_project` multipart upload with dry-run
  preview and truncated-export refusal.

## [0.1.2] - 2026-12-19

### Fixed

- Canonical RFC 9457 problem-envelope alignment (EAB-6) in tool errors and
  client error mapping.

## [0.1.1] - 2026-12-15

### Fixed

- Bumped so the immutable GHCR tag gate can publish a fresh image.

## [0.1.0] - 2026-12-14

### Added

- Initial `dispatch-mcp` stdio MCP server: core runtime, toolsets and read
  tools over the Dispatch REST API, with shared-client path dependency.
