"""Postgres advisory-lock scheduler: durable jobs, retries and dead letters.

Dispatch has no external worker or cron, so the single-replica lifespan
starts this loop exactly like the retention sweep. Leadership is a
session-level ``pg_try_advisory_lock(0, "SCHD")`` held on a dedicated pooled
connection for as long as the loop runs: a second replica (or a second app
process in one test session) becomes a standby that retries later instead of
double-claiming jobs. Cancellation (lifespan shutdown) releases the lock and
closes the connection before propagating, so shutdown is graceful.

The job table is the durable queue. A tick:

1. reclaims jobs abandoned in ``running`` by a crashed process,
2. scans due-soon/overdue reminders into idempotent reminder jobs,
3. claims up to ``scheduler_batch_size`` runnable jobs with
   ``FOR UPDATE SKIP LOCKED`` and executes each in its own transaction,
4. publishes bounded metrics and the loop's last-tick/leader state.

Failures are retried with exponential backoff until ``max_attempts``, then
parked as ``dead_letter`` for an admin to inspect or requeue.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.events import EventBus, bind_event_bus
from app.metrics import refresh_scheduler_metrics
from app.models import SchedulerJob, utcnow
from app.services.automation_engine import (
    handle_automation_run,
    mark_run_dead_letter,
    scan_automation_triggers,
)
from app.services.email import handle_email_job, scan_email_outbox
from app.services.notification_delivery import (
    handle_digest_job,
    scan_immediate_notifications,
    scan_notification_digests,
)
from app.services.reminders import handle_reminder_job, scan_due_reminders
from app.services.settings import reload_effective_settings
from app.services.web_push import handle_push_job, scan_push_notifications

logger = logging.getLogger("dispatch.scheduler")

#: Advisory-lock namespace: (0, "SCHD"). Setup uses (0, 0), task column
#: moves use (project_id, status_id) with project ids >= 1, and the startup
#: migration lock uses (0, "MIGR") -- see app/db.py.
SCHEDULER_LOCK_KEY_1 = 0
SCHEDULER_LOCK_KEY_2 = 0x53434844  # "SCHD"

#: A running job older than this is considered abandoned by a dead process.
STALE_RUNNING_AFTER = timedelta(minutes=5)

#: A handler owns one job kind inside the scheduler's transaction; the
#: effective settings snapshot is passed along so handlers never re-read env.
JobHandler = Callable[[AsyncSession, SchedulerJob, Settings], Awaitable[None]]


@dataclass(slots=True)
class SchedulerState:
    """Loop state exposed to the admin status endpoint."""

    leader: bool = False
    last_tick_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SchedulerTickResult:
    reminders_enqueued: int = 0
    automations_enqueued: int = 0
    emails_enqueued: int = 0
    digests_enqueued: int = 0
    pushes_enqueued: int = 0
    jobs_claimed: int = 0
    jobs_succeeded: int = 0
    jobs_failed: int = 0
    jobs_dead_lettered: int = 0
    reclaimed: int = 0


#: Kind -> handler. Reminder delivery is E09's kind; E06 adds outbound email
#: and notification digests as ordinary durable jobs instead of a second loop.
JOB_HANDLERS: dict[str, JobHandler] = {
    "task.reminder": handle_reminder_job,
    # Automation runs are ordinary durable jobs: the event collector and the
    # scans only enqueue rows; this handler executes one claimed run.
    "automation.run": handle_automation_run,
    "email.send": handle_email_job,
    "notification.digest": handle_digest_job,
    # Web push rides the same queue: the scan enqueues one job per fresh
    # notification and this handler owns per-device delivery/cleanup.
    "push.send": handle_push_job,
}

#: Kind -> terminal-failure reconciliation. A job that exhausts its attempts
#: must not leave an owning row stuck in an in-progress state; the hook runs
#: inside the dead-letter transaction.
DeadLetterHook = Callable[[AsyncSession, SchedulerJob], Awaitable[None]]
DEAD_LETTER_HOOKS: dict[str, DeadLetterHook] = {
    "automation.run": mark_run_dead_letter,
}

_WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"[:100]


async def acquire_leadership(engine: AsyncEngine) -> AsyncConnection | None:
    """Try to become the scheduler leader; None means another process leads.

    Session advisory locks survive commit, so the implicit transaction is
    committed as soon as the lock is acquired: the connection then sits
    ``idle`` (no snapshot, no ``backend_xmin``) for the life of the loop
    instead of ``idle in transaction`` holding back vacuum database-wide.
    """
    connection = await engine.connect()
    try:
        acquired = await connection.scalar(
            text("SELECT pg_try_advisory_lock(:key1, :key2)"),
            {"key1": SCHEDULER_LOCK_KEY_1, "key2": SCHEDULER_LOCK_KEY_2},
        )
        if not acquired:
            await connection.rollback()
            await connection.close()
            return None
        await connection.commit()
    except BaseException:
        await connection.close()
        raise
    return connection


async def leadership_held(connection: AsyncConnection) -> bool:
    """Whether this backend still owns the scheduler advisory lock.

    A killed backend, server restart or pool invalidation releases the lock
    server-side; probing ``pg_locks`` on the held connection turns that into
    "lost leadership" instead of a phantom leader that keeps ticking while a
    standby can acquire the lock. The probe's transaction is committed so
    the connection stays idle between ticks.
    """
    try:
        held = await connection.scalar(
            text(
                "SELECT EXISTS ("
                " SELECT 1 FROM pg_locks"
                " WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
                " AND classid = :key1 AND objid = :key2 AND objsubid = 2)"
            ),
            {"key1": SCHEDULER_LOCK_KEY_1, "key2": SCHEDULER_LOCK_KEY_2},
        )
        await connection.commit()
        return bool(held)
    except Exception:  # noqa: BLE001 - a broken probe means leadership is gone
        logger.warning("scheduler leadership probe failed; treating lock as lost", exc_info=True)
        return False


async def release_leadership(connection: AsyncConnection) -> None:
    """Unlock and return the leadership connection to the pool."""
    try:
        await connection.execute(
            text("SELECT pg_advisory_unlock(:key1, :key2)"),
            {"key1": SCHEDULER_LOCK_KEY_1, "key2": SCHEDULER_LOCK_KEY_2},
        )
        await connection.commit()
    except Exception:  # noqa: BLE001 - shutdown must close the connection anyway
        logger.debug("scheduler advisory unlock failed", exc_info=True)
    finally:
        await connection.close()


async def reclaim_stale_jobs(db: AsyncSession, *, now: datetime) -> int:
    """Return abandoned ``running`` jobs to the queue (one attempt charged)."""
    result = await db.execute(
        update(SchedulerJob)
        .where(
            SchedulerJob.status == "running",
            SchedulerJob.locked_at.is_not(None),
            SchedulerJob.locked_at < now - STALE_RUNNING_AFTER,
        )
        .values(
            status="pending",
            locked_at=None,
            locked_by=None,
            attempts=SchedulerJob.attempts + 1,
        )
    )
    await db.commit()
    return int(getattr(result, "rowcount", 0) or 0)


async def _claim_job(db: AsyncSession, *, now: datetime) -> SchedulerJob | None:
    return await db.scalar(
        select(SchedulerJob)
        .where(
            SchedulerJob.status.in_(("pending", "failed")),
            SchedulerJob.run_at <= now,
        )
        .order_by(SchedulerJob.run_at, SchedulerJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(300, 5 * (2 ** max(0, attempts - 1))))


async def run_one_job(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime,
    settings: Settings | None = None,
    event_bus: EventBus | None = None,
) -> tuple[str, bool, bool] | None:
    """Claim and execute one job.

    Returns ``(status, succeeded, dead_lettered)`` for the executed job, or
    None when the queue has nothing runnable. The handler and the success mark
    share one transaction, so a retry can never duplicate a handler's writes.
    """
    async with session_factory() as db:
        job = await _claim_job(db, now=now)
        if job is None:
            return None
        job_id = job.id
        job.status = "running"
        job.locked_at = now
        job.locked_by = _WORKER_ID
        await db.commit()

    async with session_factory() as db:
        # Scheduler sessions are plain factory sessions; bind the serving
        # app's bus so post-commit activity (automation actions, reminders)
        # reaches the WebSocket manager and the webhook outbox exactly like a
        # request session does.
        if event_bus is not None:
            bind_event_bus(db.info, event_bus)
        job = await db.get(SchedulerJob, job_id, with_for_update=True)
        if job is None:  # pragma: no cover - claimed rows are not deleted
            return None
        handler = JOB_HANDLERS.get(job.kind)
        resolved = settings if settings is not None else Settings()
        try:
            if handler is None:
                raise RuntimeError(f"unknown scheduler job kind {job.kind!r}")
            await handler(db, job, resolved)
            job.status = "succeeded"
            job.attempts += 1
            job.last_error = None
            job.locked_at = None
            job.locked_by = None
            job.finished_at = utcnow()
            await db.commit()
            return "succeeded", True, False
        except Exception as exc:  # noqa: BLE001 - one bad job must not kill the loop
            await db.rollback()
            job = await db.get(SchedulerJob, job_id, with_for_update=True)
            if job is None:  # pragma: no cover
                return None
            job.attempts += 1
            job.last_error = f"{type(exc).__name__}: {exc}"[:2000]
            job.locked_at = None
            job.locked_by = None
            if job.attempts >= job.max_attempts:
                job.status = "dead_letter"
                job.finished_at = utcnow()
                hook = DEAD_LETTER_HOOKS.get(job.kind)
                if hook is not None:
                    try:
                        await hook(db, job)
                    except Exception:  # noqa: BLE001 - reconciliation must not mask the dead letter
                        logger.exception("dead-letter reconciliation failed for job %s", job.id)
                outcome = ("dead_letter", False, True)
            else:
                job.status = "failed"
                job.run_at = utcnow() + _backoff(job.attempts)
                outcome = ("failed", False, False)
            await db.commit()
            logger.warning(
                "scheduler job %s (%s) failed attempt %s/%s: %s",
                job.id,
                job.kind,
                job.attempts,
                job.max_attempts,
                job.last_error,
            )
            return outcome


async def job_counts(db: AsyncSession) -> dict[str, int]:
    """Job counts per status (bounded label set)."""
    rows = await db.execute(select(SchedulerJob.status, func.count()).group_by(SchedulerJob.status))
    return {str(status): int(count) for status, count in rows.all()}


async def run_scheduler_tick(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    now: datetime | None = None,
    state: SchedulerState | None = None,
    event_bus: EventBus | None = None,
) -> SchedulerTickResult:
    """One bounded scheduler pass (safe to call from tests)."""
    moment = now if now is not None else utcnow()
    reminders = automations = emails = digests = pushes = 0
    reclaimed = 0
    claimed = succeeded = failed = dead = 0
    async with session_factory() as db:
        reclaimed = await reclaim_stale_jobs(db, now=moment)
        reminders = await scan_due_reminders(db, settings, now=moment)
        # Automation time triggers (scheduled interval, due soon, overdue)
        # ride the same tick and enqueue automation.run jobs idempotently.
        automations = await scan_automation_triggers(db, settings, now=moment)
        # E06 producers ride the same tick: enqueue outbound email and due
        # digests as ordinary jobs so retries/dead letters stay in one place.
        emails = await scan_email_outbox(db, settings, now=moment)
        digests = await scan_notification_digests(db, settings, now=moment)
        immediate = await scan_immediate_notifications(db, settings, now=moment)
        emails += immediate
        # Web push is best effort and off unless VAPID keys are configured.
        pushes = await scan_push_notifications(db, settings, now=moment)
    for _ in range(settings.scheduler_batch_size):
        outcome = await run_one_job(
            session_factory, now=moment, settings=settings, event_bus=event_bus
        )
        if outcome is None:
            break
        status, ok, is_dead = outcome
        claimed += 1
        succeeded += 1 if ok else 0
        failed += 0 if ok or is_dead else 1
        dead += 1 if is_dead else 0
        logger.debug("scheduler job outcome %s", status)

    async with session_factory() as db:
        counts = await job_counts(db)
    if state is not None:
        state.last_tick_at = moment
    refresh_scheduler_metrics(
        counts=counts,
        last_tick=moment,
        leader=bool(state.leader) if state is not None else False,
    )
    return SchedulerTickResult(
        reminders_enqueued=reminders,
        automations_enqueued=automations,
        emails_enqueued=emails,
        digests_enqueued=digests,
        pushes_enqueued=pushes,
        jobs_claimed=claimed,
        jobs_succeeded=succeeded,
        jobs_failed=failed,
        jobs_dead_lettered=dead,
        reclaimed=reclaimed,
    )


async def scheduler_loop(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    state: SchedulerState,
    *,
    event_bus: EventBus | None = None,
) -> None:
    """Lead while the advisory lock can be held; tick until cancelled.

    A standby process retries leadership on the same interval. Cancellation
    during a tick or sleep releases the lock in ``finally`` and re-raises so
    the lifespan's ``await task`` completes promptly.
    """
    while True:
        settings = await _refresh_runtime_settings(session_factory, settings)
        interval = settings.scheduler_interval_seconds
        try:
            connection = await acquire_leadership(engine)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a standby retries; the host keeps serving
            logger.exception("scheduler leadership acquire failed; retrying next interval")
            await asyncio.sleep(interval)
            continue
        if connection is None:
            state.leader = False
            logger.debug("scheduler standby: leadership held elsewhere")
            await asyncio.sleep(interval)
            continue
        state.leader = True
        logger.info("scheduler leadership acquired")
        try:
            while True:
                if not await leadership_held(connection):
                    logger.warning("scheduler leadership lost; reacquiring")
                    break
                # Runtime settings (SMTP, intervals, batch size) are UI-owned:
                # refresh every tick, not just on leadership acquisition, so an
                # admin change applies on the next pass without a restart.
                settings = await _refresh_runtime_settings(session_factory, settings)
                interval = settings.scheduler_interval_seconds
                try:
                    await run_scheduler_tick(
                        session_factory, settings, state=state, event_bus=event_bus
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - a tick failure must not kill the host
                    logger.exception("scheduler tick failed; retrying next interval")
                await asyncio.sleep(interval)
        finally:
            state.leader = False
            await release_leadership(connection)
            logger.info("scheduler leadership released")


async def _refresh_runtime_settings(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings
) -> Settings:
    """Reload the effective settings snapshot, keeping the last good one."""
    try:
        return await reload_effective_settings(session_factory, settings)
    except Exception:  # noqa: BLE001 - a settings read failure must not stop ticks
        logger.exception("scheduler settings reload failed; using last snapshot")
        return settings


def start_scheduler_task(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    state: SchedulerState,
    *,
    event_bus: EventBus | None = None,
) -> asyncio.Task[None] | None:
    """Start the scheduler loop unless disabled by runtime settings."""
    if not settings.scheduler_enabled:
        logger.info("scheduler disabled by settings; loop not started")
        return None
    return asyncio.create_task(
        scheduler_loop(engine, session_factory, settings, state, event_bus=event_bus),
        name="scheduler",
    )
