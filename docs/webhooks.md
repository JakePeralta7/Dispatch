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
| `task.updated` | `task.field_changed`, tag/watcher/relation add/remove |
| `task.moved` | `task.moved` |
| `task.deleted` / `task.restored` | the matching task activity |
| `comment.created` / `comment.updated` / `comment.deleted` | comment activity |
| `attachment.created` / `attachment.deleted` | attachment activity |
| `project.updated` / `project.archived` / `project.deleted` | project mutations |
| `project.imported` | archive import |
| `status.created` / `status.updated` / `status.deleted` | status mutations |
| `webhook.test` | the "Send test" action only |

The outbox is fed from the existing in-process event bus after the activity
transaction commits: for each committed event the subscriber maps the verb to
an event type, matches active subscriptions for the project that selected that
type and inserts one pending `webhook_delivery` row per match. The payload is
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

- The dispatcher is an in-process lifespan loop (like the retention sweep)
  that takes a Postgres transaction-scoped advisory lock per tick
  (`pg_try_advisory_xact_lock(0, "WHKS")`), so a second replica skips rather
  than double-sending.
- A 2xx response marks the delivery `succeeded`. 5xx, timeouts and transport
  errors retry with exponential backoff (`webhook_retry_base_seconds`
  doubling, capped at `webhook_retry_max_seconds`). 408/425/429 retry and
  honour an integer `Retry-After`. Other 4xx responses dead-letter
  immediately.
- After `webhook_max_attempts` the row becomes `dead_letter`.
- A 410 response disables the subscription (the receiver says it is gone).
- Delivery is at-least-once: a crash between the HTTP call and the database
  commit replays the row. Receivers should be idempotent on
  `X-Dispatch-Delivery`.
- The delivery log stores the response status, a truncated response body
  (2 KiB), the last error and the attempt count. `replay` queues the stored
  payload as a fresh delivery.

## SSRF policy

Targets are validated when a subscription is written and again immediately
before every send:

- only absolute `http`/`https` URLs without userinfo or fragments;
- every address the host resolves to must be public. Private, loopback,
  link-local, multicast, reserved, unspecified, carrier-grade NAT and
  benchmark ranges are denied;
- redirects are not followed, so a public target cannot bounce the
  dispatcher into a private network;
- operators can explicitly allow private targets with
  `DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS=true` or scope an allowlist of
  hostnames/CIDRs with `DISPATCH_WEBHOOK_ALLOWED_HOSTS` (comma-separated).

There remains a small DNS-rebinding window between validation and connect;
keep the dispatcher on a network where that matters only for explicitly
trusted operators, or allowlist exact hosts.

## Configuration (bootstrap environment)

| Variable | Default | Purpose |
| --- | --- | --- |
| `DISPATCH_WEBHOOKS_ENABLED` | `true` | Start the dispatcher loop. |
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
