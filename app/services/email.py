"""SMTP transport and the durable email outbox.

Delivery is split in two:

* :func:`enqueue_email` writes the rendered message to ``email_outbox`` in the
  caller's transaction (unique idempotency key = at-most-once enqueue).
* The E09 scheduler drives it: :func:`scan_email_outbox` turns due rows into
  ``email.send`` jobs (one per attempt, unique key) and
  :func:`handle_email_job` performs one delivery, advancing the row to
  ``sent``/``failed``/``dead_letter``. SMTP transport failures are recorded on
  the row instead of raising, so the scheduler job itself stays green and the
  outbox owns retry/backoff/dead-letter state.

SMTP is at-least-once by nature (a lost acknowledgement can resend); the
unique enqueue key plus the row lock keep duplicate *messages* out of the
queue, and every log line goes through the fleet redaction policy. The SMTP
password is read from the encrypted runtime settings snapshot and is never
logged, stored in the outbox or returned by the API.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr, parseaddr

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.log_redaction import redact_text
from app.models import (
    EmailOutbox,
    Notification,
    NotificationPreference,
    SchedulerJob,
    User,
    utcnow,
)
from app.services.email_templates import RenderedEmail
from app.services.notifications import muted_targets, user_can_access_project

logger = logging.getLogger("dispatch.email")

#: Rows one outbox scan may enqueue.
SCAN_LIMIT = 100

#: Retry backoff ceiling for the outbox (seconds).
MAX_BACKOFF_SECONDS = 3600

#: How long a claimed outbox row is leased to one sender. Longer than the
#: maximum SMTP timeout (120s) so a live send is never re-claimed.
OUTBOX_LEASE_SECONDS = 300


class EmailSendError(Exception):
    """A sanitized transport/configuration failure (never carries secrets)."""


@dataclass(frozen=True, slots=True)
class EmailMessage:
    """One plain message handed to the SMTP transport."""

    to_address: str
    subject: str
    text: str
    html: str | None = None


def _clean_header(value: str) -> str:
    """Strip CR/LF so a user value can never inject a header."""
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())


def _validated_address(raw: str) -> str:
    address = parseaddr(raw)[1].strip()
    if not address or "@" not in address or len(address) > 320:
        raise EmailSendError("invalid recipient address")
    return address


def _send_sync(settings: Settings, message: EmailMessage) -> None:
    """Blocking SMTP conversation (run in a worker thread by the async API)."""
    host = settings.smtp_host.strip()
    if not host:
        raise EmailSendError("SMTP host is not configured")
    from_address = _validated_address(settings.smtp_from_address)
    to_address = _validated_address(message.to_address)
    mime = MimeMessage()
    mime["From"] = formataddr((_clean_header(settings.smtp_from_name), from_address))
    mime["To"] = to_address
    mime["Subject"] = _clean_header(message.subject)
    mime.set_content(message.text)
    if message.html:
        mime.add_alternative(message.html, subtype="html")

    timeout = settings.smtp_timeout_seconds
    server: smtplib.SMTP
    try:
        if settings.smtp_security == "ssl":
            server = smtplib.SMTP_SSL(host, settings.smtp_port, timeout=timeout)
        else:
            server = smtplib.SMTP(host, settings.smtp_port, timeout=timeout)
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailSendError(f"connect failed: {type(exc).__name__}") from None

    try:
        server.ehlo()
        if settings.smtp_security == "starttls":
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
        username = settings.smtp_username.strip()
        if username:
            server.login(username, settings.smtp_password.get_secret_value())
        server.send_message(mime)
    except smtplib.SMTPAuthenticationError:
        raise EmailSendError("SMTP authentication failed") from None
    except (OSError, smtplib.SMTPException) as exc:
        # The exception text can echo server banners/credentials; keep only a
        # redacted, bounded summary.
        detail = redact_text(str(exc))[:300]
        raise EmailSendError(f"send failed: {type(exc).__name__}: {detail}") from None
    finally:
        try:
            server.quit()
        except OSError, smtplib.SMTPException:
            server.close()


async def send_email(settings: Settings, message: EmailMessage) -> None:
    """Send one message through SMTP without blocking the event loop."""
    await asyncio.to_thread(_send_sync, settings, message)


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(MAX_BACKOFF_SECONDS, 30 * (2 ** max(0, attempts - 1))))


async def enqueue_email(
    db: AsyncSession,
    *,
    to_address: str,
    rendered: RenderedEmail,
    context: dict[str, object] | None = None,
    user_id: int | None = None,
    idempotency_key: str | None = None,
    max_attempts: int = 5,
    now: datetime | None = None,
) -> EmailOutbox | None:
    """Insert one outbox row; a duplicate idempotency key returns ``None``."""
    moment = now if now is not None else utcnow()
    stmt = (
        pg_insert(EmailOutbox)
        .values(
            user_id=user_id,
            to_address=_validated_address(to_address),
            subject=rendered.subject,
            body_text=rendered.text,
            body_html=rendered.html,
            template_key=rendered.template_key,
            template_version=rendered.template_version,
            context=context or {},
            status="pending",
            attempts=0,
            max_attempts=max(1, max_attempts),
            next_attempt_at=moment,
            idempotency_key=idempotency_key,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(EmailOutbox.id)
    )
    row_id = await db.scalar(stmt)
    if row_id is None:
        return None
    return await db.get(EmailOutbox, row_id)


async def scan_email_outbox(
    db: AsyncSession, settings: Settings, *, now: datetime | None = None, limit: int = SCAN_LIMIT
) -> int:
    """Enqueue an ``email.send`` job for every due outbox row (idempotent).

    One job per attempt: the key carries the row's attempt counter, so a scan
    running every tick cannot duplicate a queued delivery, while a row that a
    handler moved to ``failed`` with a later ``next_attempt_at`` becomes
    eligible again under a fresh key.
    """
    if not settings.email_configured:
        return 0
    moment = now if now is not None else utcnow()
    rows = (
        await db.scalars(
            select(EmailOutbox)
            .where(
                EmailOutbox.status.in_(("pending", "failed")),
                EmailOutbox.next_attempt_at <= moment,
            )
            .order_by(EmailOutbox.next_attempt_at, EmailOutbox.id)
            .limit(limit)
        )
    ).all()
    enqueued = 0
    for row in rows:
        result = await db.execute(
            pg_insert(SchedulerJob)
            .values(
                kind="email.send",
                status="pending",
                run_at=moment,
                payload={"outbox_id": row.id},
                idempotency_key=f"email.send:{row.id}:{row.attempts}",
                attempts=0,
                max_attempts=settings.scheduler_max_attempts,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
        enqueued += int(getattr(result, "rowcount", 0) or 0)
    await db.commit()
    return enqueued


async def handle_email_job(
    db: AsyncSession, job: SchedulerJob, settings: Settings | None = None
) -> None:
    """Deliver one outbox row and advance its retry state.

    Transport failures never raise: the row records the redacted error and
    either a backoff timestamp or the dead-letter state, keeping the E09 job
    table's dead-letter meaning for genuinely crashed work.
    """
    resolved = settings if settings is not None else Settings()
    payload = dict(job.payload or {})
    raw_id = payload.get("outbox_id")
    if raw_id is None:
        return
    outbox_id = raw_id if isinstance(raw_id, int) else int(str(raw_id))
    moment = utcnow()
    row = await _locked_outbox(db, outbox_id)
    if row is None or row.status in {"sent", "cancelled"}:
        return
    if row.next_attempt_at > moment:
        # Another worker holds the lease, or the retry backoff has not
        # elapsed. The scan/ requeue path owns the next attempt.
        return
    suppression = await _delivery_suppressed(db, row)
    if suppression is not None:
        # Delivery-time re-check: a mute, unsubscribe, preference change,
        # membership removal or stale address after enqueue stops the
        # message (transactional mail bypasses routing prefs by design).
        row.status = "cancelled"
        row.last_error = suppression
        await db.commit()
        return
    message = EmailMessage(
        to_address=row.to_address,
        subject=row.subject,
        text=row.body_text,
        html=row.body_html,
    )
    # Lease the row and release the lock before the SMTP conversation: a send
    # can take up to smtp_timeout_seconds and must not pin a row lock or the
    # scheduler's transaction open across network I/O. A crashed sender's
    # lease expires and the reclaimed scheduler job retries (at-least-once).
    row.next_attempt_at = moment + timedelta(seconds=OUTBOX_LEASE_SECONDS)
    await db.commit()
    try:
        await send_email(resolved, message)
    except EmailSendError as exc:
        await _finish_attempt(db, outbox_id, error=str(exc))
        return
    except Exception as exc:  # noqa: BLE001 - unexpected transport bug, still no crash
        await _finish_attempt(db, outbox_id, error=redact_text(f"{type(exc).__name__}: {exc}"))
        return
    await _finish_attempt(db, outbox_id, error=None)


async def _locked_outbox(db: AsyncSession, outbox_id: int) -> EmailOutbox | None:
    """Row-lock one outbox row with a fresh read (short lock only)."""
    return await db.scalar(
        select(EmailOutbox)
        .where(EmailOutbox.id == outbox_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


#: Template keys whose delivery obeys notification routing. Anything else
#: (password reset, invitation, admin test email) is transactional and must
#: bypass preferences and mutes -- an opt-out from notifications can never
#: stop a password reset the user explicitly asked for.
#: Keep in sync with email_templates.LATEST_VERSION minus the transactional
#: keys above; tests/test_email_delivery.py fails on drift. Project and
#: approval templates are notification mail too: they must obey opt-out,
#: mutes and access removal at send time, not only at enqueue time.
NOTIFICATION_TEMPLATE_KEYS = frozenset(
    {
        "mention",
        "assignment",
        "comment",
        "due_soon",
        "overdue",
        "digest",
        "project_update",
        "project_mention",
        "project_comment",
        "approval_requested",
        "approval_decided",
    }
)


def _same_address(left: str, right: str) -> bool:
    """Case-insensitive mailbox comparison (display names ignored)."""
    return parseaddr(left)[1].strip().lower() == parseaddr(right)[1].strip().lower()


async def _delivery_suppressed(db: AsyncSession, row: EmailOutbox) -> str | None:
    """Reason to cancel this message at send time, or None to deliver it.

    Account-level checks apply to every kind: a missing/disabled account or a
    recipient address that changed since enqueue is stale mail. Routing
    checks (email opt-out, digest off, mutes, project access) apply only to
    notification/digest mail; transactional password-reset and invitation
    messages deliberately bypass them so an opted-out user can still recover
    their account (and an admin can resend an invitation).
    """
    if row.user_id is None:
        return None
    # populate_existing: the caller's session may hold a pre-change copy
    # (unsubscribe/mute just committed elsewhere), and a stale read would send
    # mail the user already opted out of.
    user = await db.scalar(
        select(User).where(User.id == row.user_id).execution_options(populate_existing=True)
    )
    if user is None or user.is_disabled:
        return "account unavailable"
    if user.email is None or not _same_address(user.email, row.to_address):
        return "recipient address changed"
    if row.template_key not in NOTIFICATION_TEMPLATE_KEYS:
        return None
    preference = await db.scalar(
        select(NotificationPreference)
        .where(NotificationPreference.user_id == row.user_id)
        .execution_options(populate_existing=True)
    )
    if preference is not None and (
        not preference.email_enabled or preference.digest_cadence == "off"
    ):
        return "email disabled by preference"
    context = dict(row.context or {})
    ids: list[int] = []
    raw = context.get("notification_id")
    if isinstance(raw, int):
        ids.append(raw)
    raw_many = context.get("digest_notification_ids")
    if isinstance(raw_many, list):
        ids.extend(item for item in raw_many if isinstance(item, int))
    for notification_id in ids:
        notification = await db.get(Notification, notification_id)
        if notification is None:
            continue
        if notification.project_id is not None and not await user_can_access_project(
            db, user, notification.project_id
        ):
            return "project access removed"
        if await muted_targets(
            db, user.id, project_id=notification.project_id, task_id=notification.task_id
        ):
            return "muted project or task"
    return None


async def _finish_attempt(db: AsyncSession, outbox_id: int, *, error: str | None) -> None:
    """Record one delivery outcome in its own short transaction."""
    row = await _locked_outbox(db, outbox_id)
    if row is None or row.status in {"sent", "cancelled"}:
        return
    moment = utcnow()
    row.attempts += 1
    if error is None:
        row.status = "sent"
        row.sent_at = moment
        row.last_error = None
        logger.info("email outbox %s sent (%s)", row.id, row.template_key)
    else:
        row.last_error = error[:2000]
        if row.attempts >= row.max_attempts:
            row.status = "dead_letter"
        else:
            row.status = "failed"
            row.next_attempt_at = moment + _backoff(row.attempts)
        logger.warning(
            "email outbox %s delivery failed attempt %s/%s: %s",
            row.id,
            row.attempts,
            row.max_attempts,
            row.last_error,
        )
    await db.commit()


async def send_test_email(settings: Settings, to_address: str) -> None:
    """Send a synchronous test message (admin action); raises EmailSendError."""
    from app.services.email_templates import render_email

    if not settings.email_configured:
        raise EmailSendError("email is not enabled or SMTP is not configured")
    rendered = render_email("test_email", {})
    await send_email(
        settings,
        EmailMessage(
            to_address=to_address,
            subject=rendered.subject,
            text=rendered.text,
            html=rendered.html,
        ),
    )
