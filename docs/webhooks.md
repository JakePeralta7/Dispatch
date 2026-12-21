# Outbound webhooks

Dispatch can POST signed JSON to project-scoped HTTP endpoints whenever a
task, comment, project or status activity event commits. Subscriptions are
managed by project admins/owners (API or the **Webhooks** button on the project
page); the delivery log is visible there too.

## Subscription model

Each `webhook_subscription` row belongs to one project and stores:

- the target `url` (absolute http(s), no userinfo/fragment),
- the HMAC `secret` as Fernet ciphertext (encrypted with
  `DISPATCH_SETTINGS_KEY`; the plaintext is returned only by create and
  rotate-secret responses),
- the subscribed `event_types`,
- an `is_active` flag,
- the creator.

Deleting a subscription deletes its delivery rows (`ON DELETE CASCADE`).

## Event catalogue

| Event | Source activity |
| --- | --- |
| `task.created` | `task.created` (create and duplicate) |
| `task.updated` | `task.field_changed`, recurrence change/remove, tag/watcher/relation add/remove |
| `task.moved` | `task.moved` |
| `task.deleted` / `task.restored` | the matching task activity |
| `comment.created` / `comment.updated` / `comment.deleted` | comment activity |
| `comment.mentioned` / `comment.resolved` / `comment.unresolved` | the matching collaboration activity |
| `attachment.created` / `attachment.deleted` | attachment activity |
| `project.updated` / `project.archived` | project mutations (a PATCH that archives emits `project.archived`); overview and resource-link edits also emit `project.updated` |
| `project.status_updated` | project status-update created/edited/deleted (the overview health history) |
| `project.imported` | archive import |
| `status.created` / `status.updated` / `status.deleted` | status mutations |
| `task.approval_requested` | `task.approval_requested` |
| `task.approval_decided` | `task.approval_approved` / `changes_requested` / `rejected` |
| `task.approval_cancelled` | `task.approval_cancelled` |
| `webhook.test` | the "Send test" action only |
| `automation.rule_fired` / `automation.rule_failed` | automation rule activity (rule id/name and action types in `changes`) |

The outbox is fed from the existing in-process event bus after the activity
transaction commits: for each committed event the subscriber maps the verb to
an event type, matches active subscriptions for the project that selected that
type and inserts one pending `webhook_delivery` row per match. A partial
unique index on `(subscription_id, activity_id)` (replays excluded) keeps a
double publish from duplicating a delivery.

`project.imported` is recorded on the newly created project, but a
subscription cannot pre-exist for a project that does not exist yet, so it is
not deliverable in practice; the event stays in the catalogue for a future
workspace-level subscription. Project deletion is deliberately *not* a
webhook event: the project's subscriptions are deleted with it (and workspace
deletion removes every project subscription in it), so nothing could receive
it -- the activity log still records the deletion. Use `project.archived` for
end-of-life integrations. With `DISPATCH_WEBHOOKS_ENABLED=false` the
outbox subscriber is not registered at all (no rows accumulate), while
subscriptions remain manageable and queued test/replay rows wait for a
restart with the flag enabled. The payload is
stored at enqueue time so retries and replays deliver the exact same bytes:

```json
{
  "event": "task.created",
  "activity_id": 42,
  "activity_verb": "task.created",
  "project_id": 7,
  "task_id": 123,
  "actor_id": 3,
  "changes": null,
  "occurred_at": "2026-12-20T12:00:00+00:00"
}
```

Editor content is never included: `changes` follows the activity log, which
records description edits as a marker only.

The outbox write happens after the activity transaction commits (the bus is
post-commit by design), so a process crash in that short window loses that
one notification -- the activity log remains authoritative. Once a delivery
row exists, delivery is at-least-once.

## Request format

```
POST <subscription url>
Content-Type: application/json
User-Agent: Dispatch-Webhook/0.1
X-Dispatch-Event: task.created
X-Dispatch-Delivery: 987
X-Dispatch-Timestamp: 1766232000
X-Dispatch-Signature: v1=<hex HMAC-SHA256>
```

The signature is `v1=` plus the hex HMAC-SHA256 of
`f"{timestamp}.".encode("ascii") + body` keyed by the subscription secret.
Verify it in constant time, reject timestamps outside a small window (for
example five minutes), and dedupe on `X-Dispatch-Delivery`:

```python
import hashlib
import hmac

def verify(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    expected = "v1=" + hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)
```

## Delivery, retries and dead letters

- The dispatcher is an in-process lifespan loop (like the retention sweep).
  A Postgres transaction-scoped advisory lock per tick
  (`pg_try_advisory_xact_lock(0, "WHKS")`) serialises the housekeeping pass
  and claim coordination; the actual no-double-send guarantee after the
  restructure is the short lease transaction with `FOR UPDATE SKIP LOCKED`,
  since the HTTP send happens outside any lock. Multi-replica is still not a
  supported deployment (the event bus is in-process).
- A 2xx response marks the delivery `succeeded`. 5xx, timeouts, transport
  errors **and transient DNS/resolution failures** retry with exponential
  backoff (`webhook_retry_base_seconds` doubling, capped at
  `webhook_retry_max_seconds`). 408/425/429 retry and honour an integer
  `Retry-After`. Other 4xx responses dead-letter immediately; a malformed URL
  or a private/reserved target is a permanent policy denial and dead-letters
  at once.
- After `webhook_max_attempts` the row becomes `dead_letter`.
- A 410 response disables the subscription (the receiver says it is gone)
  and dead-letters every other pending row for it.
- `test` and `replay` refuse a disabled subscription with 409
  `webhook_inactive`.
- Claimed rows are leased in a short transaction; the HTTP send happens
  outside it, so a slow receiver never holds row locks or a database
  transaction open. Sends are serial within one dispatcher tick (head-of-line
  blocking is an accepted single-replica limitation).
- Delivery is at-least-once: a crash between the HTTP call and the database
  commit replays the row. Receivers should be idempotent on
  `X-Dispatch-Delivery`.
- The delivery log stores the response status, a truncated response body
  (2 KiB), the last error and the attempt count. `replay` queues the stored
  payload as a fresh delivery.

## Retention

Finished deliveries (`succeeded` / `dead_letter`) are pruned by the existing
retention sweep:

| Bound | Default | Setting |
| --- | --- | --- |
| Age | 30 days | `retention_webhook_delivery_days` (`0` keeps forever) |
| Rows per subscription | 1000 newest finished | `retention_webhook_delivery_max_per_subscription` (`0` disables) |

Pending rows are the outbox and are never pruned. Pruning is bottom-up: a
delivery with replay children is left for a later sweep, so an original with a
pending replay survives until that replay is terminal (the self-FK is
`ON DELETE CASCADE`, but retention only deletes leaves and re-checks the
predicate in the delete). The size cap is best-effort for such anchored replay
groups; the age horizon is the ultimate bound. The sweep is bounded by
`retention_batch_size` / `retention_max_per_run` like the other tables, and
deleting a subscription still cascades its entire log immediately.

## SSRF policy

Targets are validated when a subscription is written and again immediately
before every send:

- only absolute `http`/`https` URLs without userinfo or fragments;
- every address the host resolves to must be public. Private, loopback,
  link-local, multicast, reserved, unspecified, carrier-grade NAT and
  benchmark ranges are denied;
- redirects are not followed, so a public target cannot bounce the
  dispatcher into a private network;
- resolution failures (DNS hiccup, resolver timeout) are transient and retry with backoff; a resolved private/reserved address is a permanent denial;
- operators can explicitly allow private targets with
  `DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS=true` or scope an allowlist of
  hostnames/CIDRs with `DISPATCH_WEBHOOK_ALLOWED_HOSTS` (comma-separated).

There remains a small DNS-rebinding window between validation and connect;
keep the dispatcher on a network where that matters only for explicitly
trusted operators, or allowlist exact hosts.

Delivery HTTP deliberately runs with `trust_env=False`: `HTTP_PROXY`,
`HTTPS_PROXY` and netrc environment variables are ignored so a proxy cannot
resolve/connect on the dispatcher's behalf and bypass the SSRF check. Custom
CA bundles are still honoured explicitly through `SSL_CERT_FILE` /
`SSL_CERT_DIR` (otherwise httpx's default verification applies).

## Configuration (bootstrap environment)

| Variable | Default | Purpose |
| --- | --- | --- |
| `DISPATCH_WEBHOOKS_ENABLED` | `true` | Register the outbox subscriber and start the dispatcher loop. `false` disables both; subscriptions stay manageable and queued rows wait for a restart with it enabled. |
| `DISPATCH_WEBHOOK_DISPATCH_INTERVAL_SECONDS` | `5` | Tick interval. |
| `DISPATCH_WEBHOOK_TIMEOUT_SECONDS` | `10` | Per-request HTTP timeout. |
| `DISPATCH_WEBHOOK_MAX_ATTEMPTS` | `8` | Attempts before a dead letter. |
| `DISPATCH_WEBHOOK_RETRY_BASE_SECONDS` | `30` | First backoff delay. |
| `DISPATCH_WEBHOOK_RETRY_MAX_SECONDS` | `3600` | Backoff cap. |
| `DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS` | `false` | Allow SSRF-denied targets. |
| `DISPATCH_WEBHOOK_ALLOWED_HOSTS` | empty | Comma-separated hostnames/CIDRs allowed despite the private-range rule. |

These are deployment/security plumbing, so they are bootstrap env-only, not
runtime Settings UI values. The secret ciphertext uses the same
`DISPATCH_SETTINGS_KEY` as other stored secrets; without it, creating or
rotating a webhook fails with `settings_key_missing`.
