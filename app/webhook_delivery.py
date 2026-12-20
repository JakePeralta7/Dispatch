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
import socket
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from sqlalchemy import select, text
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
    "process_due_deliveries",
    "run_dispatch_tick",
    "serialize_payload",
    "sign_body",
    "signature_headers",
    "start_dispatcher",
    "validate_webhook_url",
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
    """A webhook target is malformed or resolves to a denied address."""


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


async def _resolve(host: str, port: int) -> list[tuple[int, str]]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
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
    parts = urlsplit(candidate)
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
        raise WebhookUrlError("host could not be resolved") from exc
    if not resolved:
        raise WebhookUrlError("host could not be resolved")
    for _family, raw_ip in resolved:
        address = _normalize_ip(ipaddress.ip_address(raw_ip))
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


async def _send(
    url: str,
    body: bytes,
    headers: dict[str, str],
    *,
    timeout_seconds: int,
    transport: httpx.AsyncBaseTransport | None,
) -> _SendOutcome:
    try:
        async with httpx.AsyncClient(
            timeout=float(timeout_seconds),
            follow_redirects=False,
            transport=transport,
        ) as client:
            response = await client.post(url, content=body, headers=headers)
    except Exception as exc:  # noqa: BLE001 - a failed attempt is data, not a crash
        return _SendOutcome(
            response_status=None,
            response_body=None,
            error=_truncate(f"{type(exc).__name__}: {exc}", ERROR_LIMIT),
            retry_after_seconds=None,
        )
    retry_after: int | None = None
    raw_retry_after = response.headers.get("Retry-After")
    if raw_retry_after and raw_retry_after.strip().isdigit():
        retry_after = int(raw_retry_after.strip())
    body_text = response.text if response.content else ""
    return _SendOutcome(
        response_status=response.status_code,
        response_body=_truncate(body_text, RESPONSE_BODY_LIMIT) if body_text else None,
        error=None,
        retry_after_seconds=retry_after,
    )


async def _attempt(
    db: AsyncSession,
    delivery: WebhookDelivery,
    subscription: WebhookSubscription,
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None,
    now: datetime,
) -> str:
    """Send one delivery and persist its outcome; returns the new status."""
    delivery.attempt_count += 1
    delivery.last_attempt_at = now
    try:
        secret = decrypt_secret(subscription.secret_ciphertext, settings.settings_key)
    except SettingsCryptoError:
        delivery.status = "dead_letter"
        delivery.error = "subscription secret is unavailable (settings key missing or wrong)"
        return delivery.status
    try:
        url = await validate_webhook_url(
            subscription.url,
            allow_private_targets=settings.webhook_allow_private_targets,
            allowed_hosts=tuple(settings.webhook_allowed_hosts),
        )
    except WebhookUrlError as exc:
        delivery.status = "dead_letter"
        delivery.error = _truncate(f"blocked webhook target: {exc}", ERROR_LIMIT)
        return delivery.status

    body = serialize_payload(dict(delivery.payload))
    timestamp = int(now.timestamp())
    headers = signature_headers(
        secret=secret,
        timestamp=timestamp,
        body=body,
        event_type=delivery.event_type,
        delivery_id=delivery.id,
    )
    outcome = await _send(
        url,
        body,
        headers,
        timeout_seconds=settings.webhook_timeout_seconds,
        transport=transport,
    )
    delivery.response_status = outcome.response_status
    delivery.response_body = outcome.response_body

    if outcome.response_status is not None and 200 <= outcome.response_status < 300:
        delivery.status = "succeeded"
        delivery.delivered_at = now
        delivery.error = None
        return delivery.status
    if outcome.response_status == 410:
        # The receiver says the endpoint is gone: stop queueing for it and
        # close this delivery instead of leaving it pending forever.
        subscription.is_active = False
        delivery.status = "dead_letter"
        delivery.error = "HTTP 410: receiver reports the endpoint is gone"
        return delivery.status
    delivery.error = outcome.error or _truncate(f"HTTP {outcome.response_status}", ERROR_LIMIT)
    exhausted = delivery.attempt_count >= settings.webhook_max_attempts
    non_retryable = (
        outcome.response_status is not None
        and not _retryable_status(outcome.response_status)
        and outcome.response_status != 410
    )
    if exhausted or non_retryable:
        delivery.status = "dead_letter"
        return delivery.status
    delay = (
        min(outcome.retry_after_seconds, settings.webhook_retry_max_seconds)
        if outcome.retry_after_seconds is not None
        else None
    )
    if delay is None:
        delay = backoff_seconds(
            delivery.attempt_count,
            base_seconds=settings.webhook_retry_base_seconds,
            max_seconds=settings.webhook_retry_max_seconds,
        )
    delivery.status = "pending"
    delivery.next_attempt_at = now + timedelta(seconds=delay)
    return delivery.status


async def process_due_deliveries(
    db: AsyncSession,
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    now: datetime | None = None,
    limit: int = 20,
) -> DispatchTickResult:
    """Claim and send due pending deliveries in the caller's transaction."""
    moment = now if now is not None else utcnow()
    rows = (
        await db.execute(
            select(WebhookDelivery, WebhookSubscription)
            .join(WebhookSubscription, WebhookSubscription.id == WebhookDelivery.subscription_id)
            .where(
                WebhookDelivery.status == "pending",
                WebhookDelivery.next_attempt_at <= moment,
                WebhookSubscription.is_active.is_(True),
            )
            .order_by(WebhookDelivery.id)
            .limit(limit)
            .with_for_update(skip_locked=True, of=WebhookDelivery)
        )
    ).all()
    succeeded = retried = dead = 0
    for delivery, subscription in rows:
        outcome = await _attempt(
            db, delivery, subscription, settings, transport=transport, now=moment
        )
        if outcome == "succeeded":
            succeeded += 1
        elif outcome == "dead_letter":
            dead += 1
        else:
            retried += 1
    return DispatchTickResult(
        claimed=len(rows), succeeded=succeeded, retried=retried, dead_lettered=dead
    )


async def run_dispatch_tick(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    now: datetime | None = None,
    limit: int = 20,
) -> DispatchTickResult:
    """One dispatcher tick under the transaction-scoped advisory lock."""
    async with session_factory() as db:
        locked = await db.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key1, :key2)"),
            {"key1": ADVISORY_LOCK_KEY_1, "key2": ADVISORY_LOCK_KEY_2},
        )
        if not locked:
            await db.rollback()
            return DispatchTickResult(skipped_locked=True)
        try:
            result = await process_due_deliveries(
                db, settings, transport=transport, now=now, limit=limit
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise
    if result.claimed:
        logger.info(
            "webhook dispatch claimed=%s succeeded=%s retried=%s dead=%s",
            result.claimed,
            result.succeeded,
            result.retried,
            result.dead_lettered,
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
