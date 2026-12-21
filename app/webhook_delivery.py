"""Outbound webhook delivery mechanics: SSRF guard, signing, retries, loop.

The security-sensitive half of E10 (the subscription CRUD and the outbox
writer live in app.services.webhooks):

* **SSRF guard** -- a webhook URL must be an absolute http(s) URL without
  userinfo, and every address its host resolves to must be public. Private,
  loopback, link-local, multicast, reserved and shared/CGNAT ranges are denied
  by default; an operator can explicitly allow targets with
  `DISPATCH_WEBHOOK_ALLOW_PRIVATE_TARGETS=true` or scope an allowlist of
  hostnames/CIDRs (`DISPATCH_WEBHOOK_ALLOWED_HOSTS`). Validation runs when a
  subscription is written and again immediately before every send (DNS can
  change); redirects are never followed, so a public target cannot redirect
  the dispatcher into a private network. The residual DNS-rebinding window
  between check and connect is documented in docs/webhooks.md.
* **Signing** -- every request carries `X-Dispatch-Timestamp` (unix seconds)
  and `X-Dispatch-Signature: v1=<hex>` where the HMAC-SHA256 is computed over
  `f"{timestamp}.".encode() + body` with the subscription secret. Receivers
  reject stale timestamps and dedupe on `X-Dispatch-Delivery`.
* **Retries** -- exponential backoff (base doubling, capped), dead-letter
  after `webhook_max_attempts`, immediate dead-letter for non-retryable 4xx
  (except 408/425/429), and a 410 disables the subscription.
* **Dispatcher loop** -- an in-process lifespan task (like retention) that
  takes a Postgres transaction-scoped advisory lock per tick, so a second
  replica skips instead of double-sending. At-least-once delivery: a crash
  between send and commit replays the row.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import socket
import ssl
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import WebhookDelivery, WebhookSubscription, utcnow
from app.services.settings_crypto import SettingsCryptoError, decrypt_secret

logger = logging.getLogger("dispatch.webhooks")

__all__ = [
    "ADVISORY_LOCK_KEY_1",
    "ADVISORY_LOCK_KEY_2",
    "DELIVERY_HEADER",
    "EVENT_HEADER",
    "SIGNATURE_HEADER",
    "TIMESTAMP_HEADER",
    "DispatchTickResult",
    "WebhookUrlError",
    "backoff_seconds",
    "dispatch_loop",
    "run_dispatch_tick",
    "serialize_payload",
    "sign_body",
    "signature_headers",
    "start_dispatcher",
    "validate_webhook_url",
    "webhook_ssl_verify",
]

#: Two-int advisory-lock namespace. (0, *) is the non-row namespace; "MIGR" is
#: the migration lock and "WHKS" this dispatcher lock, so they never collide
#: with setup (0, 0) or the per-column (project_id, status_id) task locks.
ADVISORY_LOCK_KEY_1 = 0
ADVISORY_LOCK_KEY_2 = 0x57484B53  # "WHKS"

SIGNATURE_HEADER = "X-Dispatch-Signature"
TIMESTAMP_HEADER = "X-Dispatch-Timestamp"
EVENT_HEADER = "X-Dispatch-Event"
DELIVERY_HEADER = "X-Dispatch-Delivery"
SIGNATURE_VERSION = "v1"
USER_AGENT = "Dispatch-Webhook/0.1"

#: Response bodies kept for the delivery log are truncated to this many chars.
RESPONSE_BODY_LIMIT = 2048
ERROR_LIMIT = 1000

#: Statuses worth retrying beyond the 5xx class.
_RETRYABLE_STATUSES = frozenset({408, 425, 429})

#: Ranges ipaddress does not classify as private but must never be targets.
_EXTRA_DENIED = tuple(
    ipaddress.ip_network(network)
    for network in (
        "100.64.0.0/10",  # carrier-grade NAT
        "192.0.0.0/24",  # IETF protocol assignments
        "198.18.0.0/15",  # benchmarking
        "2001:db8::/32",  # documentation
    )
)


class WebhookUrlError(ValueError):
    """A webhook target is malformed or resolves to a denied address.

    ``transient`` marks resolution failures (DNS hiccup, resolver timeout,
    temporary network error) that deserve a retry with backoff; malformed
    URLs and policy denials are permanent and dead-letter immediately.
    """

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True, slots=True)
class DispatchTickResult:
    """Counts from one dispatcher tick."""

    claimed: int = 0
    succeeded: int = 0
    retried: int = 0
    dead_lettered: int = 0
    skipped_locked: bool = False


IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


def _normalize_ip(ip: IPAddress) -> IPAddress:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_public_address(ip: str | IPAddress) -> bool:
    """Whether *ip* is a globally routable address (SSRF allow rule)."""
    address = _normalize_ip(ip if not isinstance(ip, str) else ipaddress.ip_address(ip))
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        return False
    return not any(address in network for network in _EXTRA_DENIED)


Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def _allowed_networks(allowed_hosts: tuple[str, ...]) -> tuple[Network, ...]:
    networks: list[Network] = []
    for entry in allowed_hosts:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _host_allowlisted(host: str, allowed_hosts: tuple[str, ...]) -> bool:
    lowered = host.lower()
    return any(entry.lower() == lowered for entry in allowed_hosts if _not_a_network(entry))


def _not_a_network(entry: str) -> bool:
    try:
        ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return True
    return False


#: Bound on DNS resolution so a hanging resolver cannot stall a tick.
RESOLVE_TIMEOUT_SECONDS = 5.0


async def _resolve(host: str, port: int) -> list[tuple[int, str]]:
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(
        loop.getaddrinfo(host, port, type=socket.SOCK_STREAM),
        timeout=RESOLVE_TIMEOUT_SECONDS,
    )
    return [(int(family), str(sockaddr[0])) for family, _type, _proto, _canon, sockaddr in infos]


async def validate_webhook_url(
    url: str,
    *,
    allow_private_targets: bool = False,
    allowed_hosts: tuple[str, ...] = (),
) -> str:
    """Validate *url* against the SSRF policy and return it unchanged.

    Raises :class:`WebhookUrlError` with a safe, target-free-ish message on
    any violation (the message may echo the scheme/host the caller supplied;
    it never contains credentials -- userinfo is rejected before use).
    """
    from urllib.parse import urlsplit

    candidate = url.strip()
    if any(char.isspace() or ord(char) < 0x20 for char in candidate):
        raise WebhookUrlError("must not contain whitespace or control characters")
    try:
        parts = urlsplit(candidate)
    except ValueError as exc:
        raise WebhookUrlError("is not a valid URL") from exc
    if parts.scheme.lower() not in {"http", "https"}:
        raise WebhookUrlError("must be an absolute http(s) URL")
    if parts.username is not None or parts.password is not None:
        raise WebhookUrlError("must not contain userinfo")
    if not parts.hostname:
        raise WebhookUrlError("must include a host")
    if parts.fragment:
        raise WebhookUrlError("must not include a fragment")
    try:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise WebhookUrlError("has an invalid port") from exc
    host = parts.hostname.strip().lower()
    host_allowed = _host_allowlisted(host, allowed_hosts)
    networks = _allowed_networks(allowed_hosts)
    try:
        resolved = await _resolve(host, port)
    except OSError as exc:
        # gaierror, a resolver timeout (TimeoutError is an OSError) and
        # temporary network errors are all retryable, not policy denials.
        raise WebhookUrlError("host could not be resolved", transient=True) from exc
    except (UnicodeError, ValueError) as exc:
        raise WebhookUrlError("host is not valid") from exc
    if not resolved:
        raise WebhookUrlError("host could not be resolved", transient=True)
    for _family, raw_ip in resolved:
        try:
            address = _normalize_ip(ipaddress.ip_address(raw_ip))
        except ValueError as exc:
            raise WebhookUrlError("host resolved to an invalid address") from exc
        if allow_private_targets or host_allowed:
            continue
        if is_public_address(address):
            continue
        if any(address in network for network in networks):
            continue
        raise WebhookUrlError(
            "resolves to a private or reserved address; "
            "ask the operator to allowlist the target explicitly"
        )
    return candidate


def serialize_payload(payload: dict[str, object]) -> bytes:
    """Deterministic JSON body: the exact bytes that are signed and sent."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def sign_body(secret: str, timestamp: int, body: bytes) -> str:
    """Return the `v1=<hex>` HMAC-SHA256 signature for *body*."""
    message = f"{timestamp}.".encode("ascii") + body
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"{SIGNATURE_VERSION}={digest}"


def signature_headers(
    *,
    secret: str,
    timestamp: int,
    body: bytes,
    event_type: str,
    delivery_id: int,
) -> dict[str, str]:
    """Headers sent with one delivery attempt."""
    return {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        EVENT_HEADER: event_type,
        DELIVERY_HEADER: str(delivery_id),
        TIMESTAMP_HEADER: str(timestamp),
        SIGNATURE_HEADER: sign_body(secret, timestamp, body),
    }


def backoff_seconds(attempt_count: int, *, base_seconds: int, max_seconds: int) -> int:
    """Exponential backoff after *attempt_count* failed attempts."""
    exponent = max(0, attempt_count - 1)
    return min(base_seconds * (2**exponent), max_seconds)


def _retryable_status(status: int) -> bool:
    return status >= 500 or status in _RETRYABLE_STATUSES


def _truncate(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[:limit] + "...[truncated]"


@dataclass(frozen=True, slots=True)
class _SendOutcome:
    response_status: int | None
    response_body: str | None
    error: str | None
    retry_after_seconds: int | None


def webhook_ssl_verify() -> ssl.SSLContext | bool:
    """TLS verification for deliveries.

    `trust_env=False` keeps proxy/netrc environment variables from
    bypassing the SSRF guard, but it also disables httpx's own CA env
    handling. Custom-CA deployments still expect `SSL_CERT_FILE` /
    `SSL_CERT_DIR` to work, so build the context explicitly when either is
    set; otherwise keep httpx's default verification.
    """
    cafile = os.environ.get("SSL_CERT_FILE") or None
    capath = os.environ.get("SSL_CERT_DIR") or None
    if cafile or capath:
        return ssl.create_default_context(cafile=cafile, capath=capath)
    return True


async def _send(
    url: str,
    body: bytes,
    headers: dict[str, str],
    *,
    timeout_seconds: int,
    transport: httpx.AsyncBaseTransport | None,
) -> _SendOutcome:
    """POST one signed delivery, reading at most RESPONSE_BODY_LIMIT bytes.

    The response is streamed: a hostile or broken receiver returning a
    multi-gigabyte body cannot exhaust dispatcher memory just to fill a
    2 KiB delivery-log field.
    """
    try:
        async with httpx.AsyncClient(
            timeout=float(timeout_seconds),
            follow_redirects=False,
            # Ignore HTTP(S)_PROXY/netrc: the SSRF guard validates the target,
            # and a proxy would resolve/connect on our behalf behind its back.
            # CA env vars are honoured explicitly by webhook_ssl_verify().
            trust_env=False,
            verify=webhook_ssl_verify(),
            transport=transport,
        ) as client:
            async with client.stream("POST", url, content=body, headers=headers) as response:
                status = response.status_code
                raw_retry_after = response.headers.get("Retry-After")
                chunks: list[bytes] = []
                captured = 0
                truncated = False
                async for chunk in response.aiter_bytes():
                    if captured >= RESPONSE_BODY_LIMIT:
                        truncated = True
                        break
                    remaining = RESPONSE_BODY_LIMIT - captured
                    if len(chunk) > remaining:
                        chunks.append(chunk[:remaining])
                        captured += remaining
                        truncated = True
                        break
                    chunks.append(chunk)
                    captured += len(chunk)
    except Exception as exc:  # noqa: BLE001 - a failed attempt is data, not a crash
        return _SendOutcome(
            response_status=None,
            response_body=None,
            error=_truncate(f"{type(exc).__name__}: {exc}", ERROR_LIMIT),
            retry_after_seconds=None,
        )
    retry_after: int | None = None
    if raw_retry_after and raw_retry_after.strip().isdigit():
        retry_after = int(raw_retry_after.strip())
    body_text = b"".join(chunks).decode("utf-8", errors="replace")
    if truncated:
        body_text += "...[truncated]"
    return _SendOutcome(
        response_status=status,
        response_body=body_text or None,
        error=None,
        retry_after_seconds=retry_after,
    )


@dataclass(frozen=True, slots=True)
class _ClaimedDelivery:
    """A delivery leased for one send attempt (detached from the session)."""

    delivery_id: int
    subscription_id: int
    attempt_count: int
    event_type: str
    payload: dict[str, object]
    url: str
    secret_ciphertext: str


@dataclass(frozen=True, slots=True)
class _DeliveryOutcome:
    status: str
    response_status: int | None = None
    response_body: str | None = None
    error: str | None = None
    next_attempt_at: datetime | None = None
    disable_subscription: bool = False


def _lease_seconds(settings: Settings) -> int:
    """How long a claimed row stays invisible if the process dies mid-send."""
    return max(settings.webhook_timeout_seconds * 2, 30)


def _retry_outcome(
    attempt_count: int,
    settings: Settings,
    now: datetime,
    *,
    error: str,
    retry_after_seconds: int | None = None,
) -> _DeliveryOutcome:
    """Back off for another attempt, or dead-letter when attempts are spent."""
    if attempt_count >= settings.webhook_max_attempts:
        return _DeliveryOutcome(status="dead_letter", error=error)
    delay = (
        min(retry_after_seconds, settings.webhook_retry_max_seconds)
        if retry_after_seconds is not None
        else backoff_seconds(
            attempt_count,
            base_seconds=settings.webhook_retry_base_seconds,
            max_seconds=settings.webhook_retry_max_seconds,
        )
    )
    return _DeliveryOutcome(
        status="pending",
        error=error,
        next_attempt_at=now + timedelta(seconds=delay),
    )


async def _claim_one(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime,
    lease_seconds: int,
) -> _ClaimedDelivery | None:
    """Lease the oldest due delivery in a short transaction.

    The row lock and the lease write commit before any HTTP happens, so a
    slow receiver never holds a database transaction or row lock open.
    A crashed dispatcher leaves the row due again when the lease expires.
    """
    async with session_factory() as db:
        row = (
            await db.execute(
                select(WebhookDelivery, WebhookSubscription)
                .join(
                    WebhookSubscription,
                    WebhookSubscription.id == WebhookDelivery.subscription_id,
                )
                .where(
                    WebhookDelivery.status == "pending",
                    WebhookDelivery.next_attempt_at <= now,
                    WebhookSubscription.is_active.is_(True),
                )
                .order_by(WebhookDelivery.id)
                .limit(1)
                .with_for_update(skip_locked=True, of=WebhookDelivery)
            )
        ).first()
        if row is None:
            await db.rollback()
            return None
        delivery, subscription = row
        delivery.attempt_count += 1
        delivery.last_attempt_at = now
        delivery.next_attempt_at = now + timedelta(seconds=lease_seconds)
        claimed = _ClaimedDelivery(
            delivery_id=delivery.id,
            subscription_id=subscription.id,
            attempt_count=delivery.attempt_count,
            event_type=delivery.event_type,
            payload=dict(delivery.payload),
            url=subscription.url,
            secret_ciphertext=subscription.secret_ciphertext,
        )
        await db.commit()
        return claimed


async def _deliver(
    claimed: _ClaimedDelivery,
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None,
    now: datetime,
) -> _DeliveryOutcome:
    """Perform one send attempt and classify the outcome (no DB writes)."""
    try:
        secret = decrypt_secret(claimed.secret_ciphertext, settings.settings_key)
    except SettingsCryptoError:
        return _DeliveryOutcome(
            status="dead_letter",
            error="subscription secret is unavailable (settings key missing or wrong)",
        )
    try:
        url = await validate_webhook_url(
            claimed.url,
            allow_private_targets=settings.webhook_allow_private_targets,
            allowed_hosts=tuple(settings.webhook_allowed_hosts),
        )
    except WebhookUrlError as exc:
        if exc.transient:
            return _retry_outcome(
                claimed.attempt_count,
                settings,
                now,
                error=_truncate(f"target resolution failed: {exc}", ERROR_LIMIT),
            )
        return _DeliveryOutcome(
            status="dead_letter",
            error=_truncate(f"blocked webhook target: {exc}", ERROR_LIMIT),
        )

    body = serialize_payload(claimed.payload)
    headers = signature_headers(
        secret=secret,
        timestamp=int(now.timestamp()),
        body=body,
        event_type=claimed.event_type,
        delivery_id=claimed.delivery_id,
    )
    outcome = await _send(
        url,
        body,
        headers,
        timeout_seconds=settings.webhook_timeout_seconds,
        transport=transport,
    )
    if outcome.response_status is not None and 200 <= outcome.response_status < 300:
        return _DeliveryOutcome(
            status="succeeded",
            response_status=outcome.response_status,
            response_body=outcome.response_body,
        )
    if outcome.response_status == 410:
        return _DeliveryOutcome(
            status="dead_letter",
            response_status=410,
            response_body=outcome.response_body,
            error="HTTP 410: receiver reports the endpoint is gone",
            disable_subscription=True,
        )
    error = outcome.error or _truncate(f"HTTP {outcome.response_status}", ERROR_LIMIT)
    if outcome.response_status is not None and not _retryable_status(outcome.response_status):
        return _DeliveryOutcome(
            status="dead_letter",
            response_status=outcome.response_status,
            response_body=outcome.response_body,
            error=error,
        )
    retry = _retry_outcome(
        claimed.attempt_count,
        settings,
        now,
        error=error,
        retry_after_seconds=outcome.retry_after_seconds,
    )
    return _DeliveryOutcome(
        status=retry.status,
        response_status=outcome.response_status,
        response_body=outcome.response_body,
        error=retry.error,
        next_attempt_at=retry.next_attempt_at,
    )


async def _record_outcome(
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedDelivery,
    outcome: _DeliveryOutcome,
    *,
    now: datetime,
) -> None:
    """Persist one attempt's outcome in its own short transaction."""
    async with session_factory() as db:
        delivery = await db.get(WebhookDelivery, claimed.delivery_id, with_for_update=True)
        if delivery is None:
            # The subscription (and by cascade this row) was deleted while
            # the request was in flight: nothing left to record.
            await db.rollback()
            return
        delivery.status = outcome.status
        delivery.response_status = outcome.response_status
        delivery.response_body = outcome.response_body
        delivery.error = outcome.error
        if outcome.status == "succeeded":
            delivery.delivered_at = now
        if outcome.status == "pending":
            delivery.next_attempt_at = outcome.next_attempt_at or now
        if outcome.disable_subscription:
            subscription = await db.get(WebhookSubscription, claimed.subscription_id)
            if subscription is not None:
                subscription.is_active = False
            # A 410 disables the endpoint: every other queued row for it is
            # a dead letter too, not an indefinitely stuck pending row.
            await db.execute(
                update(WebhookDelivery)
                .where(
                    WebhookDelivery.subscription_id == claimed.subscription_id,
                    WebhookDelivery.status == "pending",
                    WebhookDelivery.id != claimed.delivery_id,
                )
                .values(
                    status="dead_letter",
                    error="subscription disabled after HTTP 410",
                )
            )
        await db.commit()


async def run_dispatch_tick(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    now: datetime | None = None,
    limit: int = 20,
) -> DispatchTickResult:
    """One dispatcher tick: advisory-locked housekeeping, then leased sends."""
    moment = now if now is not None else utcnow()
    async with session_factory() as db:
        locked = await db.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key1, :key2)"),
            {"key1": ADVISORY_LOCK_KEY_1, "key2": ADVISORY_LOCK_KEY_2},
        )
        if not locked:
            await db.rollback()
            return DispatchTickResult(skipped_locked=True)
        # Race guard: an outbox insert that read is_active=true may commit
        # after a deactivation's bulk update. Any pending row whose
        # subscription is inactive is a dead letter, never a silent no-op.
        await db.execute(
            update(WebhookDelivery)
            .where(
                WebhookDelivery.status == "pending",
                WebhookDelivery.subscription_id.in_(
                    select(WebhookSubscription.id).where(WebhookSubscription.is_active.is_(False))
                ),
            )
            .values(status="dead_letter", error="subscription inactive")
        )
        await db.commit()

    claimed = succeeded = retried = dead = 0
    lease = _lease_seconds(settings)
    for _ in range(limit):
        attempt = await _claim_one(session_factory, now=moment, lease_seconds=lease)
        if attempt is None:
            break
        claimed += 1
        outcome = await _deliver(attempt, settings, transport=transport, now=moment)
        await _record_outcome(session_factory, attempt, outcome, now=moment)
        if outcome.status == "succeeded":
            succeeded += 1
        elif outcome.status == "dead_letter":
            dead += 1
        else:
            retried += 1
    result = DispatchTickResult(
        claimed=claimed, succeeded=succeeded, retried=retried, dead_lettered=dead
    )
    if claimed:
        logger.info(
            "webhook dispatch claimed=%s succeeded=%s retried=%s dead=%s",
            claimed,
            succeeded,
            retried,
            dead,
        )
    return result


async def dispatch_loop(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    """Dispatch due webhooks every interval until cancelled."""
    while True:
        try:
            await run_dispatch_tick(session_factory, settings)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a tick failure must not kill the host
            logger.exception("webhook dispatcher tick failed; retrying next interval")
        await asyncio.sleep(settings.webhook_dispatch_interval_seconds)


def start_dispatcher(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> asyncio.Task[None] | None:
    """Start the dispatcher loop unless outbound webhooks are disabled."""
    if not settings.webhooks_enabled:
        logger.info("outbound webhooks disabled by settings; dispatcher not started")
        return None
    return asyncio.create_task(dispatch_loop(session_factory, settings), name="webhook-dispatcher")
