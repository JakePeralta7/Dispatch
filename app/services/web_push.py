"""Web Push (VAPID) delivery for the installable PWA.

The browser half is a service worker subscription (``endpoint`` + ``p256dh``
+ ``auth``); this module owns the server half:

* **Key handling** -- a base64url uncompressed P-256 public key is served to
  the browser, the matching 32-byte private key only ever signs a short-lived
  VAPID JWT (RFC 8292) and is never returned or logged. Both live in the
  UI-owned settings store (the private one as an encrypted secret).
* **Payload privacy** -- every message is encrypted for the subscription
  (RFC 8291, ``aes128gcm``) and carries only opaque ids plus a generic,
  type-based sentence and the in-app deep link. Task titles, actor names and
  comment excerpts never leave the server for a third-party push service.
* **Delivery** -- the scheduler scans fresh ``notification`` rows into
  idempotent ``push.send`` jobs; the handler re-checks preferences, project
  visibility and mutes at delivery time, isolates failures per subscription,
  and deletes a subscription when the push service answers 404/410. Push is
  best effort: one attempt per job, retried by the scheduler only when no
  subscription succeeded and at least one failure was retryable.
* **Subscriptions** -- one endpoint per browser profile, owned by a user
  (a later login on the same profile takes it over), capped per user and
  never returned in full by the API (only the origin is shown).

Push endpoints are attacker-controlled URLs, so they pass the same SSRF
policy as outbound webhooks (https only outside loopback, public addresses
unless the operator allows private targets).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import unquote, urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import exists, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import AppError, conflict
from app.models import (
    Notification,
    NotificationPreference,
    PushSubscription,
    SchedulerJob,
    User,
    utcnow,
)
from app.services.notifications import (
    muted_targets,
    preference_values,
    user_can_access_project,
)
from app.webhook_delivery import WebhookUrlError, validate_webhook_url, webhook_ssl_verify

logger = logging.getLogger("dispatch.web_push")

#: ``aes128gcm`` record size advertised in every message (RFC 8188).
PUSH_RECORD_SIZE = 4096
#: Length of an uncompressed P-256 point and of the client auth secret.
P256DH_KEY_BYTES = 65
AUTH_SECRET_BYTES = 16
VAPID_PRIVATE_KEY_BYTES = 32
#: A VAPID JWT must not outlive 24 hours; 12 keeps clock skew comfortable.
VAPID_TOKEN_TTL = timedelta(hours=12)
#: One user's device list is small; this bounds a hostile subscribe loop.
MAX_SUBSCRIPTIONS_PER_USER = 20
#: Subscriptions tried per notification delivery (the whole per-user cap).
MAX_SUBSCRIPTIONS_PER_DELIVERY = MAX_SUBSCRIPTIONS_PER_USER
#: One push scan may enqueue this many jobs.
PUSH_SCAN_LIMIT = 100
#: Notifications older than this are never pushed (no backlog on first enable).
PUSH_FRESHNESS = timedelta(days=7)
#: Quiet period so an event's own transaction commits before a scan reads it.
SETTLE_DELAY = timedelta(minutes=1)
#: Endpoint URL bounds shared with the API schema: the column is text, but the
#: unique btree index has a ~2704-byte entry limit, so the byte bound is what
#: actually protects the insert (2000 chars of multi-byte text can exceed it).
PUSH_ENDPOINT_MAX_LENGTH = 2000
PUSH_ENDPOINT_MAX_BYTES = 2000
#: Column bounds for the optional labels (a header-supplied UA is untrusted).
PUSH_USER_AGENT_MAX_LENGTH = 500
PUSH_DEVICE_LABEL_MAX_LENGTH = 100
#: A push service's response is tiny; read at most this much and drop the rest.
PUSH_RESPONSE_BODY_LIMIT = 4096
#: After this many failed attempts a subscription stops being retried.
MAX_SUBSCRIPTION_FAILURES = 5

PUSH_USER_AGENT = "Dispatch-WebPush/0.1"

#: Generic, non-sensitive bodies per notification type. The push service and
#: the lock screen see only this; the deep link opens the real task.
GENERIC_BODIES: dict[str, str] = {
    "assignment": "You have a new task assignment.",
    "mention": "You were mentioned in Dispatch.",
    "comment": "There is a new comment for you.",
    "due_soon": "A task is due soon.",
    "overdue": "A task is overdue.",
    "approval_requested": "An approval is waiting for review.",
    "approval_decided": "An approval was decided.",
    "project_update": "A project update is available.",
    "task_update": "A task changed.",
}
DEFAULT_BODY = "You have new activity in Dispatch."
DEFAULT_TITLE = "Dispatch"
DEFAULT_URL = "/inbox"


class PushDeliveryError(Exception):
    """A push job failed in a way the scheduler should retry."""


def b64url_encode(data: bytes) -> str:
    """Unpadded base64url (the Web Push wire format)."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    """Decode unpadded base64url, tolerating padding and rejecting junk."""
    candidate = value.strip()
    if not candidate:
        raise ValueError("empty base64url value")
    padded = candidate + "=" * (-len(candidate) % 4)
    try:
        # validate=True rejects stray characters instead of silently skipping
        # them, so a malformed subscription key can never decode to a
        # shorter-but-valid-looking value.
        return base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise ValueError("invalid base64url value") from exc


def generate_vapid_keys() -> tuple[str, str]:
    """Return ``(public_key, private_key)`` as base64url strings.

    The public key is the 65-byte uncompressed point the browser pins as
    ``applicationServerKey``; the private key is the 32-byte scalar.
    """
    key = ec.generate_private_key(ec.SECP256R1())
    private_value = key.private_numbers().private_value
    public_bytes = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return b64url_encode(public_bytes), b64url_encode(private_value.to_bytes(32, "big"))


def _private_key(value: str) -> ec.EllipticCurvePrivateKey:
    raw = b64url_decode(value)
    if len(raw) != VAPID_PRIVATE_KEY_BYTES:
        raise ValueError("VAPID private key must be 32 bytes")
    number = int.from_bytes(raw, "big")
    if number <= 0:
        raise ValueError("VAPID private key is invalid")
    return ec.derive_private_key(number, ec.SECP256R1())


def _public_key_bytes(value: str) -> bytes:
    raw = b64url_decode(value)
    if len(raw) != P256DH_KEY_BYTES or raw[0] != 4:
        raise ValueError("VAPID public key must be a 65-byte uncompressed P-256 point")
    return raw


def validate_vapid_keys(public_key: str, private_key: str) -> None:
    """Raise ``ValueError`` unless the pair is well-formed and matching."""
    declared = _public_key_bytes(public_key)
    derived = (
        _private_key(private_key)
        .public_key()
        .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    )
    if declared != derived:
        raise ValueError("VAPID public and private keys do not match")


def web_push_ready(settings: Settings) -> bool:
    """Whether push can actually be delivered with this settings snapshot."""
    if not settings.web_push_enabled:
        return False
    try:
        validate_vapid_keys(
            settings.web_push_vapid_public_key,
            settings.web_push_vapid_private_key.get_secret_value(),
        )
    except ValueError:
        return False
    return True


def _jwt_segment(data: dict[str, object]) -> str:
    return b64url_encode(json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8"))


def vapid_headers(
    *,
    endpoint: str,
    public_key: str,
    private_key: str,
    subject: str,
    ttl_seconds: int,
    now: datetime | None = None,
) -> dict[str, str]:
    """Build the VAPID ``Authorization`` plus cache/TTL headers for one send."""
    parts = urlsplit(endpoint)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError("invalid push endpoint")
    moment = now if now is not None else utcnow()
    audience = f"{parts.scheme}://{parts.netloc}"
    header = _jwt_segment({"typ": "JWT", "alg": "ES256"})
    claims = _jwt_segment(
        {
            "aud": audience,
            "exp": int(moment.timestamp()) + int(VAPID_TOKEN_TTL.total_seconds()),
            "sub": subject,
        }
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    der_signature = _private_key(private_key).sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_signature)
    token = f"{header}.{claims}.{b64url_encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    return {
        "Authorization": f"vapid t={token}, k={public_key}",
        "TTL": str(max(0, int(ttl_seconds))),
        "Urgency": "normal",
        "Content-Encoding": "aes128gcm",
        "User-Agent": PUSH_USER_AGENT,
    }


def encrypt_web_push_payload(payload: bytes, *, p256dh: str, auth: str) -> bytes:
    """Encrypt one payload for a subscription (RFC 8291, single aes128gcm record)."""
    ua_public = b64url_decode(p256dh)
    auth_secret = b64url_decode(auth)
    if len(ua_public) != P256DH_KEY_BYTES or ua_public[0] != 4:
        raise ValueError("invalid p256dh subscription key")
    if len(auth_secret) != AUTH_SECRET_BYTES:
        raise ValueError("invalid auth subscription secret")
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    as_key = ec.generate_private_key(ec.SECP256R1())
    as_public = as_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    shared = as_key.exchange(ec.ECDH(), ua_key)
    prk = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=auth_secret,
        info=b"WebPush: info\x00" + ua_public + as_public,
    ).derive(shared)
    salt = os.urandom(16)
    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(prk)
    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(prk)
    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return (
        salt
        + PUSH_RECORD_SIZE.to_bytes(4, "big")
        + bytes([len(as_public)])
        + as_public
        + ciphertext
    )


def safe_url_path(path: str | None) -> str:
    """Only a same-origin absolute path may be opened from a notification."""
    if not path:
        return DEFAULT_URL
    candidate = path.strip()
    if not candidate.startswith("/") or candidate.startswith("//"):
        return DEFAULT_URL
    if "\\" in candidate or any(ord(char) < 0x20 for char in candidate):
        return DEFAULT_URL
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc:
        return DEFAULT_URL
    # Dot segments would normalize to a protocol-relative path in the browser
    # (`/..//evil.example` -> `//evil.example`), so reject them here too.
    decoded = unquote(parts.path)
    if decoded.startswith("//") or any(segment in {".", ".."} for segment in decoded.split("/")):
        return DEFAULT_URL
    return candidate[:500]


def push_payload(notification: Notification) -> dict[str, object]:
    """Opaque, generic payload: ids + deep link, never titles or excerpts."""
    return {
        "title": DEFAULT_TITLE,
        "body": GENERIC_BODIES.get(notification.type, DEFAULT_BODY),
        "tag": f"dispatch-notification-{notification.id}",
        "url": safe_url_path(notification.url_path),
        "data": {
            "notification_id": notification.id,
            "type": notification.type,
            "project_id": notification.project_id,
            "task_id": notification.task_id,
        },
    }


def endpoint_origin(endpoint: str) -> str:
    """Scheme and host of a push endpoint (the only part the API returns)."""
    parts = urlsplit(endpoint)
    return f"{parts.scheme}://{parts.netloc}"


def _is_loopback(host: str | None) -> bool:
    return host in {"localhost", "127.0.0.1", "::1"}


def validate_push_endpoint(endpoint: str) -> str:
    """Syntactic endpoint check: https, or http only for loopback development."""
    candidate = endpoint.strip()
    if not candidate or len(candidate) > PUSH_ENDPOINT_MAX_LENGTH:
        raise ValueError("endpoint length is out of range")
    if len(candidate.encode("utf-8")) > PUSH_ENDPOINT_MAX_BYTES:
        raise ValueError("endpoint is too long when encoded")
    if any(char.isspace() or ord(char) < 0x20 for char in candidate):
        raise ValueError("endpoint must not contain whitespace or control characters")
    parts = urlsplit(candidate)
    if parts.username is not None or parts.password is not None:
        raise ValueError("endpoint must not contain userinfo")
    if parts.fragment:
        raise ValueError("endpoint must not include a fragment")
    if not parts.hostname:
        raise ValueError("endpoint must include a host")
    scheme = parts.scheme.lower()
    if scheme == "https":
        return candidate
    if scheme == "http" and _is_loopback(parts.hostname):
        return candidate
    raise ValueError("endpoint must be an https URL (http is allowed only for loopback)")


def validate_subscription_keys(p256dh: str, auth: str) -> None:
    """Raise ``ValueError`` unless the client keys are a usable P-256 pair.

    The point is parsed here, not only at send time: a 65-byte blob that is
    not a valid curve point would otherwise be stored and fail every delivery
    for that device forever.
    """
    raw = b64url_decode(p256dh)
    if len(raw) != P256DH_KEY_BYTES or raw[0] != 4:
        raise ValueError("p256dh must be a 65-byte uncompressed P-256 point")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except ValueError as exc:
        raise ValueError("p256dh is not a valid P-256 public key") from exc
    if len(b64url_decode(auth)) != AUTH_SECRET_BYTES:
        raise ValueError("auth must be 16 bytes")


@dataclass(frozen=True, slots=True)
class PushDeliveryResult:
    """Per-notification outcome counts (no target or content data)."""

    sent: int = 0
    gone: int = 0
    failed: int = 0
    retryable: int = 0
    skipped: bool = False


PushSender = Callable[[str, dict[str, str], bytes], Awaitable[int]]


class _PushUrlRedaction(logging.Filter):
    """Redact a push capability URL from httpx's INFO request line.

    httpx logs ``HTTP Request: POST <full url> "HTTP/1.1 201"`` at INFO for
    every request, and the endpoint path is the device capability. Only the
    origin is kept; the path/query become ``[redacted]``. Matching is scoped
    to the origin being sent to, so unrelated httpx logs are untouched.
    """

    def __init__(self, origin: str) -> None:
        super().__init__()
        self.origin = origin

    def filter(self, record: logging.LogRecord) -> bool:
        raw_args = record.args if isinstance(record.args, tuple) else (record.args,)
        redacted: list[object] = []
        changed = False
        for arg in raw_args:
            text = str(arg)
            if text.startswith(self.origin + "/"):
                redacted.append(f"{self.origin}/[redacted]")
                changed = True
            else:
                redacted.append(arg)
        if changed:
            record.args = tuple(redacted)
        return True


async def drain_bounded(response: httpx.Response, limit: int = PUSH_RESPONSE_BODY_LIMIT) -> None:
    """Read at most *limit* response bytes, then stop (the connection closes)."""
    seen = 0
    async for chunk in response.aiter_bytes():
        seen += len(chunk)
        if seen >= limit:
            break


def http_push_sender(timeout_seconds: int) -> PushSender:
    """Default sender: one POST to the push service, no redirects or proxies.

    Hardening mirrors the webhook sender where it matters: the response is
    streamed and bounded (a hostile endpoint cannot buffer gigabytes), the
    whole request runs under one ``asyncio.timeout`` total deadline (a
    slow-drip server cannot pin the scheduler tick), redirects are not
    followed and proxy/netrc environment settings are ignored. The httpx
    INFO request line is redacted for the duration of the send so the
    capability URL never reaches the logs.
    """

    async def send(endpoint: str, headers: dict[str, str], body: bytes) -> int:
        parts = urlsplit(endpoint)
        origin = f"{parts.scheme}://{parts.netloc}"
        httpx_logger = logging.getLogger("httpx")
        redaction = _PushUrlRedaction(origin)
        httpx_logger.addFilter(redaction)
        try:
            timeout = float(timeout_seconds)
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(timeout),
                    follow_redirects=False,
                    trust_env=False,
                    verify=webhook_ssl_verify(),
                ) as client:
                    async with client.stream(
                        "POST", endpoint, content=body, headers=headers
                    ) as response:
                        await drain_bounded(response)
                        return response.status_code
        finally:
            httpx_logger.removeFilter(redaction)

    return send


async def register_subscription(
    db: AsyncSession,
    user: User,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    device_label: str | None,
    user_agent: str | None,
    settings: Settings,
) -> PushSubscription:
    """Create or refresh one browser subscription for *user*.

    The endpoint is unique per browser profile. A second login on the same
    profile may move the row to the new user, but only when it presents the
    same ``p256dh``/``auth`` the browser stored for that endpoint: knowing the
    URL alone must not let anyone steal a device's pushes. The per-user cap is
    enforced for new endpoints and for takeovers alike, and a takeover resets
    ``created_at`` so the new owner never receives the previous owner's
    queued notifications.
    """
    try:
        candidate = validate_push_endpoint(endpoint)
        validate_subscription_keys(p256dh, auth)
    except ValueError as exc:
        raise AppError("push_subscription_invalid", str(exc), 422) from exc
    # The UA header is attacker-controlled and the column is bounded.
    user_agent = user_agent[:PUSH_USER_AGENT_MAX_LENGTH] if user_agent else None
    device_label = device_label[:PUSH_DEVICE_LABEL_MAX_LENGTH] if device_label else None
    try:
        await validate_webhook_url(
            candidate,
            allow_private_targets=settings.webhook_allow_private_targets,
            allowed_hosts=tuple(settings.webhook_allowed_hosts),
        )
    except WebhookUrlError as exc:
        raise AppError(
            "push_endpoint_invalid",
            "This push endpoint is not allowed.",
            422,
        ) from exc

    existing = await db.scalar(
        select(PushSubscription)
        .where(PushSubscription.endpoint == candidate)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    takeover = existing is not None and existing.user_id != user.id
    if takeover:
        assert existing is not None
        if existing.p256dh != p256dh or existing.auth != auth:
            raise conflict(
                "push_subscription_conflict",
                "This browser endpoint is already registered to another account.",
            )
    count_where = [PushSubscription.user_id == user.id]
    if existing is not None:
        count_where.append(PushSubscription.id != existing.id)
    count = int(
        await db.scalar(select(func.count()).select_from(PushSubscription).where(*count_where)) or 0
    )
    if count >= MAX_SUBSCRIPTIONS_PER_USER:
        raise conflict(
            "push_subscription_limit",
            "Too many push devices are registered for this account. Remove one first.",
        )
    if existing is not None:
        existing.user_id = user.id
        existing.p256dh = p256dh
        existing.auth = auth
        existing.device_label = device_label
        existing.user_agent = user_agent
        existing.failure_count = 0
        if takeover:
            # The device now belongs to a new account: never deliver events
            # that predate this registration (the scan compares created_at).
            existing.created_at = utcnow()
        await db.commit()
        await db.refresh(existing)
        # Ids only: the endpoint and keys are capability material.
        logger.info(
            "push subscription registered user_id=%s subscription_id=%s", user.id, existing.id
        )
        return existing
    # Two concurrent first registrations of one browser race here: the loser
    # inserts nothing and then refreshes the winner's row for the same user.
    row_id = await db.scalar(
        pg_insert(PushSubscription)
        .values(
            user_id=user.id,
            endpoint=candidate,
            p256dh=p256dh,
            auth=auth,
            device_label=device_label,
            user_agent=user_agent,
        )
        .on_conflict_do_nothing(index_elements=["endpoint"])
        .returning(PushSubscription.id)
    )
    if row_id is None:
        await db.rollback()
        row = await db.scalar(
            select(PushSubscription)
            .where(PushSubscription.endpoint == candidate)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        assert row is not None
        row.p256dh = p256dh
        row.auth = auth
        row.device_label = device_label
        row.user_agent = user_agent
        row.failure_count = 0
        await db.commit()
        await db.refresh(row)
    else:
        await db.commit()
        row = await db.get(PushSubscription, row_id)
        assert row is not None
    logger.info("push subscription registered user_id=%s subscription_id=%s", user.id, row.id)
    return row


async def list_subscriptions(db: AsyncSession, user_id: int) -> Sequence[PushSubscription]:
    return (
        await db.scalars(
            select(PushSubscription)
            .where(PushSubscription.user_id == user_id)
            .order_by(PushSubscription.created_at, PushSubscription.id)
        )
    ).all()


async def _delete_subscription(db: AsyncSession, row: PushSubscription, user_id: int) -> None:
    subscription_id = row.id
    await db.delete(row)
    await db.commit()
    logger.info("push subscription removed user_id=%s subscription_id=%s", user_id, subscription_id)


async def remove_subscription(db: AsyncSession, user_id: int, endpoint: str) -> bool:
    """Delete the caller's subscription for *endpoint* (idempotent).

    Another user's endpoint is untouched and indistinguishable from an
    unknown one (always a 204 at the API), matching the 404-hiding rule.
    """
    row = await db.scalar(
        select(PushSubscription).where(
            PushSubscription.user_id == user_id,
            PushSubscription.endpoint == endpoint.strip(),
        )
    )
    if row is None:
        return False
    await _delete_subscription(db, row, user_id)
    return True


async def remove_subscription_by_id(db: AsyncSession, user_id: int, subscription_id: int) -> bool:
    """Delete one of the caller's listed devices by id (idempotent, owner-scoped)."""
    row = await db.scalar(
        select(PushSubscription).where(
            PushSubscription.user_id == user_id,
            PushSubscription.id == subscription_id,
        )
    )
    if row is None:
        return False
    await _delete_subscription(db, row, user_id)
    return True


def retryable_send_error(exc: BaseException) -> bool:
    """Whether a sender exception is worth retrying.

    Connect-level failures never reached the push service, so a retry is
    safe. Read timeouts and the total deadline are ambiguous (the message may
    already be accepted): they stay at-most-once and only count toward
    pruning, never toward a retry.
    """
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return True
    return isinstance(exc, OSError) and not isinstance(exc, TimeoutError)


async def deliver_notification(
    db: AsyncSession,
    notification: Notification,
    settings: Settings,
    *,
    sender: PushSender,
    now: datetime | None = None,
) -> PushDeliveryResult:
    """Encrypt and send one notification to its owner's subscriptions.

    Delivery-time suppression mirrors email: preference, disabled account,
    project visibility and mutes are re-checked here, not at fan-out time.
    Every subscription is isolated; 404/410 deletes it, 2xx marks it used,
    anything else is counted for the retry decision.
    """
    moment = now if now is not None else utcnow()
    preference = preference_values(await db.get(NotificationPreference, notification.user_id))
    if not preference.push_enabled:
        return PushDeliveryResult(skipped=True)
    user = await db.get(User, notification.user_id)
    if user is None or user.is_disabled:
        return PushDeliveryResult(skipped=True)
    if notification.project_id is not None and not await user_can_access_project(
        db, user, notification.project_id
    ):
        return PushDeliveryResult(skipped=True)
    if await muted_targets(
        db,
        user.id,
        project_id=notification.project_id,
        task_id=notification.task_id,
    ):
        return PushDeliveryResult(skipped=True)
    subscriptions = (
        await db.scalars(
            select(PushSubscription)
            .where(PushSubscription.user_id == user.id)
            .order_by(PushSubscription.id)
            .limit(MAX_SUBSCRIPTIONS_PER_DELIVERY)
        )
    ).all()
    if not subscriptions:
        return PushDeliveryResult(skipped=True)

    payload = json.dumps(push_payload(notification), separators=(",", ":")).encode("utf-8")
    public_key = settings.web_push_vapid_public_key
    private_key = settings.web_push_vapid_private_key.get_secret_value()
    sent = gone = failed = retryable = 0
    for subscription in subscriptions:
        # Re-validate immediately before the send (DNS can change since
        # registration), exactly like the webhook dispatcher; the residual
        # rebinding window is documented in docs/pwa.md.
        try:
            await validate_webhook_url(
                subscription.endpoint,
                allow_private_targets=settings.webhook_allow_private_targets,
                allowed_hosts=tuple(settings.webhook_allowed_hosts),
            )
        except WebhookUrlError as exc:
            subscription.failure_count += 1
            if exc.transient:
                retryable += 1
            else:
                failed += 1
            logger.warning(
                "push target rejected subscription_id=%s transient=%s",
                subscription.id,
                exc.transient,
            )
            if subscription.failure_count >= MAX_SUBSCRIPTION_FAILURES:
                await db.delete(subscription)
            continue
        try:
            body = encrypt_web_push_payload(
                payload, p256dh=subscription.p256dh, auth=subscription.auth
            )
            headers = vapid_headers(
                endpoint=subscription.endpoint,
                public_key=public_key,
                private_key=private_key,
                subject=settings.web_push_subject,
                ttl_seconds=settings.web_push_ttl_seconds,
                now=moment,
            )
            status = await sender(subscription.endpoint, headers, body)
        except Exception as exc:  # noqa: BLE001 - one device must not stop the rest
            subscription.failure_count += 1
            if retryable_send_error(exc):
                retryable += 1
            else:
                failed += 1
            logger.warning(
                "push send failed subscription_id=%s error=%s",
                subscription.id,
                type(exc).__name__,
            )
            if subscription.failure_count >= MAX_SUBSCRIPTION_FAILURES:
                await db.delete(subscription)
            continue
        if status in {404, 410}:
            # The push service says the endpoint is gone: drop it for good.
            await db.delete(subscription)
            gone += 1
            continue
        if 200 <= status < 300:
            subscription.last_used_at = moment
            subscription.failure_count = 0
            sent += 1
            continue
        subscription.failure_count += 1
        if status == 429 or status >= 500:
            retryable += 1
        else:
            failed += 1
        if subscription.failure_count >= MAX_SUBSCRIPTION_FAILURES:
            # Repeated failures (bad keys, revoked VAPID, dead host): stop
            # retrying this device forever.
            await db.delete(subscription)
    await db.commit()
    logger.info(
        "push delivery notification_id=%s sent=%s gone=%s failed=%s retryable=%s",
        notification.id,
        sent,
        gone,
        failed,
        retryable,
    )
    return PushDeliveryResult(sent=sent, gone=gone, failed=failed, retryable=retryable)


async def scan_push_notifications(
    db: AsyncSession,
    settings: Settings,
    *,
    now: datetime | None = None,
    limit: int = PUSH_SCAN_LIMIT,
) -> int:
    """Enqueue one idempotent ``push.send`` job per fresh unpushed notification.

    Only notifications newer than a live subscription are eligible, so
    enabling push (or subscribing a new device) never replays history. Rows
    are stamped ``pushed_at`` whether or not the insert won, keeping the scan
    progressing; a dead-lettered job is an admin's to requeue.
    """
    if not web_push_ready(settings):
        return 0
    moment = now if now is not None else utcnow()
    rows = (
        await db.scalars(
            select(Notification.id)
            .join(User, User.id == Notification.user_id)
            .outerjoin(
                NotificationPreference,
                NotificationPreference.user_id == Notification.user_id,
            )
            .where(
                Notification.pushed_at.is_(None),
                Notification.created_at <= moment - SETTLE_DELAY,
                Notification.created_at >= moment - PUSH_FRESHNESS,
                User.is_disabled.is_(False),
                func.coalesce(NotificationPreference.push_enabled, True).is_(True),
                exists(
                    select(1).where(
                        PushSubscription.user_id == Notification.user_id,
                        PushSubscription.created_at <= Notification.created_at,
                    )
                ),
            )
            .order_by(Notification.id)
            .limit(limit)
        )
    ).all()
    if not rows:
        return 0
    enqueued = 0
    for notification_id in rows:
        result = await db.execute(
            pg_insert(SchedulerJob)
            .values(
                kind="push.send",
                status="pending",
                run_at=moment,
                payload={"notification_id": notification_id},
                idempotency_key=f"notification.push:{notification_id}",
                attempts=0,
                max_attempts=settings.scheduler_max_attempts,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
        enqueued += int(getattr(result, "rowcount", 0) or 0)
    await db.execute(update(Notification).where(Notification.id.in_(rows)).values(pushed_at=moment))
    await db.commit()
    return enqueued


async def handle_push_job(
    db: AsyncSession,
    job: SchedulerJob,
    settings: Settings | None = None,
    *,
    sender: PushSender | None = None,
    now: datetime | None = None,
) -> None:
    """Deliver one notification; raise only when a retry could help.

    A partial success never raises (a retry would duplicate the devices that
    already received it). With zero successes and a retryable failure the
    scheduler retries with backoff; the subscription cleanup above was
    already committed by :func:`deliver_notification`.
    """
    resolved = settings if settings is not None else Settings()
    if not web_push_ready(resolved):
        return
    payload = dict(job.payload or {})
    raw_id = payload.get("notification_id")
    if raw_id is None:
        return
    notification_id = raw_id if isinstance(raw_id, int) else int(str(raw_id))
    notification = await db.get(Notification, notification_id)
    if notification is None:
        return
    active_sender = (
        sender if sender is not None else http_push_sender(resolved.web_push_timeout_seconds)
    )
    result = await deliver_notification(db, notification, resolved, sender=active_sender, now=now)
    if result.sent == 0 and result.retryable > 0:
        raise PushDeliveryError("retryable push delivery failure")
