# Notifications and email

E06 adds the outbound half of Dispatch's notification system: SMTP transport,
a durable email outbox, per-user routing preferences, digests, mutes,
unsubscribe tokens, inbox filters and the password-reset/invitation
primitives E24 builds on. Migration `0016_notifications_email` owns the schema.

## Design

The **in-app inbox stays derived**. `GET /api/v1/inbox` computes entries live
from `activity_event` (actor is not me; I am the primary or a co-assignee,
creator or watcher, or
the event names me as newly mentioned; the project is visible). Project-scoped
entries (status updates and their discussion, EAB-98) have no task: they appear
when I hold the durable `notification` row for the activity, i.e. exactly the
users the fan-out targeted. Nothing is copied into it, so changing an assignee
or watcher applies retroactively.

`notification` is a **durable side record**, not an inbox replacement. Event
sites (comment create, task assignment, reminder job) insert one row per
affected user with the title, excerpt, URL path and template context. The
partial unique index `(user_id, activity_id)` makes replay idempotent (comment
and reminder events link their activity row; assignment rows have no activity
id because the patch activity is written after the notification).

Email is a second-stage scan over those rows, which is why preferences are
read at delivery time:

1. `scan_immediate_notifications` selects fresh unemailed notifications whose
   owner has `digest_cadence = immediate`, an email address, and no matching
   project/task mute, renders the versioned template and inserts an
   `email_outbox` row (unique `notification.email:<id>` key).
2. `scan_notification_digests` enqueues one `notification.digest` job per
   user/cadence/period once the user's local clock reaches `digest_hour`.
3. `scan_email_outbox` turns due outbox rows into `email.send` scheduler jobs
   (key `email.send:<id>:<attempt>`); `handle_email_job` sends through SMTP
   and advances the row to `sent`, `failed` (with backoff) or `dead_letter`.

All three run inside the existing E09 scheduler tick, so leadership, retry,
dead letters and admin visibility are shared. A missing preference row means
the defaults (in-app on, email on, push on, daily digest at 08:00 in UTC). The
scheduler loop reloads the runtime settings snapshot each pass, so SMTP and
VAPID edits apply without a restart.

Web push is a third channel over the same durable rows: when web push is
configured, a scan enqueues one idempotent `push.send` job per fresh unpushed
notification of a user with a live subscription, and the handler re-checks
the `push_enabled` preference, account state, project visibility and mutes
before encrypting a generic, id-only payload for each device. See
`docs/pwa.md` "Push notifications" for the VAPID setup, payload privacy and
failure/cleanup rules.

## Data model

| Table | Purpose |
| --- | --- |
| `notification_preference` | One row per user: in-app/email switches, cadence, digest hour/timezone, optimistic `version`. |
| `notification_mute` | Muted project or task (exactly one target per row; partial unique per user/target). |
| `notification` | Durable per-user record: type, task/project links, activity link, title/body/url, JSONB payload, `read_at`, `emailed_at`, `pushed_at`. |
| `push_subscription` | One browser push endpoint per device with its `p256dh`/`auth` client keys, owner, labels, `last_used_at` and failure count (unique endpoint). |
| `notification_unsubscribe_token` | SHA-256 of a footer token, expiry, last-use stamp. Reusable until expiry. |
| `email_outbox` | Rendered subject/text/html, template key/version/context, status, attempts, max attempts, next attempt, last error, sent stamp, unique idempotency key. |
| `email_action_token` | SHA-256 of a password-reset or invitation bearer, purpose, expiry, `used_at`. |

Statuses: outbox `pending -> sent | failed -> dead_letter` (or `cancelled`
when delivery-time suppression stops it; admin retry resets to `pending`);
notification types `mention`, `assignment`, `comment`, `due_soon`,
`overdue`, `project_update` (a project status update, project-scoped with
`task_id` null), `approval_requested`, `approval_decided`, and the reserved
`task_update` (no producer yet; `read_at` is likewise reserved for future
in-app consumers of the durable rows); digest cadences `off`, `immediate`,
`daily`, `weekly`.

## SMTP settings (Settings UI)

Section **Email**: `email_enabled`, `smtp_host`, `smtp_port`,
`smtp_security` (`starttls` | `ssl` | `none`), `smtp_username`,
`smtp_password` (write-only secret encrypted with `DISPATCH_SETTINGS_KEY`),
`smtp_from_address`, `smtp_from_name`, `smtp_timeout_seconds`,
`public_base_url`. `GET /api/v1/settings` returns
`smtp_password_configured`, never the password or its ciphertext.

The admin panel below the form shows `GET /api/v1/admin/email/status`
(configured/enabled, from address, outbox counts), a synchronous test send
(`POST /api/v1/admin/email/test`, optional `to_address`, defaults to the
admin's own address), the recent outbox
(`GET /api/v1/admin/email/outbox?status=&limit=&offset=`) and
`POST /api/v1/admin/email/outbox/{id}/retry` for failed/dead-letter rows.
These routes live under `/admin`: session-only, never reachable with an API
token or from MCP.

## User API

| Method and path | Purpose |
| --- | --- |
| `GET/PUT /api/v1/notification-preferences` | Read / versioned update (`expected_version`, 409 `preference_conflict`); includes the `push_enabled` switch. |
| `GET /api/v1/push/config` | Whether web push is enabled plus the public VAPID key (never the private one). |
| `GET/POST /api/v1/push/subscriptions` | List / register the caller's push devices (endpoint + client keys, labels). |
| `DELETE /api/v1/push/subscriptions?endpoint=` or `/{id}` | Remove this browser or a listed device (owner-scoped, idempotent 204). |
| `GET /api/v1/notification-mutes` | List the caller's mutes with joined names. |
| `POST /api/v1/notification-mutes` | Mute exactly one `project_id` or `task_id` (invisible target: 404). |
| `DELETE /api/v1/notification-mutes/{id}` | Remove a mute (someone else's: 404). |
| `POST /api/v1/notification-unsubscribe-token` | Mint a footer token for the caller (shown once). |
| `POST /api/v1/notifications/unsubscribe` | Public, CSRF-guarded: disable optional email from a footer token (idempotent). |
| `GET /api/v1/inbox` | Filters: `unread_only`, `type` (`mention`, `comment`, `assignment`, `reminder`, `task`, `project`, `approval`), `project_id`, `task_id`, `before_id`, `limit`. |
| `GET /api/v1/inbox/unread-count` | Nav badge count under the same visibility/mute/preference rules. |
| `GET/POST /api/v1/inbox/read`, `/inbox/read-all` | Existing read-state endpoints. |

The web surfaces these in Inbox (URL-backed filters), the nav badge and
`/settings/notifications` (routing + mutes). `/unsubscribe` is a public SPA
route: an email footer link opens it and the page posts the token.

### Delivery-time rechecks and leases

Immediate and digest scans re-authorize each recipient against the live
project visibility before enqueueing, and the outbox re-checks at send time:
a mute, unsubscribe, preference change, disabled account or project-member
removal after a message was queued cancels it (`cancelled` status) instead
of delivering it. A sender claims a row by moving `next_attempt_at` forward
(a 300 s lease) and commits before the blocking SMTP conversation, so no row
lock or scheduler transaction is held across network I/O; a crashed sender's
lease expires and the reclaimed scheduler job retries (at-least-once).

Unsubscribe, password-reset and invitation links carry their bearer in the
URL **fragment** (`/unsubscribe#token=...`, `/reset-password#token=...`,
`/accept-invitation#token=...`): fragments never reach the server or a
Referer header, and the SPA posts the token in a request body. Only SHA-256
hashes are stored. The public unsubscribe route is still CSRF-guarded (the
page primes `/auth/csrf` first).

Defaults are explicit: a user without a preference row has in-app on, email
on and a **daily digest at 08:00 in UTC**. Admins enabling SMTP therefore
enable digest mail for existing users; every message has an unsubscribe link
and users can switch to immediate, weekly or off at any time.
## Password reset and invitation (E24 primitives)

Both flows use `email_action_token`: the plaintext is a `dna_`-prefixed
32-byte URL-safe value emailed to the user; only its SHA-256, purpose and
expiry are stored. Redemption locks the token row, validates expiry/purpose,
then locks the user row before mutating it, so concurrent redemptions serialize
and a second one sees `used_at`.

- `POST /api/v1/auth/password-reset/request` `{username_or_email}` ->
  `202 {"status":"accepted"}` always (no account enumeration; repeated
  requests are throttled per source IP). Existing, enabled users with an
  email get a 60-minute link to `{public_base_url}/reset-password#token=...`.
- `POST /api/v1/auth/password-reset/confirm` `{token,new_password}` ->
  validates the password policy (a failed policy leaves the link usable),
  stores the Argon2id hash, revokes all sessions and consumes the token.
- `POST /api/v1/admin/users/{user_id}/invitation` (instance admin; requires
  configured email) -> 7-day invitation link for a **passwordless** account.
  Today only SSO provisioning creates passwordless accounts; the admin Users
  page queues this for such a user (the endpoint remains the primitive).
  A malformed stored address answers 422, never 500.
  An account that already has a password is 409: use reset instead, so a
  stale invitation can never take over an account.
- `POST /api/v1/auth/invitation/accept` `{token,password}` -> sets the first
  password, consumes the token and leaves session creation to normal login.

New purposes (self-service signup, email verification, SSO account linking)
can be added to the same table and reuse the hashed-token, locked-redemption
and templated-email helpers; no token handling needs to change. The E24
security surface (MFA, session management, security audit) is documented in
`docs/security.md`.

## Secrets and logging

- The SMTP password and the web-push VAPID private key are runtime secrets:
  Fernet ciphertext in `app_setting_secret`, write-only in the API, never in
  the outbox or a push payload, and only present in the effective `Settings`
  snapshot as `SecretStr` values. Push endpoints and client keys are device
  capability material: never returned by the API and never logged.
- Transport errors are reduced to an exception type plus a redacted, bounded
  detail (`app.log_redaction.redact_text`) before they reach `last_error` or
  logs. Unsubscribe/action tokens and their hashes are never logged.
- Per-user action tokens are single-use; unsubscribe tokens are reusable
  until expiry so unsubscribing from one old email does not break the footer
  of every other email.

## Known limitations

- SMTP delivery is at-least-once: a crash between sending and committing can
  resend. There is no bounce/complaint handling or DKIM signing (the relay
  owns that), matching the single-replica, no-external-worker design.
- Digests and immediate mail require `scheduler_enabled`; with the scheduler
  off, outbox rows queue but nothing is sent.
- The retention loop now sweeps delivered `notification` rows, sent/cancelled
  `email_outbox` rows past the activity horizon, and expired unsubscribe/
  action tokens. Failed and dead-letter outbox rows stay for admin retry.
- The unsubscribe route still passes the normal CSRF middleware (the SPA
  primes `/auth/csrf` first); it is unauthenticated but not CSRF-exempt.
- Web push is best effort: the push service may drop a message (TTL,
  offline device) and there is no delivery receipt. Rotating VAPID keys
  invalidates every subscription (re-enabling on a device re-subscribes it with
  the new key). The mobile target is Android; iOS/Safari push is out of scope,
  and a browser that denies notifications simply keeps in-app/email.
