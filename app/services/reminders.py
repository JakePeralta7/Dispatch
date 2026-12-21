"""Due-soon and overdue reminder jobs feeding the existing inbox.

Reminders are ordinary ``scheduler_job`` rows: a scan enqueues one
idempotent job per (task, kind, due date) and the worker turns a job into an
``activity_event`` with a NULL actor -- exactly the shape the derived inbox
already surfaces to the task's assignee, creator and watchers. No new
notification store is introduced; email delivery is E06's transport work.

Exactly-once delivery: the ``task_reminder`` ledger has a unique
(task, kind, due date) constraint and is written in the same transaction as
the activity row and the job's success mark, so a retried job inserts
nothing new. The job's unique idempotency key keeps the scan from enqueueing
a second delivery for the same day even if it runs every tick.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.config import Settings
from app.models import (
    Project,
    SchedulerJob,
    Task,
    TaskReminder,
    TaskStatus,
    Workspace,
    utcnow,
)
from app.services.notifications import notify_task_event, task_key
from app.vocabularies import ReminderKind

#: Upper bound of reminder jobs one scan may enqueue.
SCAN_LIMIT = 500

#: Per-task override ceiling (7 days), mirrored by the Task CHECK.
MAX_LEAD_MINUTES = 10080


def reminder_window_days(lead_minutes: int) -> int:
    """Whole local days a due-soon lead covers (0 disables due-soon)."""
    if lead_minutes <= 0:
        return 0
    return max(1, math.ceil(lead_minutes / 1440))


def reminder_kinds(
    *,
    due_date: date,
    today: date,
    lead_minutes: int,
    overdue_enabled: bool,
) -> list[ReminderKind]:
    """Kinds due for one task at one local date (pure, order-stable)."""
    kinds: list[ReminderKind] = []
    window = reminder_window_days(lead_minutes)
    if window and today <= due_date <= today + timedelta(days=window):
        kinds.append("due_soon")
    if overdue_enabled and due_date < today:
        kinds.append("overdue")
    return kinds


def _idempotency_key(kind: str, task_id: int, due_date: date) -> str:
    return f"task.reminder:{kind}:{task_id}:{due_date.isoformat()}"


def _already_notified(kind: str):
    """Correlated EXISTS for an enqueued job or a delivered ledger row.

    The scheduler job's unique idempotency key is the durable "enqueued"
    marker; the reminder ledger is the durable "delivered" marker (kept even
    if job history is ever pruned). Matching either excludes the task from
    future scans for that kind and due date, so the bounded scan always makes
    progress instead of re-reading the same oldest rows forever.
    """
    key = func.concat(
        f"task.reminder:{kind}:",
        Task.id,
        ":",
        func.to_char(Task.due_date, "YYYY-MM-DD"),
    )
    queued = exists(select(1).where(SchedulerJob.idempotency_key == key))
    delivered = exists(
        select(1).where(
            TaskReminder.task_id == Task.id,
            TaskReminder.kind == kind,
            TaskReminder.due_date == Task.due_date,
        )
    )
    return or_(queued, delivered)


async def scan_due_reminders(
    db: AsyncSession, settings: Settings, *, now: datetime | None = None, limit: int = SCAN_LIMIT
) -> int:
    """Enqueue idempotent reminder jobs for tasks inside the reminder window.

    Returns the number of newly inserted jobs. The query only returns rows
    that can still produce a reminder (kind window matches and neither a job
    nor a ledger row exists), so the bound is a page size, not a starvation
    cap: successive scans advance to later tasks. Tasks in deleted projects or
    workspaces and completed tasks are never scanned.
    """
    moment = now if now is not None else utcnow()
    zone = ZoneInfo(settings.reminder_timezone)
    today = moment.astimezone(zone).date()
    window = max(1, reminder_window_days(settings.reminder_due_soon_minutes), 7)
    horizon = today + timedelta(days=window)
    lead_expr = func.coalesce(Task.reminder_lead_minutes, settings.reminder_due_soon_minutes)
    due_soon_possible = and_(
        lead_expr > 0,
        Task.due_date >= today,
        Task.due_date - today <= func.ceil(lead_expr / 1440.0),
    )
    candidates = [and_(due_soon_possible, ~_already_notified("due_soon"))]
    if settings.reminder_overdue_enabled:
        candidates.append(and_(Task.due_date < today, ~_already_notified("overdue")))
    rows = (
        await db.execute(
            select(Task.id, Task.due_date, Task.reminder_lead_minutes)
            .join(TaskStatus, TaskStatus.id == Task.status_id)
            .join(Project, Project.id == Task.project_id)
            .join(Workspace, Workspace.id == Project.workspace_id)
            .where(
                Task.due_date.is_not(None),
                Task.due_date <= horizon,
                Task.deleted_at.is_(None),
                Task.completed_at.is_(None),
                TaskStatus.category != "done",
                Project.deleted_at.is_(None),
                Workspace.deleted_at.is_(None),
                or_(*candidates),
            )
            .order_by(Task.due_date, Task.id)
            .limit(limit)
        )
    ).all()
    inserted = 0
    for task_id, due_date, override in rows:
        if due_date is None:  # pragma: no cover - filtered above
            continue
        lead = settings.reminder_due_soon_minutes if override is None else int(override)
        lead = min(max(0, lead), MAX_LEAD_MINUTES)
        kinds = reminder_kinds(
            due_date=due_date,
            today=today,
            lead_minutes=lead,
            overdue_enabled=settings.reminder_overdue_enabled,
        )
        for kind in kinds:
            result = await db.execute(
                pg_insert(SchedulerJob)
                .values(
                    kind="task.reminder",
                    status="pending",
                    run_at=moment,
                    payload={
                        "task_id": task_id,
                        "kind": kind,
                        "due_date": due_date.isoformat(),
                    },
                    idempotency_key=_idempotency_key(kind, task_id, due_date),
                    attempts=0,
                    max_attempts=settings.scheduler_max_attempts,
                )
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
            )
            inserted += int(getattr(result, "rowcount", 0) or 0)
    await db.commit()
    return inserted


async def handle_reminder_job(
    db: AsyncSession, job: SchedulerJob, settings: Settings | None = None
) -> None:
    """Deliver one reminder as a system activity row, guarded by its ledger.

    The task may have been deleted, completed or rescheduled since the job
    was enqueued: then nothing is delivered (the job still succeeds). A
    duplicate ledger hit is also a success -- the reminder already exists.
    """
    payload = dict(job.payload or {})
    raw_task_id = payload["task_id"]
    task_id = raw_task_id if isinstance(raw_task_id, int) else int(str(raw_task_id))
    kind = str(payload["kind"])
    due_date = date.fromisoformat(str(payload["due_date"]))

    task = await db.get(Task, task_id)
    if task is None or task.deleted_at is not None:
        return
    status = await db.get(TaskStatus, task.status_id)
    if (
        status is None
        or status.category == "done"
        or task.completed_at is not None
        or task.due_date != due_date
    ):
        return

    reminder_id = await db.scalar(
        pg_insert(TaskReminder)
        .values(task_id=task.id, kind=kind, due_date=due_date)
        .on_conflict_do_nothing(index_elements=["task_id", "kind", "due_date"])
        .returning(TaskReminder.id)
    )
    if reminder_id is None:
        return
    activity = await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=None,
        verb=f"task.{kind}",
        changes={"due_date": due_date.isoformat()},
    )
    reminder = await db.get(TaskReminder, reminder_id)
    if reminder is not None:
        reminder.activity_id = activity.id
    project = await db.get(Project, task.project_id)
    if project is not None:
        # The durable notification feeds email/digests; the derived inbox
        # keeps surfacing the same activity row, unchanged.
        key = task_key(project, task)
        title = (
            f"{key} is due {due_date.isoformat()}"
            if kind == "due_soon"
            else f"{key} was due {due_date.isoformat()}"
        )
        await notify_task_event(
            db,
            task=task,
            project=project,
            actor=None,
            type=kind,
            title=title,
            body=task.title,
            activity_id=activity.id,
            payload={"due_date": due_date.isoformat()},
        )
