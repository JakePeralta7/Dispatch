# Dispatch documentation

All longer product, subproject and operational documentation lives under
`docs/`; root [`../README.md`](../README.md) and [`../AGENTS.md`](../AGENTS.md)
are the concise map and commands. Independently released subprojects keep
concise package-local `README.md`/`AGENTS.md`/`CHANGELOG.md` linking back here.

## Product topics

- [`features.md`](features.md) - feature overview across workspaces, projects,
  tasks, approvals, custom fields, saved views, forms, notifications,
  webhooks, automations, security, sharing, goals/portfolios, time tracking,
  workload, templates, import/export and PWA/offline use.
- [`custom-fields.md`](custom-fields.md) - typed custom-field library,
  project enablement, task values and filters/sorts.
- [`saved-views.md`](saved-views.md) - saved views, calendar and timeline
  layouts and URL state.
- [`forms.md`](forms.md) - project intake forms, public capability links and
  submissions.
- [`approvals.md`](approvals.md) - task approvals, policies, permissions and
  export/import.
- [`project-overview.md`](project-overview.md) - project overview tab and
  status updates.
- [`import-export.md`](import-export.md) - project/workspace archives,
  external importers and limits.
- [`templates.md`](templates.md) - project and task templates.
- [`external-sharing.md`](external-sharing.md) - guests and public share
  links.
- [`goals-portfolios.md`](goals-portfolios.md) - goals/OKRs, portfolios and
  strategy map.
- [`time-tracking.md`](time-tracking.md) - time entries, timers and
  timesheets.
- [`workload.md`](workload.md) - workload and capacity planning.
- [`dashboards.md`](dashboards.md) - dashboards, widgets and reporting.
- [`automations.md`](automations.md) - automation rules, triggers, actions
  and caps.
- [`webhooks.md`](webhooks.md) - outbound webhook subscriptions, signing,
  delivery and SSRF policy.
- [`notifications.md`](notifications.md) - notifications, email outbox,
  digests, mutes and unsubscribe.
- [`pwa.md`](pwa.md) - installable PWA, offline caching/queue and Web Push.

## Configuration, security and deployment

- [`architecture.md`](architecture.md) - federated repo boundaries, runtime and
  deployment shape, and sibling references.
- [`configuration.md`](configuration.md) - bootstrap environment variables
  vs UI-owned runtime settings, secrets and the settings key, legacy env
  import, trusted proxies and single-replica live refresh.
- [`access-and-authentication.md`](access-and-authentication.md) - users and
  permissions, OIDC single sign-on, API tokens and rotation reminders.
- [`security.md`](security.md) - MFA, password reset/invitations, security
  audit log and sessions.
- [`api.md`](api.md) - canonical OpenAPI contract and generated surfaces, task
  version concurrency, idempotency and multiple assignees.
- [`conventions.md`](conventions.md) - API conventions and documented
  deviations.
- [`deployment.md`](deployment.md) - Compose quickstart, first-run setup
  token, production invocation, build contexts and deployment hygiene.
- [`backup-restore.md`](backup-restore.md) - live backup producer, restore
  procedure, secrets pairing and major-version upgrades.
- [`operations.md`](operations.md) - retention sweeps, scheduler and
  recurrence, notifications, metrics and alerting.
- [`alerting.md`](alerting.md) - Prometheus alert rules and runbooks.
- [`database.md`](database.md) - database connection budget.
- [`development.md`](development.md) - local development, tests, verification
  and schema migrations.
- [`testing.md`](testing.md) - ADR 0023 suite-health baseline, runtime/diff
  coverage/mutation ratchets, slow lane, invariants register, contract-surface
  map and new-test justification gate.
- [`toolchain.md`](toolchain.md) - toolchain baseline, pin ledger and
  exceptions.

## Subprojects

- Web SPA: [`../web/AGENTS.md`](../web/AGENTS.md) - frontend commands,
  ui-components integration, generated API types, icons submodule and browser
  tests.
- Python client: [`../clients/python/README.md`](../clients/python/README.md)
  and [`../clients/python/AGENTS.md`](../clients/python/AGENTS.md) -
  `dispatch-client` package and contract/model checks.
- MCP server: [`mcp.md`](mcp.md),
  [`../mcp/dispatch-mcp/README.md`](../mcp/dispatch-mcp/README.md),
  [`../mcp/dispatch-mcp/AGENTS.md`](../mcp/dispatch-mcp/AGENTS.md) and
  [`../mcp/dispatch-mcp/CHANGELOG.md`](../mcp/dispatch-mcp/CHANGELOG.md) -
  `dispatch-mcp` server, path-dependency transition and release notes.
- Android client: [`android/README.md`](android/README.md) and
  [`android/toolchain.md`](android/toolchain.md) (docs-portal pages), plus
  package-local [`../android/README.md`](../android/README.md) and
  [`../android/AGENTS.md`](../android/AGENTS.md) - native client, toolchain
  pins, contract guard and module graph.
