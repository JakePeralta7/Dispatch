"""Scheduled finite-retention sweeps for the unbounded growth tables (DP8).

Two tables otherwise grow forever: activity_event (the append-only
activity log, which doubles as the derived inbox source) with its
inbox_read receipts, and session rows, which expire by check in
app.auth.sessions but were never purged. This module deletes, in
bounded batches:

* activity_event rows older than the retention horizon (default 90
  days), preceded in the same transaction by their inbox_read
  receipts (FK-safe order; the CASCADE would also remove them, but the
  explicit delete keeps the counts honest and the order obvious). The
  inbox is derived from activity rows, so an aged-out activity removes
  its read and unread inbox entries with it -- that is the finite
  inbox DP8 asks for. Receipts are never swept on their own: deleting
  a receipt while keeping its activity would resurrect the entry as
  unread.
* session rows whose expires_at has passed (their own expiry logic:
  7-day absolute expiry in app.auth.sessions). Revoked and idle-expired
  rows are deleted on the same predicate once the absolute expiry
  passes; a still-unexpired row is never touched.
* succeeded scheduler_job rows older than the retention horizon. Failed
  and dead-letter jobs are kept for admin inspection/requeue; the unique
  idempotency key is safe to drop because the task_reminder ledger remains
  the duplicate-delivery guard.
* task_idempotency rows whose expires_at has passed. Replay entries
  live 7 days by contract (app.services.tasks); an expired row is also
  discarded lazily by the next request that presents its key, so this
  sweep only keeps the table bounded. The activity retention horizon
  does not apply: the row's own expires_at is authoritative.
* template_instantiation rows under the same 7-day replay contract
  (app.services.templates), swept identically so keys that are never
  retried do not accumulate forever.
* webhook_delivery rows that are finished (succeeded/dead_letter) and
  older than the webhook delivery horizon (default 30 days), plus finished
  rows beyond the per-subscription size cap (default 1000). Pending rows
  are the outbox and are never pruned. See docs/webhooks.md.

Resync-cursor rationale. activity_event.id is the monotonic cursor
clients replay: the HTTP activity endpoints page by id greater-than
after_id in ascending id order (app.services.tasks.activity._activity_page)
and the WebSocket bus publishes that id as activity_id; on queue
overflow the server sends resync_required and the client resyncs
through the HTTP endpoint. Deletes are a strict prefix of the id
order (oldest first, created_at before the cutoff), so a cursor
inside the retained window is unaffected; a client offline longer
than the horizon resumes with only the surviving rows after its
cursor -- the expired range is history loss DP8 accepts, and 90 days
dwarfs any legitimate disconnect/resync window (tickets live 60s,
activity hints are dropped for resync_required immediately).

Metering. Each sweep selects at most batch_size primary rows per
transaction, commits per batch, and stops after max_per_run primary
rows per table, so a huge backlog drains over successive ticks
instead of one unbounded DELETE. Re-runs are idempotent: the
predicates simply match nothing once caught up.

Wiring. Dispatch has no cron/worker: the single-replica lifespan in
app.main starts retention_loop as an asyncio task (the fleet Gateway
lifespan-loop pattern) and cancels it on shutdown. Sweep failures are
logged loudly and the loop retries next tick; they never crash the
host. No index is added for the created_at/expires_at predicates in
this change (no migration); both tables have only their pre-existing
indexes, so batch selection may scan -- batching and the per-run
bound keep each transaction small, and a (created_at, id) /
(expires_at) index is the recorded follow-up.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.config import Settings
from app.models import (
    ActivityEvent,
    AutomationRun,
    EmailActionToken,
    EmailOutbox,
    InboxRead,
    Notification,
    NotificationUnsubscribeToken,
    SchedulerJob,
    SecurityEvent,
    Session,
    TaskIdempotency,
    TemplateInstantiation,
    WebhookDelivery,
    utcnow,
)

logger = logging.getLogger("dispatch.retention")

__all__ = [
    "RetentionResult",
    "purge_automation_runs",
    "purge_delivered_notifications",
    "purge_expired_email_tokens",
    "purge_expired_idempotency",
    "purge_expired_template_instantiations",
    "purge_finished_email_outbox",
    "purge_finished_scheduler_jobs",
    "purge_security_events",
    "purge_expired_sessions",
    "purge_old_activity",
    "purge_webhook_deliveries",
    "retention_loop",
    "run_retention_sweep",
    "start_retention_task",
]


@dataclass(frozen=True, slots=True)
class RetentionResult:
    """Counts deleted by one sweep run (primary rows per table)."""

    activity_deleted: int = 0
    inbox_read_deleted: int = 0
    sessions_deleted: int = 0
    idempotency_deleted: int = 0
    template_instantiations_deleted: int = 0
    scheduler_jobs_deleted: int = 0
    webhook_deliveries_deleted: int = 0
    notifications_deleted: int = 0
    email_outbox_deleted: int = 0
    email_tokens_deleted: int = 0
    automation_runs_deleted: int = 0
    security_events_deleted: int = 0


def _check_bounds(batch_size: int, max_per_run: int) -> None:
    if batch_size < 1:
        raise ValueError("retention batch_size must be >= 1")
    if max_per_run < 1:
        raise ValueError("retention max_per_run must be >= 1")


async def purge_old_activity(
    db: AsyncSession,
    *,
    now: datetime,
    retention_days: int,
    batch_size: int,
    max_per_run: int,
) -> tuple[int, int]:
    """Delete activity rows (and their inbox receipts) past the horizon.

    Oldest ids first, batch_size primary rows per transaction, at most
    max_per_run activity rows in this call. retention_days <= 0 retains
    forever (the Gateway opt-out). Returns
    (activity_deleted, inbox_read_deleted).
    """
    if retention_days <= 0:
        return 0, 0
    _check_bounds(batch_size, max_per_run)
    cutoff = now - timedelta(days=retention_days)
    activity_deleted = 0
    receipts_deleted = 0
    while activity_deleted < max_per_run:
        take = min(batch_size, max_per_run - activity_deleted)
        result = await db.scalars(
            select(ActivityEvent.id)
            .where(ActivityEvent.created_at < cutoff)
            .order_by(ActivityEvent.id)
            .limit(take)
        )
        ids = list(result.all())
        if not ids:
            break
        receipts = await db.execute(delete(InboxRead).where(InboxRead.activity_id.in_(ids)))
        deleted = await db.execute(
            delete(ActivityEvent).where(
                ActivityEvent.id.in_(ids),
                ActivityEvent.created_at < cutoff,
            )
        )
        await db.commit()
        receipts_deleted += int(getattr(receipts, "rowcount", 0) or 0)
        batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
        activity_deleted += batch_deleted
        if batch_deleted < take:
            break
    return activity_deleted, receipts_deleted


async def purge_expired_sessions(
    db: AsyncSession,
    *,
    now: datetime,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete session rows whose absolute expires_at has passed.

    Same batching/bound as the activity sweep. Returns the count.
    """
    _check_bounds(batch_size, max_per_run)
    deleted_total = 0
    while deleted_total < max_per_run:
        take = min(batch_size, max_per_run - deleted_total)
        result = await db.scalars(
            select(Session.id).where(Session.expires_at <= now).order_by(Session.id).limit(take)
        )
        ids = list(result.all())
        if not ids:
            break
        deleted = await db.execute(
            delete(Session).where(Session.id.in_(ids), Session.expires_at <= now)
        )
        await db.commit()
        batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
        deleted_total += batch_deleted
        if batch_deleted < take:
            break
    return deleted_total


async def purge_expired_idempotency(
    db: AsyncSession,
    *,
    now: datetime,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete task_idempotency rows whose 7-day expires_at has passed.

    Same batching/bound as the other sweeps; expired rows are already
    treated as new by the create endpoint, so this only bounds growth.
    Returns the count.
    """
    _check_bounds(batch_size, max_per_run)
    deleted_total = 0
    while deleted_total < max_per_run:
        take = min(batch_size, max_per_run - deleted_total)
        result = await db.scalars(
            select(TaskIdempotency.id)
            .where(TaskIdempotency.expires_at <= now)
            .order_by(TaskIdempotency.id)
            .limit(take)
        )
        ids = list(result.all())
        if not ids:
            break
        deleted = await db.execute(
            delete(TaskIdempotency).where(
                TaskIdempotency.id.in_(ids), TaskIdempotency.expires_at <= now
            )
        )
        await db.commit()
        batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
        deleted_total += batch_deleted
        if batch_deleted < take:
            break
    return deleted_total


async def purge_webhook_deliveries(
    db: AsyncSession,
    *,
    now: datetime,
    retention_days: int,
    max_per_subscription: int,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete finished webhook deliveries past the age or per-subscription cap.

    Pending rows are the outbox and are never touched. Age and size share the
    per-run bound; the oldest rows go first and each batch commits so a large
    backlog drains over ticks. Returns the number of rows deleted.
    """
    if retention_days <= 0 and max_per_subscription <= 0:
        return 0
    _check_bounds(batch_size, max_per_run)
    deleted_total = 0
    # Prune leaves only: a row with any replay child is left for a later
    # sweep (bottom-up), so deleting an original can never cascade away a
    # pending replay. The self-FK is ON DELETE CASCADE, and pending rows are
    # never pruned by contract.
    child = aliased(WebhookDelivery)
    prunable = (
        WebhookDelivery.status != "pending",
        ~exists(select(child.id).where(child.replay_of_id == WebhookDelivery.id)),
    )

    async def _delete_batch(ids: list[int], take: int) -> bool:
        result = await db.execute(
            delete(WebhookDelivery).where(
                WebhookDelivery.id.in_(ids),
                *prunable,
            )
        )
        await db.commit()
        batch_deleted = int(getattr(result, "rowcount", 0) or 0)
        nonlocal deleted_total
        deleted_total += batch_deleted
        return batch_deleted == take

    if retention_days > 0:
        cutoff = now - timedelta(days=retention_days)
        while deleted_total < max_per_run:
            take = min(batch_size, max_per_run - deleted_total)
            ids = list(
                (
                    await db.scalars(
                        select(WebhookDelivery.id)
                        .where(
                            *prunable,
                            WebhookDelivery.created_at < cutoff,
                        )
                        .order_by(WebhookDelivery.id)
                        .limit(take)
                    )
                ).all()
            )
            if not ids or not await _delete_batch(ids, take):
                break

    if max_per_subscription > 0 and deleted_total < max_per_run:
        ranked = (
            select(
                WebhookDelivery.id.label("id"),
                func.row_number()
                .over(
                    partition_by=WebhookDelivery.subscription_id,
                    order_by=WebhookDelivery.id.desc(),
                )
                .label("rank"),
            )
            .where(*prunable)
            .subquery()
        )
        while deleted_total < max_per_run:
            take = min(batch_size, max_per_run - deleted_total)
            ids = list(
                (
                    await db.scalars(
                        select(ranked.c.id)
                        .where(ranked.c.rank > max_per_subscription)
                        .order_by(ranked.c.id)
                        .limit(take)
                    )
                ).all()
            )
            if not ids or not await _delete_batch(ids, take):
                break
    return deleted_total


async def purge_expired_template_instantiations(
    db: AsyncSession,
    *,
    now: datetime,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete template_instantiation rows whose 7-day expires_at has passed.

    Same batching/bound as the task idempotency sweep: an expired row is
    already treated as new by the instantiate endpoints, so this only bounds
    growth from keys that are never retried. Returns the count.
    """
    _check_bounds(batch_size, max_per_run)
    deleted_total = 0
    while deleted_total < max_per_run:
        take = min(batch_size, max_per_run - deleted_total)
        result = await db.scalars(
            select(TemplateInstantiation.id)
            .where(TemplateInstantiation.expires_at <= now)
            .order_by(TemplateInstantiation.id)
            .limit(take)
        )
        ids = list(result.all())
        if not ids:
            break
        deleted = await db.execute(
            delete(TemplateInstantiation).where(
                TemplateInstantiation.id.in_(ids),
                TemplateInstantiation.expires_at <= now,
            )
        )
        await db.commit()
        batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
        deleted_total += batch_deleted
        if batch_deleted < take:
            break
    return deleted_total


async def purge_security_events(
    db: AsyncSession,
    *,
    now: datetime,
    retention_days: int,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete security audit rows past the horizon (0 retains forever)."""
    if retention_days <= 0:
        return 0
    _check_bounds(batch_size, max_per_run)
    cutoff = now - timedelta(days=retention_days)
    deleted_total = 0
    while deleted_total < max_per_run:
        take = min(batch_size, max_per_run - deleted_total)
        ids = list(
            (
                await db.scalars(
                    select(SecurityEvent.id)
                    .where(SecurityEvent.created_at < cutoff)
                    .order_by(SecurityEvent.id)
                    .limit(take)
                )
            ).all()
        )
        if not ids:
            break
        deleted = await db.execute(
            delete(SecurityEvent).where(
                SecurityEvent.id.in_(ids), SecurityEvent.created_at < cutoff
            )
        )
        await db.commit()
        batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
        deleted_total += batch_deleted
        if batch_deleted < take:
            break
    return deleted_total


async def run_retention_sweep(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    retention_days: int = 90,
    batch_size: int = 500,
    max_per_run: int = 5000,
    webhook_delivery_days: int = 30,
    webhook_delivery_max_per_subscription: int = 1000,
    security_retention_days: int = 365,
    now: datetime | None = None,
) -> RetentionResult:
    """Run one bounded sweep of every eligible table."""
    moment = now if now is not None else utcnow()
    async with session_factory() as db:
        activity_deleted, receipts_deleted = await purge_old_activity(
            db,
            now=moment,
            retention_days=retention_days,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        sessions_deleted = await purge_expired_sessions(
            db,
            now=moment,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        idempotency_deleted = await purge_expired_idempotency(
            db,
            now=moment,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        template_instantiations_deleted = await purge_expired_template_instantiations(
            db,
            now=moment,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        scheduler_jobs_deleted = await purge_finished_scheduler_jobs(
            db,
            now=moment,
            retention_days=retention_days,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        webhook_deliveries_deleted = await purge_webhook_deliveries(
            db,
            now=moment,
            retention_days=webhook_delivery_days,
            max_per_subscription=webhook_delivery_max_per_subscription,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        notifications_deleted = await purge_delivered_notifications(
            db,
            now=moment,
            retention_days=retention_days,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        email_outbox_deleted = await purge_finished_email_outbox(
            db,
            now=moment,
            retention_days=retention_days,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        email_tokens_deleted = await purge_expired_email_tokens(
            db,
            now=moment,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        automation_runs_deleted = await purge_automation_runs(
            db,
            now=moment,
            retention_days=retention_days,
            max_per_rule=5000,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
        security_events_deleted = await purge_security_events(
            db,
            now=moment,
            retention_days=security_retention_days,
            batch_size=batch_size,
            max_per_run=max_per_run,
        )
    result = RetentionResult(
        activity_deleted=activity_deleted,
        inbox_read_deleted=receipts_deleted,
        sessions_deleted=sessions_deleted,
        idempotency_deleted=idempotency_deleted,
        template_instantiations_deleted=template_instantiations_deleted,
        scheduler_jobs_deleted=scheduler_jobs_deleted,
        webhook_deliveries_deleted=webhook_deliveries_deleted,
        notifications_deleted=notifications_deleted,
        email_outbox_deleted=email_outbox_deleted,
        email_tokens_deleted=email_tokens_deleted,
        automation_runs_deleted=automation_runs_deleted,
        security_events_deleted=security_events_deleted,
    )
    if (
        activity_deleted
        or receipts_deleted
        or sessions_deleted
        or idempotency_deleted
        or template_instantiations_deleted
        or scheduler_jobs_deleted
        or webhook_deliveries_deleted
        or notifications_deleted
        or email_outbox_deleted
        or email_tokens_deleted
        or automation_runs_deleted
        or security_events_deleted
    ):
        logger.info(
            "retention sweep deleted activity=%s inbox_read=%s sessions=%s "
            "idempotency=%s template_instantiations=%s scheduler_jobs=%s "
            "webhook_deliveries=%s notifications=%s email_outbox=%s "
            "email_tokens=%s automation_runs=%s security_events=%s",
            result.activity_deleted,
            result.inbox_read_deleted,
            result.sessions_deleted,
            result.idempotency_deleted,
            result.template_instantiations_deleted,
            result.scheduler_jobs_deleted,
            result.webhook_deliveries_deleted,
            result.notifications_deleted,
            result.email_outbox_deleted,
            result.email_tokens_deleted,
            result.automation_runs_deleted,
            result.security_events_deleted,
        )
    return result


async def retention_loop(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    interval_seconds: int,
    retention_days: int,
    batch_size: int,
    max_per_run: int,
    webhook_delivery_days: int = 30,
    webhook_delivery_max_per_subscription: int = 1000,
    security_retention_days: int = 365,
) -> None:
    """Sweep immediately, then every interval_seconds, forever.

    A failed sweep logs loudly and the loop waits for the next tick;
    only cancellation (lifespan shutdown) ends the loop.
    """
    while True:
        try:
            await run_retention_sweep(
                session_factory,
                retention_days=retention_days,
                batch_size=batch_size,
                max_per_run=max_per_run,
                webhook_delivery_days=webhook_delivery_days,
                webhook_delivery_max_per_subscription=webhook_delivery_max_per_subscription,
                security_retention_days=security_retention_days,
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a sweep failure must not kill the host
            logger.exception("retention sweep failed; retrying next tick")
        await asyncio.sleep(interval_seconds)


def start_retention_task(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> asyncio.Task[None] | None:
    """Start the retention loop unless retention is disabled (default: on)."""
    if not settings.retention_enabled:
        logger.info("retention sweeps disabled by settings; loop not started")
        return None
    return asyncio.create_task(
        retention_loop(
            session_factory,
            interval_seconds=settings.retention_interval_seconds,
            retention_days=settings.retention_activity_days,
            batch_size=settings.retention_batch_size,
            max_per_run=settings.retention_max_per_run,
            webhook_delivery_days=settings.retention_webhook_delivery_days,
            webhook_delivery_max_per_subscription=(
                settings.retention_webhook_delivery_max_per_subscription
            ),
            security_retention_days=settings.security_retention_days,
        ),
        name="retention-sweep",
    )


async def purge_delivered_notifications(
    db: AsyncSession,
    *,
    now: datetime,
    retention_days: int,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete notification rows past the horizon (delivered or not).

    The durable record exists to feed email/digests; once it is older than the
    activity horizon it is history (the activity row's own sweep is separate).
    Batched and bounded like every sweep; ``retention_days <= 0`` retains.
    """
    if retention_days <= 0:
        return 0
    _check_bounds(batch_size, max_per_run)
    cutoff = now - timedelta(days=retention_days)
    deleted_total = 0
    while deleted_total < max_per_run:
        take = min(batch_size, max_per_run - deleted_total)
        ids = list(
            (
                await db.scalars(
                    select(Notification.id)
                    .where(Notification.created_at < cutoff)
                    .order_by(Notification.id)
                    .limit(take)
                )
            ).all()
        )
        if not ids:
            break
        deleted = await db.execute(
            delete(Notification).where(Notification.id.in_(ids), Notification.created_at < cutoff)
        )
        await db.commit()
        batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
        deleted_total += batch_deleted
        if batch_deleted < take:
            break
    return deleted_total


async def purge_finished_email_outbox(
    db: AsyncSession,
    *,
    now: datetime,
    retention_days: int,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete sent/cancelled outbox rows past the horizon.

    Failed and dead-letter rows stay for admin inspection/retry, mirroring the
    scheduler-job sweep. Batched and bounded; ``retention_days <= 0`` retains.
    """
    if retention_days <= 0:
        return 0
    _check_bounds(batch_size, max_per_run)
    cutoff = now - timedelta(days=retention_days)
    deleted_total = 0
    while deleted_total < max_per_run:
        take = min(batch_size, max_per_run - deleted_total)
        ids = list(
            (
                await db.scalars(
                    select(EmailOutbox.id)
                    .where(
                        EmailOutbox.status.in_(("sent", "cancelled")),
                        EmailOutbox.updated_at < cutoff,
                    )
                    .order_by(EmailOutbox.id)
                    .limit(take)
                )
            ).all()
        )
        if not ids:
            break
        deleted = await db.execute(
            delete(EmailOutbox).where(
                EmailOutbox.id.in_(ids),
                EmailOutbox.status.in_(("sent", "cancelled")),
                EmailOutbox.updated_at < cutoff,
            )
        )
        await db.commit()
        batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
        deleted_total += batch_deleted
        if batch_deleted < take:
            break
    return deleted_total


async def purge_expired_email_tokens(
    db: AsyncSession,
    *,
    now: datetime,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete expired unsubscribe and action tokens (own expiry is the horizon)."""
    _check_bounds(batch_size, max_per_run)
    deleted_total = 0
    for model in (NotificationUnsubscribeToken, EmailActionToken):
        while deleted_total < max_per_run:
            take = min(batch_size, max_per_run - deleted_total)
            ids = list(
                (
                    await db.scalars(
                        select(model.id)
                        .where(model.expires_at <= now)
                        .order_by(model.id)
                        .limit(take)
                    )
                ).all()
            )
            if not ids:
                break
            deleted = await db.execute(
                delete(model).where(model.id.in_(ids), model.expires_at <= now)
            )
            await db.commit()
            batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
            deleted_total += batch_deleted
            if batch_deleted < take:
                break
    return deleted_total


async def purge_automation_runs(
    db: AsyncSession,
    *,
    now: datetime,
    retention_days: int,
    max_per_rule: int,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete automation run-log rows past the age horizon or per-rule cap.

    Pending/running rows are the execution queue and are never pruned. Age
    follows the activity horizon (retention_days <= 0 keeps by age only);
    the per-rule cap keeps the newest rows so the run-log viewer stays
    useful no matter how chatty a rule is. Batched and bounded like every
    sweep.
    """
    _check_bounds(batch_size, max_per_run)
    deleted_total = 0
    prunable = AutomationRun.status.not_in(("pending", "running"))
    if retention_days > 0:
        cutoff = now - timedelta(days=retention_days)
        while deleted_total < max_per_run:
            take = min(batch_size, max_per_run - deleted_total)
            ids = list(
                (
                    await db.scalars(
                        select(AutomationRun.id)
                        .where(prunable, AutomationRun.created_at < cutoff)
                        .order_by(AutomationRun.id)
                        .limit(take)
                    )
                ).all()
            )
            if not ids:
                break
            result = await db.execute(
                delete(AutomationRun).where(
                    AutomationRun.id.in_(ids), AutomationRun.created_at < cutoff
                )
            )
            await db.commit()
            batch_deleted = int(getattr(result, "rowcount", 0) or 0)
            deleted_total += batch_deleted
            if batch_deleted < take:
                break
    if max_per_rule > 0 and deleted_total < max_per_run:
        ranked = (
            select(
                AutomationRun.id.label("id"),
                func.row_number()
                .over(
                    partition_by=AutomationRun.rule_id,
                    order_by=AutomationRun.id.desc(),
                )
                .label("rank"),
            )
            .where(prunable)
            .subquery()
        )
        while deleted_total < max_per_run:
            take = min(batch_size, max_per_run - deleted_total)
            ids = list(
                (
                    await db.scalars(
                        select(ranked.c.id)
                        .where(ranked.c.rank > max_per_rule)
                        .order_by(ranked.c.id)
                        .limit(take)
                    )
                ).all()
            )
            if not ids:
                break
            result = await db.execute(delete(AutomationRun).where(AutomationRun.id.in_(ids)))
            await db.commit()
            batch_deleted = int(getattr(result, "rowcount", 0) or 0)
            deleted_total += batch_deleted
            if batch_deleted < take:
                break
    return deleted_total


async def purge_finished_scheduler_jobs(
    db: AsyncSession,
    *,
    now: datetime,
    retention_days: int,
    batch_size: int,
    max_per_run: int,
) -> int:
    """Delete succeeded scheduler jobs past the horizon (dead letters stay).

    Succeeded jobs are history once their idempotency key and reminder
    ledger have done their job; failed/dead-letter rows stay for admin
    inspection and explicit requeue. Batched and bounded like every sweep.
    """
    if retention_days <= 0:
        return 0
    _check_bounds(batch_size, max_per_run)
    cutoff = now - timedelta(days=retention_days)
    deleted_total = 0
    while deleted_total < max_per_run:
        take = min(batch_size, max_per_run - deleted_total)
        result = await db.scalars(
            select(SchedulerJob.id)
            .where(SchedulerJob.status == "succeeded", SchedulerJob.finished_at < cutoff)
            .order_by(SchedulerJob.id)
            .limit(take)
        )
        ids = list(result.all())
        if not ids:
            break
        deleted = await db.execute(
            delete(SchedulerJob).where(
                SchedulerJob.id.in_(ids),
                SchedulerJob.status == "succeeded",
                SchedulerJob.finished_at < cutoff,
            )
        )
        await db.commit()
        batch_deleted = int(getattr(deleted, "rowcount", 0) or 0)
        deleted_total += batch_deleted
        if batch_deleted < take:
            break
    return deleted_total
