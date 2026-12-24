# Dispatch

Dispatch is a self-hosted task board / project-management app: workspaces,
projects with board columns, tasks with human keys (e.g. `DSP-123`), comments,
attachments, per-project activity, and realtime change events — run from one
Compose file on your own machine.

## Features

- **Workspaces and projects** — projects live in workspaces and carry a short
  key prefix (2–5 uppercase alphanumerics), so tasks get stable human keys
  like `DSP-123` that work in search and URLs.
- **Boards, list and My Tasks** — each project has configurable board columns
  (statuses with todo / in-progress / done categories and optional WIP
  limits); drag and drop tasks on the kanban board, or use list and
  assigned-to-me views. Task, comment, and attachment activity is broadcast
  live to other open clients; structural changes (statuses, boards, members,
  projects) appear on reload or the next refetch.
- **Tasks** — rich-text (Lexical) descriptions, subtasks (one level deep),
  priorities, multiple assignees with one primary (the legacy single-assignee
  field stays the primary), start/due dates, estimates, tags, watchers,
  relations (blocks / related / blocked by) and milestones (a checkpoint
  flag that requires a due date). Finish-to-start dependencies are
  cycle-checked and projects choose whether a blocked task may start
  (`warn` by default, asking for an explicit acknowledgement); blocked
  state is derived on every task payload. Soft-deleted tasks can be
  restored. The web UI duplicates or deletes a task (confirmation plus
  undo toast) and multi-selects tasks in the list and board for bulk
  status, assignee, priority, due date, tag, move and delete actions
  (start date is available through the API); every bulk item reports
  success, conflict or error instead of a silent partial success.
- **Approvals** - request sign-off on a task from one or more project
  members with an any/all policy; approvers approve, request changes or
  reject with a note, and the requester, task creator or a project admin can
  cancel or re-request. Pending approvals badge tasks and filter the list,
  and a workspace-wide `/approvals` list doubles as My Approvals, backed by
  in-app/email notifications and webhook events. Approval never changes the
  task status. See `docs/approvals.md`.
- **Custom fields** — a workspace-level library of typed fields (text,
  number, date, single/multi-select, checkbox) enabled per project with
  required/default settings; typed task values are validated on write and
  the task list filters, sorts and groups by them.
- **Recurring tasks and reminders** — attach a daily/weekly/monthly/yearly
  rule (or the supported RRULE subset) with its own timezone to a task;
  completing the task creates exactly one successor with the next due date,
  and due-soon/overdue reminders land in the existing inbox. A background
  scheduler runs idempotent jobs with retry and dead-letter tracking, and
  instance admins can inspect and requeue them at `/scheduler`.
- **Notifications and email** - per-user in-app/email preferences with
  immediate or daily/weekly digest delivery, project/task mutes and
  unsubscribe links. SMTP is configured by instance admins in Settings with a
  test send and a durable outbox (retry, backoff, dead-letter); mentions,
  assignments, comments and due-soon/overdue reminders email through it, and
  password-reset/invitation links reuse the same hashed-token primitives.
- **Comments and activity** — comment threads with author-only edits, plus an
  append-only activity log per project and task.
- **Project overview and status updates** - a project Overview tab with a
  rich-text brief, key facts, resource links and a members/roles summary,
  plus a status-update stream (on track / at risk / off track / on hold /
  complete) that drives the project health chip and carries its own
  discussion with @mentions. See `docs/project-overview.md`.
- **File attachments** — streaming uploads (25 MiB default cap) stored on
  local disk with content-type sniffing, scoped downloads, and soft delete.
- **Search, inbox, saved views** — full-text search across tasks and
  comments, a personal inbox, and reusable saved views (list/board/calendar
  layouts with filters, sort, grouping, visible columns and project sharing),
  including a month/week calendar with drag-to-reschedule.
- **Import/export** - project JSON archive import (dry run, user mapping)
  and CSV/JSON export, importers for Asana/Monday/Trello/Jira exports, and a
  streaming workspace/instance NDJSON export; see `docs/import-export.md`.
- **Workload & capacity planning** - per-assignee workload for a
  workspace or project in calendar week/month buckets from open tasks,
  due dates and estimates, with a configurable points/hours unit, default
  and per-user weekly capacity, over-capacity highlights, filters,
  drag-or-dialog version-checked reassignment and a dashboard workload
  widget. See `docs/workload.md`.
- **Templates** - save a project as a reusable workspace template
  (statuses, boards, fields, tasks, subtasks, tags, relations and relative
  dates) and instantiate it with a new name, start date and owner,
  weekend-aware date shifting and an assignee policy; task templates
  prefill repeated tasks and their subtasks. See `docs/templates.md`.
- **External sharing** - workspace guests scoped to explicitly granted
  projects (read-only or comment access) and public read-only share links for
  a project, board or task with expiry, revocation and optional password.
  Capability tokens are stored hashed, invalid links share one 404, access is
  rate-limited and audited, and the portal-lite page at `/share/{token}`
  renders the shared view without any authenticated API. See
  `docs/external-sharing.md`.
- **Goals, OKRs and portfolios** - workspace objectives and key results with
  manual progress or visibility-scoped rollups from linked projects/tasks,
  and project portfolios with per-project completion/health rollups. The web
  UI adds `/goals`, `/portfolios` and a `/strategy` map; dashboards can
  embed goal and portfolio widgets. See `docs/goals-portfolios.md`.
- **Time tracking and timesheets** - log manual time or run a start/stop
  timer on any task (with a billable flag), see task totals vs the estimate,
  and submit a weekly timesheet for workspace admin+ review
  (draft/submitted/approved/rejected with versioned approve/reject/withdraw).
  Entries are private to their owner (project admins+ can review); timesheet
  and project-time CSV exports are formula-neutralised. Dashboards gain a
  `time` widget. See `docs/time-tracking.md`.
- **Installable app and offline use** - an installable PWA with a manifest,
  service worker and app-shell cache; recently viewed projects, tasks, My
  Tasks and Inbox stay readable offline, and task creates, comments and
  field updates made offline are queued with visible pending/synced/failed/
  conflict states and replayed on reconnect (conflicts are resolved, never
  overwritten silently). See `docs/pwa.md`.
- **Web push notifications** - VAPID-backed background notifications for the
  installed PWA, with per-device subscriptions and a per-user switch. Payloads
  are encrypted and carry only generic text, opaque ids and a task deep link;
  the private VAPID key is a write-only runtime secret. See `docs/pwa.md` and
  `docs/notifications.md`.
- **API tokens** — personal `dsp_...` tokens with read or write scope for
  scripts and integrations (the plaintext secret is shown once, at creation).
- **Account security** - TOTP multi-factor authentication with hashed
  single-use recovery codes and an admin enforcement policy, self-service
  password reset/invitation pages, session listing and revocation (self and
  admin), and a dedicated redacted security audit log with admin filters and
  CSV/NDJSON export. See `docs/security.md`.
- **Outbound webhooks** — project-scoped subscriptions to task, comment,
  project and status events, delivered as signed JSON with retries, a
  delivery log, replay and dead letters (see "Webhooks" below).
- **Automation rules** - project- or workspace-scoped rules with event,
  due-date and scheduled triggers, AND/OR conditions over task fields and
  custom fields, and ordered actions (assign, status, priority, dates, tags,
  watchers, comments, notifications, task creation, webhooks). Runs execute
  as durable scheduler jobs with retry/dead-letter, per-action results and a
  run log; rules are capped, validated against live rows and protected from
  loops (see "Automations" below).
- **Instance administration** — instance admins manage user accounts
  (create, disable, reset passwords) and runtime settings from the admin UI
  (`/users`, `/settings`). Runtime settings are stored in Postgres; secrets
  are write-only and encrypted at rest. There is no public sign-up.

## Quickstart (Compose)

You need Docker. Generate a database password and keep it in a gitignored
`.env` next to `compose.yaml` (Compose fails fast if it is unset):

```sh
python -c "import secrets; print('DATABASE_PASSWORD=' + secrets.token_urlsafe(24))" > .env
docker compose up --build
```

The app is published on loopback only by default:
`http://127.0.0.1:8080/`. Override the host bind/port with
`DISPATCH_BIND_HOST` / `DISPATCH_PORT` in `.env` (e.g. `DISPATCH_PORT=9090`).
Postgres state lives in the `pgdata` volume; uploaded files live in the
`attachments` volume. The volume is mounted at `/var/lib/postgresql` so
Postgres 19 keeps its data under `19/docker`. An existing Postgres 18 `pgdata`
volume (data under `18/docker`) is refused by the Postgres 19 entrypoint and
is never upgraded in place: back it up and migrate before starting Postgres
19 (see "Major-version upgrades" under Backup and restore). Use a URL-safe
`DATABASE_PASSWORD` — Compose assembles `DATABASE_URL` by interpolation and
cannot percent-encode special characters.

Runtime settings are edited after setup in the instance-admin Settings UI.
To save write-only secrets there (such as an OIDC client secret), also add a
bootstrap encryption key to `.env` (at least 32 characters; keep a separate
backup copy) — see `.env.example`:

```sh
python -c "import secrets; print('DISPATCH_SETTINGS_KEY=' + secrets.token_urlsafe(32))" >> .env
```

## First run: the setup token

On first boot Dispatch has no admin account. The app mints a fresh setup
token on **every boot while setup is incomplete**, stores only its hash, and
prints exactly one line per boot containing it:

```sh
docker compose logs app | grep setup_token
```

Open `http://127.0.0.1:8080/` and paste that token into the setup page
together with the first admin's username, display name, and password. The
latest boot's token is the only valid one — if you restart the app before
finishing setup, read the new line from the logs again. Once setup completes
the token is destroyed and no further token lines are logged.

Recovery path (never involves the setup token): an operator with shell
access can create the first admin directly. It refuses to run when an
instance admin already exists:

```sh
docker compose exec app python -m app.cli create-admin --username admin --display-name "Instance Admin"
```

Set `DISPATCH_CLI_PASSWORD` in the environment or run interactively so the
command can prompt for the password; it is never printed.

## Users and permissions

Dispatch is **project-private**: a project — and everything in it (tasks,
comments, attachments, activity) — is visible only to an instance admin, a
workspace owner/admin, or a project member. Anything you cannot see is
indistinguishable from something that does not exist (404); a visible project
you lack the role for returns 403 instead. Viewers are read-only.

- **Instance admins** (created at setup, via the CLI above, or by another
  instance admin) can do everything and manage user accounts.
- **Workspace roles**, ranked: owner > admin > member > viewer.
- **Project members** carry the same role scale inside their project.
- Mutations generally require member or above; viewers can read but not
  change anything.

Sessions use an HttpOnly cookie plus a CSRF token (fetch
`GET /api/v1/auth/csrf` before mutating calls). API tokens authenticate as
their owner (`Authorization: Bearer dsp_...`), are limited to read- or
write-scoped calls, and can never call instance-admin, setup, or
token-management endpoints.

### Single sign-on (OIDC, optional)

Dispatch can delegate human sign-in to an OpenID Connect issuer using the
authorization-code flow with PKCE (S256), a signed state cookie, and
`id_token` validation against the issuer's JWKS (RS256-family only,
issuer/audience/expiry/nonce checked). It is off by default and fully
issuer-agnostic: endpoints come from the operator's discovery document,
and no issuer URL is baked into the code or configuration defaults.

Configuration is UI-owned: instance admins edit it at `/settings` →
Single sign-on (or `GET/PUT /api/v1/settings`) and it is persisted in
Postgres. The login page shows a "Continue with single sign-on" button
via the public `GET /api/v1/auth/oidc/config` probe, which returns only
`{"enabled": true|false}`; with SSO disabled or incompletely configured
the login/callback endpoints answer 404 and nothing is fetched from any
issuer. Invalid stored configuration and stored secrets that cannot be
decrypted fail closed (OIDC stays disabled; no public-client downgrade).
Session and state cookies follow the Settings → Network and cookies
posture (`cookie_secure`, or auto-`Secure` on HTTPS/trusted-proxy
requests). Successful SSO sign-in sets the same session + CSRF cookies as
password sign-in.

The `DISPATCH_OIDC_*` environment variables are no longer live
configuration: a legacy value is imported once at startup from the app
process environment only (see "Legacy runtime env import" under
Configuration), and afterwards environment changes are ignored. Compose
does not forward these legacy variables.

Provisioning model (phase 1):

- Identity is the issuer's immutable `sub` claim only. A first SSO
  sign-in creates a plain Dispatch user with **no local password**;
  returning subjects always land on that same account.
- New SSO users are never instance admins and carry no workspace or
  project roles: `is_instance_admin` and memberships stay
  database-managed, and group/role claims are ignored entirely.
- SSO accounts are **never auto-linked** to password accounts by email
  (a matching email on a different `sub` produces a distinct account,
  and the email is only stored when unused). Username collisions are
  suffixed deterministically. SSO access is additive to a user's
  project/workspace memberships exactly like any other account — grant
  memberships in the usual places after first sign-in.
- Disabled accounts fail closed at the callback (403, no session).
- Password sign-in and the change/reset flows are unchanged for
  password accounts, and password login stays as the **break-glass**
  path. An SSO-only account has no password to change (`POST
  /auth/change-password` answers `no_password_set`); an instance admin
  can set one via the usual reset-password action, which is the
  deliberate break-glass provisioning path (it revokes sessions).
- Logout is local-only: `POST /auth/logout` destroys the Dispatch
  session; the issuer session is not terminated in phase 1, so a later
  SSO sign-in may complete without re-authenticating at the issuer.

Operator checklist:

1. Register a confidential client with your issuer (authorization-code
   grant, scopes `openid profile email`) and allow exactly one redirect
   URI: the full Redirect URI value you will enter in Settings, for
   example `https://dispatch.example.test/api/v1/auth/oidc/callback`.
   Redirect URIs must match byte-for-byte, so register the HTTPS endpoint
   exactly as you deploy it (scheme, host, and path), never a wildcard.
2. Ensure bootstrap `DISPATCH_SETTINGS_KEY` is set (at least 32
   characters; see Configuration) so the client secret can be stored
   encrypted. Sign in as an instance admin, open `/settings` → Single
   sign-on, enter Enable single sign-on, Issuer URL (for example
   `https://issuer.example.test`), Client ID, Redirect URI, and Client
   secret (write-only; shows Configured once stored), then click Save
   changes. OIDC settings are request-scoped and apply without a restart
   in the single-replica app. To rotate or remove the secret later, use
   the write-only Replace (type a new value + Save) or Clear secret
   (sends an explicit null on Save) actions.
3. Sign in once with SSO, confirm the provisioned account, then grant
   workspace/project memberships (and nothing else) in-app.

### API token rotation reminders (D9)

API tokens carry rotation reminders (reminder-only: a flagged token still
authenticates exactly as before; nothing is force-expired).
`GET /api/v1/auth/tokens` adds `age_days`, `days_until_expiry` (null when
the token never expires), `rotation_due`, and `rotation_reasons` to each
token: `age_exceeded` at 90+ days old, `expiring_soon` when a token
expires within 30 days, and `expired` when its expiry has passed
(informational — expired tokens were already rejected by validity and
still are). Expiry is optional: creation accepts an `expires_at`
(optional, default never-expires) alongside name and scopes. The age
basis is the token row's `created_at`; Dispatch has no in-place rotation,
so rotating means creating a new token and revoking the old one — the new
token's clock starts at zero and its badge clears. The API tokens
settings page shows a warning "Rotation due" badge naming the reason(s)
for live tokens flagged due.

### Multi-factor authentication, sessions and the security audit log

TOTP multi-factor authentication is available to every account at
`/settings/security`: enroll with any authenticator app (secret +
`otpauth://` provisioning URI), confirm a code, and keep ten single-use
recovery codes (hashed at rest, regenerable with the password). The TOTP
secret is encrypted with `DISPATCH_SETTINGS_KEY`; codes are replay-proof
via a persisted time-step watermark. Instance admins choose the enforcement
policy (`off`/`admins`/`all`) and grace period in Settings → Security;
after the grace window an unenrolled session is restricted to MFA setup.
OIDC logins land on the same challenge page. The same page lists and revokes
your sessions (one, all others, or all), and admins can do the same for any
user plus a break-glass MFA reset.

A dedicated security audit log (separate from task activity) records auth,
MFA, password-reset, session, token, settings and admin events with source
provenance and strictly redacted details. Admins browse and filter it at
`/security-audit` and export CSV/NDJSON; retention defaults to 365 days.
API tokens are refused on every MFA/session/admin-audit route, so MCP and the
token client intentionally expose none of them. See `docs/security.md` for
the full model, policies and deferred items (SCIM, passkeys, per-project
token scopes).

### Task updates require the current version

`PATCH /api/v1/tasks/{id}` and `POST /api/v1/tasks/{id}/move` require the
task's current `version` (optimistic concurrency): read it from a task
payload (`GET /api/v1/tasks/{id}` or a list/board response) and send it
back unchanged. Omitting `version`, sending it as null, or sending a stale
value fails with `409` (`version_conflict`, with the current version in
the `errors` entry for `version`) and changes nothing. Direct API clients that previously
omitted `version` must now fetch the task first and send its current
version with each patch/move.

### Custom fields

Projects can define their own typed fields beyond the built-in task columns.
Definitions live in a workspace-wide library, and each project enables the
ones it needs:

- `GET/POST /api/v1/workspaces/{workspace_id}/custom-fields` and
  `GET/PATCH/DELETE .../{field_id}` manage the library (reads for workspace
  members, writes for workspace admins).
- `GET/POST /api/v1/projects/{project_id}/custom-fields` and
  `PATCH/DELETE .../{field_id}` manage a project's enablement, required flag,
  default value and display order (reads for project viewers, writes for
  project admins).

Supported types are `text`, `number`, `date` (ISO `YYYY-MM-DD`),
`single_select`, `multi_select` and `checkbox`. Select fields carry options
with a stable id, a label and an optional color; values store option ids and
accept either an id or a unique label on write. People and formula fields are
not implemented (they depend on multi-assignee and the deferred formula work).

Task values are written through the existing task create/patch endpoints with
`custom_field_values: [{field_id, value}]` (`value: null` clears) and are
returned on every task payload as `custom_field_values`. They are validated
against the project's enabled definitions, stored in a typed table with
indexes for filtering and sorting, and exposed in the list endpoint as:

- `custom_field_id` + `custom_field_value` (repeatable, paired) -- exact
  match per field; text values also accept a `~` prefix for a
  case-insensitive contains match; multi-select values match when the option
  is present;
- `custom_field_empty` (repeatable field id) -- tasks without a value;
- `custom_sort=<field_id>:asc|desc` -- order by the field's typed column
  (nulls last) before the default status/position order.

`Task.custom_fields` remains for backward compatibility: unknown keys stay
opaque, keys matching an enabled field name are validated as that field, and
typed writes mirror a rendered value (option labels for selects) back into
the object. Migration `0009` backfills definitions, project settings and
typed values from existing objects without rewriting the legacy column:
boolean-only keys become checkbox, number-only keys number, ISO-date-only
keys date, list-of-strings keys multi-select (options from the distinct
strings) and everything else text (non-string values stored as compact JSON
text).

Project archive export/import keeps carrying the legacy `custom_fields`
object; field definitions, project enablement and typed values are not part
of the archive (they are workspace-scoped metadata, not project content), so
an imported project keeps its values in the legacy object until fields are
enabled and values are re-entered.

Archiving a definition hides it from the library and blocks new enablement,
but projects that already enabled it keep using it (with its stored values)
until a project admin disables it there.

The number of enabled fields per project is capped by the runtime setting
`custom_fields_per_project_limit` (default 100, editable in Settings). The
cap is checked when enabling a field; lowering it never removes existing
enablement. Disabling a field that still has task values returns
409 `field_in_use`, and deleting a library definition a project still
enables returns 409 as well.

### Saved views, the calendar and the timeline

The project page renders the same tasks as a board, a list/table, a
calendar or a timeline, and every view choice is URL state (`?view=`,
`?sort=`, `?group_by=`, `?columns=`, `?calendar=`, `?zoom=`, `?date=`) so a
bookmark restores exactly what was on screen. `GET /api/v1/projects/{id}/tasks` accepts
`group_by` next to the existing filters and sort: it keeps each group's rows
contiguous (`status`, `assignee`, `priority`, `due_date` or
`field:<id>`) without changing the response shape, so the web partitions
the fetched page client-side.

Saved views extend the saved-filter endpoints (`/api/v1/saved-filters`):
a view stores criteria plus `layout` (list/board/calendar/timeline), `sort`,
`group_by`, `visible_columns` and `sharing`. Private views are owner-only
(404 for everyone else); project-shared views are readable by the project's
members, while writes stay with the owner or a project admin (403 for other
members). `PUT|DELETE /saved-filters/{id}/default` stores each user's
default view per project (a per-user overlay, so a shared view can be one
user's default without editing the owner's row). PATCH accepts an optional
`version`: when it is sent a stale value is `409 version_conflict`, and the
web client always sends it. Existing saved filters keep working unchanged:
migration `0015` extends the table in place with defaults (layout list,
sharing private, version 1, no pinned columns) and does not rewrite
criteria; `0017` (after the `0016` notification migration) only widens the layout check to
admit `timeline`.

The timeline (`?view=timeline`) draws a Gantt-style chart from start/due
dates: a bar spans both dates, a task with one date is a one-day bar
anchored on it, a milestone is a marker on its due date, and tasks with
neither date are listed beside the chart instead of disappearing.
`?zoom=day|week|month` picks the scale and `?date=` (shared with the
calendar) the period. Dragging a bar moves both dates, dragging an edge
resizes one, and a milestone marker moves its due date; every write is the
ordinary version-checked task PATCH with an optimistic preview that rolls
back on `409 version_conflict` (the page refreshes the task versions and
shows the conflict). Enter on a focused bar opens the keyboard-accessible
date dialog, and each bar carries a screen-reader label with its dates,
milestone and dependency state. `blocked_by` relations draw dependency
arrows (the optional critical-path toggle highlights the longest chain,
a client-side heuristic over the loaded task page rather than a server
scheduler), and grouping reuses the saved-view `group_by` keys. Below the `md`
breakpoint the chart is replaced by a read-only list, and rows are windowed
vertically so only the visible lanes of a large project are in the DOM.

The calendar places tasks on their due date (undated tasks are counted in a
hint instead). Dragging a task to another day sends the ordinary
version-checked task PATCH, so a concurrent edit is a 409 surfaced in place
rather than a lost update; the same move is available from the keyboard
through each task's reschedule dialog. Below the `md` breakpoint the grid
becomes a day-by-day agenda.

## Forms and intake

Project admins build forms from the project's enabled custom fields (plus
title and description questions) at `/projects/{id}/forms`. A form maps every
submission to a task: answers become the task title/description and typed
custom-field values, while form-level defaults fill priority, assignee, tags
and a due-date offset. Each form also carries an active toggle, an optional
close date, a submission limit, a confirmation message and an optional
http(s) redirect.

Creating a form mints a public link; the full URL is shown exactly once
(regenerate replaces it, revoke kills it, both invalidate the old link). Only
the SHA-256 of the token is stored, and the builder shows a prefix plus the
last successful public read/submission time (coalesced to one write a
minute). The public page lives at `/forms/{token}` and the API at
`/api/v1/public/forms/{token}`: it returns only the form name, description,
confirmation and question fields -- never the project, its members, task
defaults or task data -- and every invalid/expired/revoked/inactive/
exhausted token is an indistinguishable 404. Soft-deleting the project or
its workspace also makes the link a 404.

Submissions create the task atomically with a history row (source, status,
answers), attachments and default tags, record a `form.submitted`
activity/webhook event and notify the form owner. Internal (signed-in)
submissions take typed answers plus optional base64 attachments; public
submissions take multipart answers and files. A public submission executes
through the form capability: the task engine runs as the form creator while
they still hold member+, otherwise a project/workspace admin or instance
admin, so demoting or removing the creator does not break intake. That
executor only performs the fixed field mapping/defaults/attachment path; the
activity actor stays null (system) for public submissions. If no eligible
member remains, intake fails closed with a conflict.

Every required project custom field must be on the form (the builder refuses
to save otherwise). If a field becomes required later, a public submission
fails closed with a generic 422 that never echoes the field name or project
metadata. Answer validation never leaks internal field names either.

Abuse controls are a honeypot and an in-process sliding-window throttle of
10 attempts per 300 seconds per form and source address (single replica, as
deployed). The public POST is the one CSRF-exempt non-Bearer route because
it never reads a session or cookie. No CAPTCHA is included (deferred); the
optional redirect is rendered as a Continue link after the confirmation.

## Configuration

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

### Bootstrap environment variables

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_PASSWORD` | yes | Postgres password (URL-safe; see Quickstart). Compose fails fast without it. |
| `DISPATCH_PORT` | no | Host port for the app (default `8080`, loopback only). |
| `DISPATCH_BIND_HOST` | no | Host bind address (default `127.0.0.1`). |
| `DISPATCH_ATTACHMENT_DIR` | no | Where attachment bytes live (default `data/attachments` locally; `/data/attachments` in Compose). |
| `DISPATCH_BACKUP_DIR` | no | Output directory for the backup producer (`python -m app.cli backup`); `--output-dir` overrides it. Defaults to `<cwd>/data/backups`. See "Backup and restore" below. |
| `DISPATCH_PG_DUMP_BIN` | no | `pg_dump` binary for the backup producer (major must be >= the server major); `--pg-dump-bin` overrides it. Defaults to `pg_dump` on `PATH`. |
| `DATABASE_URL` | no | Full DSN for local (non-Compose) runs; Compose assembles it from the discrete `DATABASE_*` variables. |
| `DISPATCH_SETTINGS_KEY` | optional | Bootstrap-only encryption key for UI-owned secrets stored in Postgres (for example the OIDC client secret). High-entropy string of at least 32 characters; the Fernet key is derived as `urlsafe_base64(sha256(key))`. Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`, store only in the gitignored `.env`/deployment secret store, and back it up separately from the database. Empty/unset still allows non-secret settings; saving/replacing a secret returns `settings_key_missing` and stored secrets fail closed (see "Secrets and the settings key"). |
| `DISPATCH_STORAGE_BACKEND` / `DISPATCH_EVENT_BUS` | no | Bootstrap-only implementation selectors; defaults `local` / `inprocess` (the only built-in implementations). |
| `DISPATCH_WEBHOOKS_ENABLED` | no | Start the outbound dispatcher and the outbox subscriber (default `true`). When `false`, no deliveries are enqueued or sent; subscriptions stay manageable. |
| `DISPATCH_WEBHOOK_DISPATCH_INTERVAL_SECONDS` / `DISPATCH_WEBHOOK_TIMEOUT_SECONDS` | no | Dispatcher tick interval (default `5`) and per-request HTTP timeout (default `10`). |
| `DISPATCH_WEBHOOK_MAX_ATTEMPTS` / `DISPATCH_WEBHOOK_RETRY_BASE_SECONDS` / `DISPATCH_WEBHOOK_RETRY_MAX_SECONDS` | no | Retry budget: attempts before dead-letter (default `8`), first backoff (default `30`) and backoff cap (default `3600`). |
| `DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS` / `DISPATCH_WEBHOOK_ALLOWED_HOSTS` | no | SSRF policy: private-network targets are denied by default; set the boolean to allow all, or scope an allowlist of comma-separated hostnames/CIDRs. See "Webhooks" below and `docs/webhooks.md`. |
| `DISPATCH_DB_POOL_SIZE` / `DISPATCH_DB_MAX_OVERFLOW` | no | App connection pool: steady size / overflow burst (defaults `10` / `5`, so at most 15 connections per app process). See the connection budget below. |
| `DISPATCH_DB_POOL_TIMEOUT_SECONDS` | no | Seconds a borrower waits for a free pooled connection before failing (default `30`). |
| `DISPATCH_DB_POOL_RECYCLE_SECONDS` | no | Seconds a pooled connection may live before it is recycled (default `3600`). |
| `DISPATCH_DB_STATEMENT_TIMEOUT_MS` | no | Per-connection server-side statement timeout in milliseconds for web/CLI queries (default `60000`; `0` disables). Migrations always run without one. |

### Runtime settings (Settings UI)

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
| Network and cookies | `trusted_proxies` (list of addresses/CIDRs), `cookie_secure` (bool) | `[]`, `false` | Request-time app checks read the saved snapshot live (proxy trust for client IP/login throttle/cookie/OIDC decisions, Secure-cookie posture). See the listener nuance below. |
| Attachments | `attachment_max_bytes` (int >= 1) | `26214400` (25 MiB) | Request-scoped live: saved change caps the next upload. |
| Custom fields | `custom_fields_per_project_limit` (int 1-1000) | `100` | Request-scoped live: the next enablement check uses the saved cap. |
| Retention | `retention_enabled`, `retention_activity_days`, `retention_interval_seconds`, `retention_batch_size`, `retention_max_per_run`, `retention_webhook_delivery_days`, `retention_webhook_delivery_max_per_subscription` | `true`, `90`, `900`, `500`, `5000`, `30`, `1000` | **restart_required**: persisted immediately, applied after the app process restarts (the retention loop starts with the startup snapshot). Webhook delivery retention only prunes finished deliveries; pending rows are the outbox and a replay chain is pruned bottom-up. |
| Scheduler and reminders | `scheduler_enabled`, `scheduler_interval_seconds`, `scheduler_batch_size`, `scheduler_max_attempts`, `reminder_due_soon_minutes`, `reminder_overdue_enabled`, `reminder_timezone` | `true`, `15`, `50`, `5`, `1440`, `true`, `UTC` | **restart_required**: persisted immediately, applied after the app process restarts (the scheduler loop starts with the startup snapshot). `reminder_timezone` must be an IANA name; a task can override or disable its due-soon lead. |
| Security | `mfa_enforcement` (enum `off`/`admins`/`all`), `mfa_grace_days`, `mfa_issuer`, `security_retention_days`, `security_export_max_rows` | `off`, `7`, `Dispatch`, `365`, `50000` | MFA policy/grace/issuer and the export cap are live (read at the next login or export); `security_retention_days` is **restart_required** because the retention loop starts with the startup snapshot. See `docs/security.md`. |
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

#### Secrets and the settings key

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

#### Legacy runtime env import (one-time)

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

#### Trusted proxies

`trusted_proxies` is the single forwarded-header authority: it drives
Dispatch's request-time checks (client IP, login throttling, cookie and OIDC
state-cookie decisions) and applies live after Save. uvicorn's listener-level
proxy-header handling is disabled in `python -m app`, so there is no
boot-time `forwarded_allow_ips` layer to disagree with the stored setting
(ADR 0019). An empty list trusts nobody: the direct peer is used.

#### Single-replica live refresh

Compose pins one app replica (realtime uses an in-process bus). A settings
PUT updates that process's effective snapshot so request-scoped fields
apply immediately; startup-only fields report `restart_required` and apply
after a restart. Multi-replica deployments are not supported today.

## MCP server

`mcp/dispatch-mcp/` is a standalone stdio MCP server that wraps this REST
API (workspaces, projects, boards, statuses, tasks, comments, search,
inbox, saved filters, automations, approvals, dashboards, templates, webhooks)
for MCP clients such as coding assistants. It is a
separate subproject with its own packaging and verification tiers; see
[`mcp/dispatch-mcp/README.md`](mcp/dispatch-mcp/README.md). Read tools are
always available, write tools register only with `DISPATCH_READ_ONLY=false`,
and destructive tools additionally require `confirm=true`. The surface can
be narrowed with `DISPATCH_TOOLSETS`/`DISPATCH_TOOLS`; `search_tools` and
`get_tool_details` discover only exposed tools, list tools default to 20 rows
with pagination hints, read tools accept `detail="concise"`, and tool errors
carry structured `code`/`fields`/`retryable`/`hint` details.

## Android app

`android/` is the native Android client (Kotlin + Jetpack Compose,
Android-only, minSdk 33). It talks to the same `/api/v1` REST and WebSocket
API as the web app and is built with a fixed Gradle module graph
(`:app`, `:core`, `:server`, `:feature:*`, `:devtools`) documented in
[`android/README.md`](android/README.md). The M0 slice covers manual server
setup (URL + `dsp_` API token, sealed with Android Keystore), project and
task browsing, and realtime activity hints; push, inbox, approvals, search
and offline support are M1. API tokens are created from the web UI
(Settings -> API tokens, session-only) and the token-entry screen is
`FLAG_SECURE`. Cleartext HTTP is allowed only for private/lab hosts, so an
emulator can reach the compose stack at `http://10.0.2.2:8888` (or `:8080`).
The Android CI job is path-filtered on `android/**` and `contracts/openapi-v1.json`
and runs `android/scripts/check.sh` (`assembleDebug`, `lintDebug`,
`testDebugUnitTest`, including an OpenAPI contract guard). No Firebase
configuration exists in M0.

## Webhooks

Projects can subscribe outbound HTTP endpoints to activity events. A project
admin/owner manages subscriptions from the project page (**Webhooks**) or the
API (`/api/v1/projects/{project_id}/webhooks`, plus `.../deliveries` for the
log, `.../test`, `.../replay` and `.../rotate-secret`); everyone else gets
the usual 403 (invisible projects stay 404).

Each request is a JSON POST signed with HMAC-SHA256 over
`<timestamp>.<body>` in `X-Dispatch-Signature: v1=<hex>`, with
`X-Dispatch-Timestamp`, `X-Dispatch-Event` and `X-Dispatch-Delivery` headers.
The durable outbox is fed from the committed activity event bus; a
lifespan dispatcher (serialised by a Postgres advisory lock) retries with
exponential backoff, dead-letters after the configured attempts and records
every response in the delivery log. Secrets are encrypted with
`DISPATCH_SETTINGS_KEY` and shown once at creation/rotation.

Private-network targets are denied by default (SSRF guard, re-checked before
every send, redirects never followed); an operator can explicitly allow them
with `DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS` or a scoped
`DISPATCH_WEBHOOK_ALLOWED_HOSTS` allowlist. Full details, the event
catalogue, payload shape, receiver verification snippet and configuration
table are in [`docs/webhooks.md`](docs/webhooks.md).

## Automations

Automation rules live at the project (**Automations** on the project page) or
workspace scope and react to task creation/updates, status changes, comments,
due-soon/overdue scans or an interval schedule. Conditions can test status,
category, assignees, priority, tags, dates, title/description and custom
fields. Actions run in order as the configured user: assign, set status,
priority, dates, tags, board or custom field, add a watcher or comment, notify
users, create a task/subtask, or call a project webhook.

Execution rides the existing infrastructure: the committed activity bus feeds
an idempotent run queue, and the scheduler executes each run as a durable
`automation.run` job (same retry, backoff and dead-letter handling as email
and reminders). Chain depth, a per-rule minute cap and unique dedupe keys stop
loops and storms; run logs keep per-action outcomes, duration and errors.
Management requires project/workspace admin, and a rule never acts as a user
who lost access. See [`docs/automations.md`](docs/automations.md).

## Backup and restore

Dispatch state is two things that must stay consistent with each other:

1. the **Postgres database** (in the `pgdata` volume under Compose), and
2. the **attachment files** (in the `attachments` volume under Compose).

Backing up only one of them loses data (rows pointing at missing files, or
files no row references).

### Backup producer (live — no quiet moment needed)

The supported way to take a backup is the in-repo producer, which runs
while the app keeps serving:

```sh
# From a checkout (needs a pg_dump with major >= the server major on PATH,
# or DISPATCH_PG_DUMP_BIN pointing at one):
python -m app.cli backup --output-dir /path/to/backups

# Under Compose (the app image ships a matching-major pg_dump, DATABASE_URL
# is already configured, and attachments live at /data/attachments):
docker compose run --rm -v "$PWD/backups:/backups" app \
  python -m app.cli backup --output-dir /backups
```

Configuration, in precedence order:

| Setting | CLI | Environment | Default |
| --- | --- | --- | --- |
| Output directory | `--output-dir` | `DISPATCH_BACKUP_DIR` | `<cwd>/data/backups` |
| `pg_dump` binary | `--pg-dump-bin` | `DISPATCH_PG_DUMP_BIN` | `pg_dump` on `PATH` |
| Attachments directory | `--attachments-dir` | `DISPATCH_ATTACHMENT_DIR` | `data/attachments` locally, `/data/attachments` under Compose |
| Database connection | — | `DATABASE_URL` | `app/config.py` |

The database password is parsed from `DATABASE_URL` and passed to
`pg_dump` via the `PGPASSWORD` environment variable only — never on the
command line, in the manifest, or in logs; error text is scrubbed of the
password in both raw and percent-encoded forms.

> **Warning:** `pg_dump` major version must be >= the server major.
> `pg_dump` refuses to dump a server newer than itself ("server version
> mismatch"). The producer checks this up front and fails with a clear
> error before publishing anything; point `--pg-dump-bin` /
> `DISPATCH_PG_DUMP_BIN` at a matching binary (or run the producer
> operator-side, or via the database container's own tools) when the
> default binary lags.

A finished set looks like:

```text
20261215T010203-456789Z-dispatch.dump            # pg_dump custom-format dump
20261215T010203-456789Z-attachments.tar.gz       # attachments tree as-is at backup time
20261215T010203-456789Z-manifest.json            # written last — see below
```

The manifest records the SHA-256 and byte size of each output file, a UTC
timestamp, the database name (never credentials), the Alembic version
stamp read from the database, the app version, and a per-file listing of
the attachments tarball (path, SHA-256, size per file).

**Atomicity:** each file is staged under a temporary name and renamed into
place, with the manifest renamed **last**. A set without a manifest is
incomplete — do not restore from it. A failed run (non-zero `pg_dump`,
missing binary, unreadable version stamp, version mismatch) exits
non-zero and leaves no publishable files behind: this run's staged and
already-renamed files are removed. Re-runs never overwrite earlier sets;
same-timestamp runs get a `-N` suffix.

**Consistency:** `pg_dump` takes a single-transaction snapshot (repeatable
read), so the dump is internally consistent at one point in time and the
app may stay live while it runs — concurrent writes appear whole or not at
all. The trade-off is duration: a long dump holds its snapshot open for
the whole run (delaying vacuum cleanup of rows deleted mid-dump).

**Attachments consistency:** uploads are write-once — bytes stream into a
`.part-` temp file and are atomically renamed into place under a fresh
server-generated key, and stored objects are never mutated afterwards
(`app/storage.py`). A plain per-file copy is therefore consistent per
file, and the producer archives the tree as-is, excluding in-progress
`.part-` temps (partial uploads) and never following symlinks. A file
deleted mid-copy (a soft-delete racing the backup) is skipped and
counted in the manifest (`skipped_vanished_files`) rather than failing
the run. The tarball is taken moments before the dump snapshot, not from one cross-set
transaction, so an upload or soft-delete racing the window between them
can skew the set in two bounded ways: an orphan file in the tarball with
no live row in the dump (harmless — the storage sweep reclaims it), or,
rarely, a live attachment row in the dump whose file was renamed into
place after the tarball was taken (the file still exists on the live
system; re-running the producer captures it). The restore procedure's
reconciliation check detects either case.

### What's in / what's out

| Data | In the backup set? | Notes |
| --- | --- | --- |
| Database contents (users, workspaces, projects, tasks, comments, activity, attachment metadata) | Yes — in the dump | Password, session, API-token and setup-token **hashes** travel in the dump; plaintext secrets never do |
| Runtime settings and encrypted secrets (`app_settings`, `app_setting_secret`) | Yes — in the dump | Non-secret settings are plain JSON in the dump; write-only secrets (for example the OIDC client secret) are ciphertext encrypted with `DISPATCH_SETTINGS_KEY` |
| Attachment files | Yes — in the tarball | Copied as-is at backup time; `.part-` temps excluded |
| Manifest (hashes, sizes, timestamp, database name, Alembic stamp, app version) | Yes | Written last; a set without one is incomplete |
| `DATABASE_URL` (and the discrete `DATABASE_*` variables Compose assembles it from) | **No — separate custody** | By name only, below; the producer never copies it |
| CSRF secret, realtime tickets, login throttle | No | Per-process or in-memory; re-minted/rebuilt on boot |
| Source code | No | Versioned in git |

### The secrets pair rule

Most secrets in Dispatch are one-way hashes: sessions, API tokens and the
setup token are opaque values stored only as SHA-256 hashes in the
database, passwords are Argon2id hashes in the database, and the CSRF
secret is a per-process random value re-minted on every boot. Those need no
separate key to restore.

There are two separate-custody items:

- **Database credentials**: the restored instance needs its own
  `DATABASE_URL` (or, under Compose, `DATABASE_PASSWORD` /
  `DATABASE_NAME` / `DATABASE_USERNAME` in its `.env`, from which Compose
  assembles `DATABASE_URL`) set by name before it can connect to the
  restored database. Those values are never copied into a backup set.
  Without them the restored instance cannot run at all.
- **`DISPATCH_SETTINGS_KEY`**: UI-owned write-only secrets in
  `app_setting_secret` (currently the OIDC client secret, if configured)
  are ciphertext in the dump encrypted with the key derived from this
  bootstrap variable. Keep the key in separate custody outside the backup
  set. Restoring the dump without the matching key leaves non-secret
  settings and the rest of the app usable, but stored secrets fail closed
  (OIDC stays disabled) until you either supply the matching key or set a
  working key, Clear the unreadable secret in Settings, and re-enter it.

Those values are never copied into a backup set.

Treat every backup set as confidential regardless: it contains password
hashes, session/API-token hashes, and encrypted secret ciphertext, so
anyone holding a set holds material worth attacking offline.

### Restore procedure

1. **Verify the set.** Check both output files against the manifest (a set
   without a manifest is incomplete — do not restore from it):

   ```sh
   sha256sum <stamp>-dispatch.dump <stamp>-attachments.tar.gz
   # compare with dump.sha256 / attachments.sha256 in <stamp>-manifest.json
   ```

2. **Restore into a fresh database** and place the attachments. The
   restore target must be empty first: `pg_restore` loads the dump's
   schema creation, so loading it into a database that already has data
   fails with already-exists errors. Under Compose that means removing
   the target deployment's volumes first:

   > **Warning:** `docker compose down -v` destroys the target deployment's
   > Postgres data and attachment files. That is the point — the verified
   > backup set is the source of truth for the restored instance. Do not
   > run this against a deployment whose current data you still need.

   ```sh
   docker compose down -v
   docker compose up -d db
   docker compose exec -T db pg_restore -U dispatch -d dispatch --no-owner < <stamp>-dispatch.dump
   docker run --rm -v dispatch_attachments:/dst -v "$PWD/backups:/src" postgres:19-alpine \
     tar xzf /src/<stamp>-attachments.tar.gz -C /dst
   docker compose up -d
   ```

   (`pg_restore` major must be >= the dump's format major; any current
   `pg_restore` from a matching-or-newer client works. Outside Compose,
   extract the tarball into whatever directory the restored instance's
   `DISPATCH_ATTACHMENT_DIR` names.) If your `.env` sets a non-default
   `DATABASE_NAME`/`DATABASE_USERNAME`, use those values instead of
   `dispatch`.

3. **Place the secrets by name.** Set `DATABASE_URL` — or, under Compose,
   `DATABASE_PASSWORD` / `DATABASE_NAME` / `DATABASE_USERNAME` in the
   restored instance's `.env` — to the restored database's credentials
   before starting the app, and set `DISPATCH_SETTINGS_KEY` to the key
   that encrypted any stored UI secrets in the dump (or a new key followed
   by Clear + re-enter in Settings). Take these values from separate
   custody, never from the backup set (they are not in it).

4. **Check the migration head.** The restored database's stamp should
   match `database.alembic_version` in the manifest:

   ```sql
   SELECT version_num FROM alembic_version;
   ```

   On startup the app upgrades an older stamp to head automatically
   (including its baseline-stamp recovery); a stamp **newer** than the
   deployed code understands means you restored onto older code — deploy
   matching code first instead of starting the older app against it.

5. **Boot and verify.** Start the stack, then:

   - `curl http://127.0.0.1:8080/api/v1/healthz` answers
     `{"status": "ok", ...}` (liveness only; it never touches the
     database). `GET /api/v1/readyz` answers 200 `ready` only when the
     database is reachable (503 `not_ready` otherwise, with
     `checks.database` reporting `ok`/`unavailable`/`not_configured`);
     `GET /healthz` and `GET /readyz` at the root serve the same handlers.
   - Sign in with a restored account and check that setup still shows as
     completed (`GET /api/v1/setup/status` reports
     `setup_completed: true` — the setup page also reflects this).
   - Spot-check row counts (projects, tasks, comments) against what you
     expect from before the backup, and confirm foreign keys join (e.g.
     attachment rows resolve to their tasks).
   - **Attachment reconciliation:** every non-deleted attachment row's
     file must exist in the restored tree with the row's `sha256`:

     ```sql
     SELECT storage_key, sha256 FROM attachment
     WHERE deleted_at IS NULL AND storage_key IS NOT NULL;
     ```

     Compare each `storage_key`/`sha256` pair against the restored
     attachments directory (the manifest's `attachments.files` listing
     gives the same pairs to check the tarball before restoring). A
     missing file means an upload raced the backup window (see the skew
     note above): the bytes are still on the live system, so re-take the
     backup or copy the file across. Orphan files with no live row are
     harmless and are reclaimed by the tidy-up below.

6. **Tidy up orphans.** A restore may carry files whose attachment row was
   soft-deleted (or that raced the backup window). A dry run (list only,
   the default) is always safe to run against a live app; stop the app
   before `--delete`, because an upload in flight renames its temp file
   into place before its database row commits, and sweeping inside that
   gap could strand the committed row without its file:

   ```sh
   docker compose stop app
   docker compose exec app python -m app.cli storage-sweep --delete
   docker compose start app
   ```

   That removes the candidates and prunes directories left empty. Objects
   referenced by a non-deleted attachment row are never listed, in-progress
   `.part-` upload temps are always excluded, and unreferenced objects
   less than the grace period old (1 hour by default; `--grace-hours`
   adjusts it, `0` sweeps everything else) are skipped as possibly
   in-flight uploads.

### Major-version upgrades

A Postgres major version cannot read an older major's data directory in
place. Postgres 19 stores its data under `/var/lib/postgresql/19/docker`; an
existing Postgres 18 `pgdata` volume holds `/var/lib/postgresql/18/docker`,
and the Postgres 19 official entrypoint refuses to start against it. Back up
the old instance first — the live backup producer above runs on Postgres 18
with a matching-or-newer `pg_dump` (and `pg_restore` for the later restore) —
and preserve that backup (and the old volume where possible) until the
upgraded instance is verified.

Choose one path before starting Postgres 19:

- **Dump and restore (recommended):** take a live backup set (plus
  `pg_dumpall --globals-only` if custom roles/grants exist), stop the old
  stack, and remove only the old `pgdata` volume (or use
  `docker compose down -v` and restore both volumes from the verified backup
  set, since it also removes `attachments`). Start Postgres 19 and restore
  with the restore procedure above into a fresh volume.
- **`pg_upgrade` / relocation:** with a full backup already taken, stop the
  old stack and run `pg_upgrade` from the Postgres 18 binaries into the new
  `19/docker` layout, or relocate the old data out of the paths the Postgres
  19 entrypoint guards before starting it. Keep the old volume until the new
  instance is verified; never point Postgres 19 at `18/docker`.

Attachments live in the separate `attachments` volume and survive the
database major upgrade; a full backup set includes them.

### Scheduling, encryption, shipping

The producer deliberately stops at writing one finished, timestamped set
(dump + attachments tarball + manifest) to a directory you choose.
Scheduling it, encrypting the set at rest, copying it off the host, and
alerting on missing or stale sets are operator tooling concerns that wrap
the producer from the outside — the set format (manifest last,
hash-verified, never overwritten) is the contract such tooling picks up,
and a restore drill like the one above is how you prove the whole chain
works. Nothing in the committed code or configuration names a scheduler,
an encryption tool, or a destination.

## Retention sweeps

Dispatch keeps its otherwise unbounded tables finite by default
(decision DP8). A background loop inside the app process sweeps, on a
bounded and metered basis:

| Table | Horizon | Notes |
| --- | --- | --- |
| `activity_event` (and its `inbox_read` receipts) | 90 days from `created_at` | Receipts are deleted with their activity, in the same batch. The inbox is derived from activity rows, so entries older than the horizon age out of the inbox whether read or unread. |
| `session` | Once `expires_at` has passed | The rows' own expiry (7-day absolute). Live and revoked-but-unexpired sessions stay. |
| `scheduler_job` (succeeded only) | 90 days from `finished_at` | Failed and dead-letter jobs stay for admin inspection/requeue; the `task_reminder` ledger remains the duplicate-delivery guard after a job row is swept. |
| `webhook_delivery` | 30 days from `created_at` for finished rows, plus a 1000-row cap per subscription | Pending rows are the outbox and are never pruned; a row with replay children is pruned only after them. Configure with `retention_webhook_delivery_days` / `retention_webhook_delivery_max_per_subscription` (`0` disables each bound). |
| `security_event` | `security_retention_days` (default 365; `0` keeps forever) | The security audit log (auth, MFA, sessions, tokens, admin/settings changes); separate from activity and exported only to instance admins. |

Each tick deletes in batches of `retention_batch_size` rows
per transaction (default 500), oldest first, up to `retention_max_per_run`
primary rows per table (default 5000), then waits
`retention_interval_seconds` (default 900). Enabling this on a live
install with a large backlog therefore removes old rows gradually over
successive ticks; there is no
big-bang delete, and re-runs are harmless once caught up.

The 90-day horizon is far longer than any realtime resync needs:
`activity_event.id` is the monotonic cursor clients replay after a
disconnect (`id > after_id`, oldest first), and deletes only ever
remove a prefix of that order. A client offline longer than the
horizon resumes with the surviving rows after its cursor; the
expired range is simply history that has aged out.

Everything else is kept: tasks, comments, and attachments are
product data (soft-deleted rows stay restorable), and orphaned
attachment files remain the manual stop-the-app `storage-sweep` CLI
described under Backup and restore. Webhook delivery retention is
separate from the activity horizon: deleting a subscription still
cascades its whole delivery log immediately.

To adjust or disable, edit the Retention fields in the instance-admin
Settings UI (`/settings`): `retention_enabled=false` stops every sweep,
`retention_activity_days=0` retains activity forever (sessions still
purge while retention is enabled), and the two webhook delivery bounds can
likewise be set to `0` to keep deliveries forever / disable the size cap. Retention settings are persisted
immediately but are **restart_required**: the sweep loop starts with the
startup snapshot, so changes take effect after the app process restarts
(the UI shows a restart banner listing the saved fields). Legacy
`DISPATCH_RETENTION_*` env values are imported once only (see
"Legacy runtime env import" above).

## Scheduler, recurring tasks and reminders

A scheduler loop in the app process (like the retention sweep, started by
the lifespan and stopped gracefully on shutdown) owns durable background
work. Leadership is a PostgreSQL session advisory lock `(0, "SCHD")`: one
process leads, a second stays a standby and retries instead of
double-claiming jobs. The leadership connection commits right after taking
the session lock, so it stays idle (no open transaction, no snapshot holding
back vacuum), and a lost lock (killed backend, restart) is detected on the
next tick and reacquired. Jobs live in the `scheduler_job` table with
attempts, backoff, a unique idempotency key and a `dead_letter` state after
`scheduler_max_attempts`; instance admins can inspect counts and history and
requeue failed jobs at `/scheduler` (API: `/api/v1/admin/scheduler/*`).

Reminders are enqueued by a bounded scan of unfinished tasks with due dates
inside the reminder window, then delivered as system `activity_event` rows
(`task.due_soon` / `task.overdue`) with a NULL actor -- exactly what the
derived inbox already shows the assignee, creator and watchers. The same
events also write durable notification rows that E06's email/digest pipeline
delivers when SMTP is configured (see "Notifications and email"). The
scan is a page, not a starvation cap: (task, kind, due date) triples that
already have a job or ledger row are excluded, so later tasks are reached
even past the page size. Due dates are calendar dates, so a minute lead
rounds up to whole days. The `task_reminder` ledger's unique (task, kind,
due date) constraint plus the job idempotency key make delivery exactly-once
even across retries.

Recurrence rules (`task_recurrence`) support `daily`, `weekly` (with
weekdays), `monthly` (with month days), `yearly`, an `interval`, an optional
`until_date` and an IANA `timezone`. The API also accepts the supported
RRULE subset (`FREQ`, `INTERVAL`, `BYDAY`, `BYMONTHDAY`, `UNTIL`). When a
recurring task enters a done status, the task is copied into the next
occurrence with the rule's timezone-aware next due date; the rule moves to
the successor and the `task_recurrence_occurrence` ledger's unique
(recurrence, source task) pair guarantees exactly one successor even if the
task is reopened and completed again. A completion later than the due date
skips straight to the next future occurrence instead of backfilling. UNTIL
deactivates the rule when no occurrence remains. A status category change to
done also materialises successors for the recurring tasks it bulk-completes,
through the same ledger. Status transitions still go through the single
owner in `app.services.task_status`.

Configure a rule per task in the task detail slideover ("Repeat & reminders")
or with `PUT /api/v1/tasks/{task_id}/recurrence` (`version` is the task's
optimistic version); `GET` returns the rule and `DELETE` removes it. The
task's `reminder_lead_minutes` overrides the instance due-soon lead
(`null` = default, `0` = disabled for that task).

## Notifications and email

The in-app inbox is still **derived** from activity (nothing is copied into
it), so assignment/watch changes apply retroactively. Alongside each relevant
activity row, Dispatch writes a durable `notification` record for the
affected user; that record is what email and digests are built from, and it
is idempotent per (user, activity).

**Per-user preferences** (`/settings/notifications`, or
`GET/PUT /api/v1/notification-preferences`): in-app on/off, email on/off,
email cadence (`immediate`, `daily`, `weekly`, `off`), digest hour and IANA
timezone, plus project/task mutes (`/api/v1/notification-mutes`). In-app off
empties the Inbox and its nav badge; mutes hide their project/task from the
Inbox and suppress email. Updates are versioned (`expected_version`, 409 on a
stale write). Every notification email carries an unsubscribe link
(`/unsubscribe#token=...`, a URL fragment so the bearer never reaches the
server or a Referer header); only the token's SHA-256 is stored, and using it
turns email and digests off (transactional password-reset/invitation mail is
unaffected). Users can re-enable email in preferences at any time. Queued
messages are re-checked at send time, so mutes, unsubscribes and membership
removal also stop mail that was already queued.

**Delivery**: SMTP is configured by instance admins in Settings (host, port,
`starttls`/`ssl`/`none`, optional username, write-only password encrypted
with `DISPATCH_SETTINGS_KEY`, from address/name, timeout, and
`public_base_url` for links). The Settings page also shows transport status,
offers a synchronous **send test email**, and lists the durable outbox with
retry for failed/dead-letter messages. Delivery itself is ordinary E09
scheduler work: a scan enqueues `email.send` jobs for due outbox rows (one
attempt key per row/attempt) and `notification.digest` jobs at each user's
local digest hour, so retries, backoff, dead letters, leadership and admin
visibility all come from the existing scheduler rather than a second loop.
Templates are code-owned and versioned; the outbox stores the rendered
subject/body plus `(template_key, template_version)` so a retry sends exactly
what was enqueued. SMTP transport is at-least-once by nature; the unique
enqueue key and row locks prevent duplicate messages in normal operation.
The SMTP password is never logged, returned by the API, or stored in the
outbox. Delivered notifications, sent outbox rows and expired tokens follow
the finite-retention sweep.

**Password reset and invitations (E24 primitives)**: the same hashed-token
discipline backs both flows. `POST /api/v1/auth/password-reset/request`
accepts a username or email and always answers `202 {"status": "accepted"}`
(no account enumeration; the in-process throttle speed-bumps repeated
requests). For an existing account with an email address, a 32-byte URL-safe
token is emailed; only its SHA-256, purpose and expiry (60 minutes) are
stored. `POST /api/v1/auth/password-reset/confirm` redeems it under a row
lock, validates the password policy before consuming it, sets the Argon2id
hash and revokes every session. Admins can invite a passwordless account
with `POST /api/v1/admin/users/{user_id}/invitation` (email configured
required), and `POST /api/v1/auth/invitation/accept` sets its first password
(7-day token; an account that already has a password is refused so a stale
invitation can never take one over). The security work in E24
(MFA, audit, session revocation) builds on these primitives directly; see
`docs/security.md` and `docs/notifications.md` for the endpoint and
data-model details.

## Database connection budget

Postgres is provisioned with `max_connections=200` (`POSTGRES_INITDB_ARGS`
in `compose.yaml`). Every production engine is built by
`app.db.create_engine` with explicit pool settings (from `Settings`'s
`DISPATCH_DB_*` variables, defaults below) — never SQLAlchemy's implicit
defaults:

| Setting | Default |
|---|---|
| `pool_size` | 10 |
| `max_overflow` | 5 |
| `pool_timeout` | 30s |
| `pool_recycle` | 3600s |
| `pool_pre_ping` | true |
| `statement_timeout` (web/CLI connections) | 60000ms (`0` disables) |

Worst case per app process is `pool_size + max_overflow` = **15**
connections. The startup migration lock's pinned connection is drawn from
the migration engine's pool, so it is inside that 15, not additive; the
scheduler's advisory-lock leadership connection is likewise drawn from the
web engine's pool for the life of the process (a standby process connects
only for its retry probe), so it is inside that 15 too, not additive; the
table still reserves headroom beyond the raw sum for admin/`psql` sessions
and a concurrently running operator CLI (`create-admin` / `storage-sweep`,
each its own short-lived process with the same pool settings):

| Topology | Worst case | Share of 200 |
|---|---|---|
| Default Compose: 1 app process | 15 | 7.5% |
| + 1 concurrent CLI process | 30 | 15% |
| 2 app processes (not supported today — see below) | 30 | 15% |
| 4 app processes | 60 | 30% |
| 8 app processes | 120 | 60% |

Even 8 processes stay under the ~70% ceiling (140 of 200). Scaling beyond
that, or raising the `DISPATCH_DB_*` pool sizes, requires re-running this
arithmetic and raising `max_connections` to match. Multiple app processes
are not supported today regardless: realtime events travel over an
in-process bus, so Compose pins exactly one app replica (see
`AGENTS.md`); the multi-process rows are budget headroom only.

> **Existing volumes (major upgrade):** the `pgdata` volume is mounted at
> `/var/lib/postgresql`. Postgres 19 keeps its data under
> `/var/lib/postgresql/19/docker`; an existing Postgres 18 volume
> (`18/docker`) is refused by the Postgres 19 entrypoint and is not upgraded
> in place. Back up and migrate via "Major-version upgrades" above before
> starting Postgres 19, preserving the old data until the new instance is
> verified.
>
> **Existing volumes (settings):** `POSTGRES_INITDB_ARGS` is applied only
> when Postgres first initialises an empty data directory. An existing
> `pgdata` volume keeps its current `max_connections` (the image default
> when unset) until an operator runs
> `ALTER SYSTEM SET max_connections = 200;` and restarts the `db`
> service — or recreates the volume from a backup. This change does not
> touch a live database.

Per-role `statement_timeout`: web and CLI engines set it per connection
(asyncpg `server_settings` at connect time, the Ampy3 pattern). Migration
engines — `init_db`'s temporary engine, the lifespan's migration engine,
and the bare `alembic` CLI (`NullPool`, one connection) — run with it
disabled, because DDL and the session advisory-lock wait can legitimately
exceed any query timeout. There is no `LISTEN`/`NOTIFY` connection today
(realtime is an in-process bus, single replica by design); if one is ever
added it must use a dedicated connection with `statement_timeout`
disabled so an idle listener is never cancelled.

## Metrics

`GET /metrics` serves Prometheus text format for scraping:

- `dispatch_http_requests_total{method, route, status}` and
  `dispatch_http_request_duration_seconds{method, route}` (RED). The
  `route` label is always a route **template** (e.g.
  `/api/v1/tasks/{task_id}`) — ids and raw paths never appear in labels;
  requests that match no route (404s, SPA fallback, guard rejections
  before routing) collapse to the single bounded value `unmatched`.
  Latency is measured to response start, scrapes of `/metrics` itself are
  not counted, and WebSocket traffic is represented by the gauge below
  rather than HTTP RED.
- `dispatch_realtime_connections` — live realtime WebSocket connections
  in this process (no labels).
- `dispatch_scheduler_jobs{status}` (bounded job-status labels),
  `dispatch_scheduler_last_tick_timestamp_seconds` and
  `dispatch_scheduler_leader` — scheduler queue depth, last completed
  tick and whether this process holds the advisory lock.

- Process/platform/GC collectors (`process_*`, `python_info`,
  `python_gc_*`) from the serving process itself. Dispatch runs as a
  single app process (compose pins one replica; realtime is in-process),
  so the in-process collectors are used and multiprocess mode is
  deliberately not configured. Note `process_*` series require `/proc`
  and are absent on platforms without it (e.g. Windows dev runs); the
  production Linux containers serve them.

The endpoint is **unauthenticated by design**: Prometheus scrapers do not
carry credentials, so anyone who can reach it can read it. It reveals the
route inventory and process statistics, so restrict it at your reverse
proxy (allowlist the scraper, or block the path) and keep it off any
publicly reachable surface — with the default loopback bind this needs no
extra work, but if you widen `DISPATCH_BIND_HOST`, gate `/metrics` at
the proxy. No Prometheus or Alertmanager is shipped with Dispatch:
`/metrics` is scrape-ready for operator-provided monitoring. Finally,
instrumentation is fail-open (a metrics failure never breaks a request;
only a broken scrape itself may error).

## Alerting

For operators running their own Prometheus/Alertmanager, symptom alert
rules (scrape failure, readiness via an operator prober, HTTP 5xx burn)
with a runbook per alert live in [docs/alerting.md](docs/alerting.md).
No Prometheus or Alertmanager is shipped (DP9): those rules are
docs-only, grounded in the series above, and the same page records the
known signal gaps (realtime gauge, retention, backup age) instead of
inventing rules for them.

## Development

```sh
uv sync --frozen
uv run pytest
python tools/verify.py   # the full CI gate: lockfile, lint, format, types, tests
python -m app            # run the backend directly (reads .env / environment); mounts web/dist if present
```

Tests run against real PostgreSQL 19 (there is no SQLite path). For the test
step, `tools/verify.py` starts a throwaway `postgres:19-alpine` container on a
free loopback port — the same digest `compose.yaml` deploys — and removes it
afterwards; CI mirrors this with a `services: postgres` container. Both use the
`dispatch_test` database. To use an existing server instead, set
`DISPATCH_TEST_DATABASE_URL` to a PostgreSQL 19 database whose name contains
`_test` (for example `postgresql+asyncpg://dispatch:dispatch@127.0.0.1:5432/dispatch_test`)
before running `uv run pytest`. The fixtures truncate every table and the
migration tests drop the `public` schema, so the suite refuses any database
without that marker unless `DISPATCH_TEST_ALLOW_DESTRUCTIVE=1` is set to
acknowledge the data loss. The role must own the database and be able to
create/drop scratch databases (the guard's own tests do this).

### Schema migrations

Startup runs `alembic upgrade head` with the baseline-stamp recovery in
`app/db.py`. The whole check/restamp/upgrade sequence is serialised by a
PostgreSQL session advisory lock keyed `(0, 0x4D494752)` (`"MIGR"`), released