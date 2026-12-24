# Operations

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
described under [Backup and restore](backup-restore.md). Webhook delivery retention is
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
[Legacy runtime env import](configuration.md#legacy-runtime-env-import-one-time)).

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
delivers when SMTP is configured (see [Notifications and email](#notifications-and-email)). The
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
`security.md` and `notifications.md` for the endpoint and
data-model details.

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
with a runbook per alert live in [alerting.md](alerting.md).
No Prometheus or Alertmanager is shipped (DP9): those rules are
docs-only, grounded in the series above, and the same page records the
known signal gaps (realtime gauge, retention, backup age) instead of
inventing rules for them.
