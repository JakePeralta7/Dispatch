# Configuration

Dispatch separates two configuration classes:

- **Bootstrap environment only** (`app/config.py`): deployment plumbing such
  as the database URL/password, bind host/port, paths, connection-pool
  budget, storage/event-bus selectors, and the settings-encryption key.
  These are never editable in the UI. Compose forwards only bootstrap
  variables (plus optional `DISPATCH_SETTINGS_KEY`).
- **Runtime settings (Settings UI)**: stored in PostgreSQL
  (`app_settings` and encrypted `app_setting_secret`) and edited only by an
  instance admin at `/settings` (or the session-authenticated
  `GET/PUT /api/v1/settings` API; API tokens and non-admins are refused,
  and cookie-session writes are CSRF-guarded). Environment variables for
  runtime settings are never live configuration.

Application data (workspaces, projects, statuses, memberships) lives in the
database and is edited in the UI/API.

## Bootstrap environment variables

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_PASSWORD` | yes | Postgres password (URL-safe; see [Quickstart](deployment.md#quickstart-compose)). Compose fails fast without it. |
| `DISPATCH_PORT` | no | Host port for the app (default `8080`, loopback only). |
| `DISPATCH_BIND_HOST` | no | Host bind address (default `127.0.0.1`). |
| `DISPATCH_ATTACHMENT_DIR` | no | Where attachment bytes live (default `data/attachments` locally; `/data/attachments` in Compose). |
| `DISPATCH_BACKUP_DIR` | no | Output directory for the backup producer (`python -m app.cli backup`); `--output-dir` overrides it. Defaults to `<cwd>/data/backups`. See [backup-restore.md](backup-restore.md). |
| `DISPATCH_PG_DUMP_BIN` | no | `pg_dump` binary for the backup producer (major must be >= the server major); `--pg-dump-bin` overrides it. Defaults to `pg_dump` on `PATH`. |
| `DATABASE_URL` | no | Full DSN for local (non-Compose) runs; Compose assembles it from the discrete `DATABASE_*` variables. |
| `DISPATCH_SETTINGS_KEY` | optional | Bootstrap-only encryption key for UI-owned secrets stored in Postgres (for example the OIDC client secret). High-entropy string of at least 32 characters; the Fernet key is derived as `urlsafe_base64(sha256(key))`. Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`, store only in the gitignored `.env`/deployment secret store, and back it up separately from the database. Empty/unset still allows non-secret settings; saving/replacing a secret returns `settings_key_missing` and stored secrets fail closed (see [Secrets and the settings key](#secrets-and-the-settings-key)). |
| `DISPATCH_STORAGE_BACKEND` / `DISPATCH_EVENT_BUS` | no | Bootstrap-only implementation selectors; defaults `local` / `inprocess` (the only built-in implementations). |
| `DISPATCH_WEBHOOKS_ENABLED` | no | Start the outbound dispatcher and the outbox subscriber (default `true`). When `false`, no deliveries are enqueued or sent; subscriptions stay manageable. |
| `DISPATCH_WEBHOOK_DISPATCH_INTERVAL_SECONDS` / `DISPATCH_WEBHOOK_TIMEOUT_SECONDS` | no | Dispatcher tick interval (default `5`) and per-request HTTP timeout (default `10`). |
| `DISPATCH_WEBHOOK_MAX_ATTEMPTS` / `DISPATCH_WEBHOOK_RETRY_BASE_SECONDS` / `DISPATCH_WEBHOOK_RETRY_MAX_SECONDS` | no | Retry budget: attempts before dead-letter (default `8`), first backoff (default `30`) and backoff cap (default `3600`). |
| `DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS` / `DISPATCH_WEBHOOK_ALLOWED_HOSTS` | no | SSRF policy: private-network targets are denied by default; set the boolean to allow all, or scope an allowlist of comma-separated hostnames/CIDRs. See [webhooks.md](webhooks.md). |
| `DISPATCH_DB_POOL_SIZE` / `DISPATCH_DB_MAX_OVERFLOW` | no | App connection pool: steady size / overflow burst (defaults `10` / `5`, so at most 15 connections per app process). See the [database connection budget](database.md#database-connection-budget). |
| `DISPATCH_DB_POOL_TIMEOUT_SECONDS` | no | Seconds a borrower waits for a free pooled connection before failing (default `30`). |
| `DISPATCH_DB_POOL_RECYCLE_SECONDS` | no | Seconds a pooled connection may live before it is recycled (default `3600`). |
| `DISPATCH_DB_STATEMENT_TIMEOUT_MS` | no | Per-connection server-side statement timeout in milliseconds for web/CLI queries (default `60000`; `0` disables). Migrations always run without one. |

## Runtime settings (Settings UI)

Instance admins open `/settings`; the page (lazy-loaded, one-column and
responsive down to 320px) renders the server-provided
sections -> groups -> fields metadata as accessible disclosures: basic groups
start open, `advanced` groups start collapsed behind an "Advanced:" heading,
and a conditional group shows the note naming its condition until the
condition is true. Every group is deep-linkable by anchor
(`#settings-<section>-<group>`) and auto-opens for a hash target, an unsaved
field, a validation error or a pending restart; a manual collapse is
remembered for the session. A section jump selector appears below `md`.
Headers summarise unsaved/error/restart state and "n of m secrets
configured". The page uses an explicit **whole-form Save** (only changed
fields are sent with the loaded `expected_revision`) in a sticky save bar,
**Discard changes** scoped to that same whole-page unit, a separate
confirmed **Discard all changes**, and a leave guard while the draft is
dirty: in-app navigation (sidebar/breadcrumb links, command palette,
back/forward, sign-out) asks before discarding, and the browser's unload
prompt covers tab close/reload. Unsaved secret replacements or clears are
kept until the save succeeds or the draft is discarded. Server field-keyed
validation appears in an accessible error summary
plus inline errors; a **409 revision conflict** prompts a Reload action
instead of silently overwriting newer settings. A successful save returns
the new revision and any `restart_required` keys touched; the UI lists those
fields in a post-save restart banner and marks them with "Restart required"
badges.

| Section | Keys | Defaults | Apply behavior |
| --- | --- | --- | --- |
| General | `log_level` (enum `debug`/`info`/`warning`/`error`/`critical`), `enable_docs` (bool) | `info`, `false` | **restart_required**: persisted immediately, applied after the app process restarts (startup logging/docs wiring). Runtime docs are off by default; the OpenAPI spec is always exported at build time to `contracts/openapi-v1.json`. |
| Single sign-on | `oidc_enabled`, `oidc_issuer_url`, `oidc_client_id`, `oidc_client_secret` (write-only), `oidc_redirect_uri` | `false`, empty strings | Request-scoped live in the single-replica process: a saved change applies on the next request without restart. Disabled or incomplete configuration fails closed (404/no issuer contact); URLs must be absolute http(s) URLs. |
| Network and cookies | `trusted_proxies` (list of addresses/CIDRs), `cookie_secure` (bool) | `[]`, `false` | Request-time app checks read the saved snapshot live (proxy trust for client IP/login throttle/cookie/OIDC decisions, Secure-cookie posture). See the [listener nuance](#trusted-proxies). |
| Attachments | `attachment_max_bytes` (int >= 1) | `26214400` (25 MiB) | Request-scoped live: saved change caps the next upload. |
| Custom fields | `custom_fields_per_project_limit` (int 1-1000) | `100` | Request-scoped live: the next enablement check uses the saved cap. |
| Retention | `retention_enabled`, `retention_activity_days`, `retention_interval_seconds`, `retention_batch_size`, `retention_max_per_run`, `retention_webhook_delivery_days`, `retention_webhook_delivery_max_per_subscription` | `true`, `90`, `900`, `500`, `5000`, `30`, `1000` | **restart_required**: persisted immediately, applied after the app process restarts (the retention loop starts with the startup snapshot). Webhook delivery retention only prunes finished deliveries; pending rows are the outbox and a replay chain is pruned bottom-up. |
| Scheduler and reminders | `scheduler_enabled`, `scheduler_interval_seconds`, `scheduler_batch_size`, `scheduler_max_attempts`, `reminder_due_soon_minutes`, `reminder_overdue_enabled`, `reminder_timezone` | `true`, `15`, `50`, `5`, `1440`, `true`, `UTC` | **restart_required**: persisted immediately, applied after the app process restarts (the scheduler loop starts with the startup snapshot). `reminder_timezone` must be an IANA name; a task can override or disable its due-soon lead. |
| Security | `mfa_enforcement` (enum `off`/`admins`/`all`), `mfa_grace_days`, `mfa_issuer`, `security_retention_days`, `security_export_max_rows` | `off`, `7`, `Dispatch`, `365`, `50000` | MFA policy/grace/issuer and the export cap are live (read at the next login or export); `security_retention_days` is **restart_required** because the retention loop starts with the startup snapshot. See [`security.md`](security.md). |
| Email | `email_enabled`, `smtp_host`, `smtp_port`, `smtp_security` (enum `starttls`/`ssl`/`none`), `smtp_username`, `smtp_password` (write-only), `smtp_from_address`, `smtp_from_name`, `smtp_timeout_seconds`, `public_base_url` | `false`, empty, `587`, `starttls`, empty, empty, `dispatch@localhost`, `Dispatch`, `15`, `http://localhost:8000` | Live: the scheduler reloads the settings snapshot each pass, so saved SMTP changes apply on the next tick. `public_base_url` is the absolute base for links in email; set it to the URL users reach Dispatch at. The password is encrypted at rest and never returned. |

**Secrets are write-only.** `GET /api/v1/settings` returns non-secret values
plus `<field>_configured` booleans (for example
`oidc_client_secret_configured`); secret values, ciphertext and secret paths
are never returned, logged, audited or placed in OpenAPI examples. On
`PUT`, omitting a secret key or sending an empty string keeps the stored
secret, a non-empty string replaces it, and an explicit JSON `null` (the UI's
Clear secret action) clears it. The UI never populates a secret input with a
stored value or mask; it shows Configured/Not configured, lets you type a
replacement, and requires an explicit Save for Replace or Clear. Secret
values are encrypted at rest in PostgreSQL `app_setting_secret`.

### Secrets and the settings key

`DISPATCH_SETTINGS_KEY` is bootstrap-only (never editable in the UI, never
logged or returned). Generate a high-entropy value of at least 32 characters
(for example `python -c "import secrets; print(secrets.token_urlsafe(32))"`)
and keep it backed up separately from the database dump:

- **Without a key:** settings GET, non-secret saves, and explicit Clear of a
  stored secret still work. Saving or replacing a secret fails with HTTP 503
  `settings_key_missing` (field-keyed in the UI), and stored secrets cannot
  be decrypted, so OIDC fails closed. An explicit Clear deletes the
  unreadable ciphertext without needing the key.
- **Rotating the key:** change `DISPATCH_SETTINGS_KEY` in the app bootstrap
  environment and restart; existing ciphertext cannot be decrypted with the
  new key. Re-enter each stored secret in Settings (replace) to re-encrypt it
  under the new key. Until then OIDC stays fail-closed.
- **Losing the key:** stored secrets become unreadable. Non-secret settings
  are unaffected; to recover, set a working key (old or new), Clear the
  unreadable secret, then enter the secret again.

### Legacy runtime env import (one-time)

Older releases read runtime settings from `DISPATCH_*` environment variables.
Those variables are no longer live configuration. On startup after
migrations, if the database settings document has never recorded a legacy
import, Dispatch imports values found in the **app process environment only**
(names: both `DISPATCH_*` and unprefixed spellings for `trusted_proxies`,
`cookie_secure`, the five `oidc_*` fields, `log_level`, `enable_docs`,
`attachment_max_bytes`, `custom_fields_per_project_limit`, every
`retention_*` field, the seven `scheduler_*`/`reminder_*` fields, the five
security fields (`mfa_enforcement`, `mfa_grace_days`, `mfa_issuer`,
`security_retention_days`, `security_export_max_rows`), and the
ten email fields (`email_enabled`, the eight `smtp_*` settings including the
write-only password, and `public_base_url`)) into PostgreSQL
for keys not already stored, logs a names-only warning (never values),
records the import marker even when no variables are present, and ignores
the variables on every later startup. It never overrides stored values.

- The import reads the app process environment, **not** a local `.env` file
  read by the app. Compose no longer forwards the moved runtime variables;
  to migrate legacy env values, inject them into the app process for the
  first startup only (for example via temporary `docker compose run -e ...`
  overrides or an equivalent deployment environment), then remove them.
- `DISPATCH_SETTINGS_KEY` must be set before that first startup to import a
  legacy OIDC client secret. Without it, legacy non-secret values still
  import and a names-only warning records that the secret was not imported;
  set the key and enter the secret in Settings afterwards.

### Trusted proxies

`trusted_proxies` is the single forwarded-header authority: it drives
Dispatch's request-time checks (client IP, login throttling, cookie and OIDC
state-cookie decisions) and applies live after Save. uvicorn's listener-level
proxy-header handling is disabled in `python -m app`, so there is no
boot-time `forwarded_allow_ips` layer to disagree with the stored setting
(ADR 0019). An empty list trusts nobody: the direct peer is used.

### Single-replica live refresh

Compose pins one app replica (realtime uses an in-process bus). A settings
PUT updates that process's effective snapshot so request-scoped fields
apply immediately; startup-only fields report `restart_required` and apply
after a restart. Multi-replica deployments are not supported today.
