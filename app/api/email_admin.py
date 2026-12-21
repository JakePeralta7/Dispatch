"""Instance-admin email transport, test send and outbox visibility.

Everything here is session-only: /admin is a token-forbidden prefix, so an API
token (and therefore the MCP server) can never read the outbox or trigger a
test send. SMTP secrets are never part of any response -- the effective
settings endpoint already exposes only ``smtp_password_configured``.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from sqlalchemy import delete, func, select

from app.api.deps import DbSession, InstanceAdminCaller
from app.config import Settings
from app.errors import AppError, conflict, not_found, validation_error
from app.models import EmailOutbox, SchedulerJob, utcnow
from app.schemas.common import Items
from app.schemas.email import (
    EmailOutboxRead,
    EmailStatusRead,
    EmailTestCreate,
    EmailTestResult,
)
from app.services.email import EmailSendError, send_test_email
from app.vocabularies import EMAIL_OUTBOX_STATUSES

router = APIRouter(tags=["admin"])

_MAX_LIMIT = 200


def _settings(request: Request) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


def outbox_read(row: EmailOutbox) -> EmailOutboxRead:
    return EmailOutboxRead(
        id=row.id,
        user_id=row.user_id,
        to_address=row.to_address,
        subject=row.subject,
        template_key=row.template_key,
        template_version=row.template_version,
        status=row.status,  # type: ignore[arg-type]
        attempts=row.attempts,
        max_attempts=row.max_attempts,
        next_attempt_at=row.next_attempt_at,
        last_error=row.last_error,
        sent_at=row.sent_at,
        idempotency_key=row.idempotency_key,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/admin/email/status", response_model=EmailStatusRead)
async def email_status(
    request: Request, db: DbSession, current: InstanceAdminCaller
) -> EmailStatusRead:
    """Transport readiness plus outbox counts by state."""
    settings = _settings(request)
    rows = (
        await db.execute(select(EmailOutbox.status, func.count()).group_by(EmailOutbox.status))
    ).all()
    counts = {str(status): int(count) for status, count in rows}
    return EmailStatusRead(
        enabled=bool(settings.email_enabled),
        configured=settings.email_configured,
        from_address=settings.smtp_from_address,
        pending=counts.get("pending", 0),
        failed=counts.get("failed", 0),
        dead_letter=counts.get("dead_letter", 0),
        sent=counts.get("sent", 0),
        cancelled=counts.get("cancelled", 0),
    )


@router.post("/admin/email/test", response_model=EmailTestResult)
async def send_test(
    payload: EmailTestCreate,
    request: Request,
    db: DbSession,
    current: InstanceAdminCaller,
) -> EmailTestResult:
    """Send a synchronous test message to prove the SMTP settings work."""
    target = (payload.to_address or current.user.email or "").strip()
    if not target:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "to_address",
            "Provide a recipient address.",
        )
    try:
        await send_test_email(_settings(request), target)
    except EmailSendError as exc:
        # EmailSendError is already sanitized (no credentials, no ciphertext).
        raise AppError("email_send_failed", str(exc), 502) from None
    return EmailTestResult(sent=True, to_address=target)


@router.get("/admin/email/outbox", response_model=Items[EmailOutboxRead])
async def list_outbox(
    db: DbSession,
    current: InstanceAdminCaller,
    status: str | None = None,
    limit: int = Query(default=50, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[EmailOutboxRead]:
    """Newest-first outbox history with an optional status filter."""
    if status is not None and status not in EMAIL_OUTBOX_STATUSES:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "status",
            "Use one of: " + ", ".join(EMAIL_OUTBOX_STATUSES) + ".",
        )
    stmt = select(EmailOutbox)
    if status is not None:
        stmt = stmt.where(EmailOutbox.status == status)
    rows = (
        await db.scalars(
            stmt.order_by(EmailOutbox.id.desc()).offset(offset).limit(min(limit, _MAX_LIMIT))
        )
    ).all()
    return Items(items=[outbox_read(row) for row in rows])


@router.post("/admin/email/outbox/{outbox_id}/retry", response_model=EmailOutboxRead)
async def retry_outbox(
    outbox_id: int, db: DbSession, current: InstanceAdminCaller
) -> EmailOutboxRead:
    """Requeue a failed/dead-letter message with a fresh attempt budget.

    Stale ``email.send`` scheduler jobs for the row are removed so the next
    scan can enqueue under a fresh idempotency key (attempt 0).
    """
    row = await db.scalar(
        select(EmailOutbox)
        .where(EmailOutbox.id == outbox_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found("Email outbox message")
    if row.status not in {"failed", "dead_letter"}:
        raise conflict(
            "outbox_not_retryable", "Only failed or dead-letter messages can be retried."
        )
    await db.execute(
        delete(SchedulerJob).where(SchedulerJob.idempotency_key.like(f"email.send:{row.id}:%"))
    )
    row.status = "pending"
    row.attempts = 0
    row.next_attempt_at = utcnow()
    row.last_error = None
    await db.commit()
    return outbox_read(row)
