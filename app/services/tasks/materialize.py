"""Next-occurrence materialisation for recurring tasks.

Called by the task mutation paths inside the completion transaction, after
the status transition was applied by the single owner
(``app.services.task_status``). The source task row is already locked and
version-checked by the caller; this module additionally locks the recurrence
rule, writes the successor, moves the rule to it and appends the occurrence
ledger row. The ledger's unique ``(recurrence_id, source_task_id)``
constraint plus the rule row lock are what make generation exactly-once even
if a task is reopened and completed again.

The successor resets to the project's default status (a fresh occurrence,
not a done copy), keeps the series' creator/assignee/description/priority,
shifts the due date to the computed next occurrence and shifts the start date
by the same day delta. Activity is recorded with a NULL actor (a system
action) so the derived inbox surfaces it to the assignee/watchers.
"""

from __future__ import annotations

import copy
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import json_value
from app.models import (
    ActivityEvent as ActivityEventRow,
)
from app.models import (
    Project,
    Task,
    TaskRecurrence,
    TaskRecurrenceOccurrence,
    TaskRelation,
    TaskStatus,
    User,
    utcnow,
)
from app.schemas.recurrence import RecurrenceInput
from app.services.recurrence import spec_from_input
from app.services.recurrence_rules import (
    OCCURRENCE_TIME,
    RecurrenceSpec,
    next_occurrence_date,
    spec_from_payload,
)
from app.services.task_status import stamp_initial_completed_at
from app.services.tasks.activity import _record, publish_activity_row
from app.services.tasks.assignees import _copy_task_assignees
from app.services.tasks.dependencies import _record_unblocked
from app.services.tasks.positions import (
    _allocate_task_number,
    _column_locks,
    _compute_position_key,
)


def _spec(rule: TaskRecurrence) -> RecurrenceSpec:
    return spec_from_payload(
        {
            "freq": rule.freq,
            "interval": rule.interval,
            "weekdays": rule.weekdays or (),
            "month_days": rule.month_days or (),
            "until_date": rule.until_date,
            "timezone": rule.timezone,
        }
    )


async def _default_status(db: AsyncSession, project_id: int) -> TaskStatus | None:
    """The status a fresh occurrence starts in.

    Prefers the project default, but never a done status: a project whose
    only/default status is done would otherwise create an already-completed
    successor that can never recur again. Falls back to the first non-done
    status, then to any status.
    """
    statuses = list(
        (
            await db.scalars(
                select(TaskStatus)
                .where(TaskStatus.project_id == project_id)
                .order_by(TaskStatus.is_default.desc(), TaskStatus.position_key, TaskStatus.id)
            )
        ).all()
    )
    for status in statuses:
        if status.is_default and status.category != "done":
            return status
    for status in statuses:
        if status.category != "done":
            return status
    return statuses[0] if statuses else None


async def materialize_next_occurrence(
    db: AsyncSession, user: User, task: Task
) -> ActivityEventRow | None:
    """Create the successor for a just-completed recurring task, once.

    Returns the successor's ``task.created`` activity row so the caller can
    publish it after commit, or None when the task has no active rule, the
    rule already generated this source's successor, or UNTIL has passed.
    """
    rule = await db.scalar(
        select(TaskRecurrence)
        .where(TaskRecurrence.task_id == task.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if rule is None or not rule.is_active:
        return None

    already = await db.scalar(
        select(TaskRecurrenceOccurrence.id).where(
            TaskRecurrenceOccurrence.recurrence_id == rule.id,
            TaskRecurrenceOccurrence.source_task_id == task.id,
        )
    )
    if already is not None:
        return None

    spec = _spec(rule)
    zone = spec.zone()
    anchor_day = task.due_date
    if anchor_day is None:
        anchor_day = (task.completed_at or utcnow()).astimezone(zone).date()
    anchor_instant = datetime.combine(anchor_day, OCCURRENCE_TIME, tzinfo=zone)
    after = max(utcnow(), anchor_instant)
    next_day = next_occurrence_date(spec, anchor_day, after)
    if next_day is None:
        rule.is_active = False
        rule.version += 1
        return None

    status = await _default_status(db, task.project_id)
    if status is None:  # pragma: no cover - project invariant keeps one status
        return None

    await _column_locks(db, task.project_id, [status.id])
    number = await _allocate_task_number(db, task.project_id)
    position_key = await _compute_position_key(
        db, project_id=task.project_id, status_id=status.id, after=None, before=None
    )

    start_date = task.start_date
    if start_date is not None and task.due_date is not None:
        start_date = start_date + (next_day - task.due_date)

    successor = Task(
        project_id=task.project_id,
        workspace_id=task.workspace_id,
        board_id=task.board_id,
        status_id=status.id,
        parent_task_id=task.parent_task_id,
        task_number=number,
        title=task.title,
        description_json=copy.deepcopy(task.description_json),
        description_text=task.description_text,
        priority=task.priority,
        assignee_id=task.assignee_id,
        creator_id=task.creator_id,
        due_date=next_day,
        start_date=start_date,
        estimate=task.estimate,
        reminder_lead_minutes=task.reminder_lead_minutes,
        position_key=position_key,
        version=1,
        custom_fields=copy.deepcopy(task.custom_fields),
        is_milestone=task.is_milestone,
    )
    stamp_initial_completed_at(successor, status)
    db.add(successor)
    await db.flush()
    # The successor keeps the series' full assignee set (and primary marker),
    # not just the legacy assignee_id column.
    await _copy_task_assignees(db, task.id, successor.id)

    occurrence_at = datetime.combine(next_day, OCCURRENCE_TIME, tzinfo=zone)
    db.add(
        TaskRecurrenceOccurrence(
            recurrence_id=rule.id,
            source_task_id=task.id,
            generated_task_id=successor.id,
            occurrence_at=occurrence_at,
        )
    )
    rule.task_id = successor.id
    rule.last_generated_task_id = successor.id
    rule.version += 1
    await db.flush()

    return await _record(
        db,
        successor,
        actor_id=None,
        verb="task.created",
        changes={
            "recurrence_of": task.id,
            "occurrence_at": json_value(occurrence_at),
            "generated_by_id": user.id,
        },
    )


async def _attach_recurrence(
    db: AsyncSession,
    task: Task,
    project: Project,
    user: User,
    payload: RecurrenceInput | None,
) -> None:
    """Create the series rule for a freshly flushed task (no-op without one)."""
    if payload is None:
        return
    spec = spec_from_input(payload)
    db.add(
        TaskRecurrence(
            project_id=project.id,
            task_id=task.id,
            created_by_id=user.id,
            freq=spec.freq,
            interval=spec.interval,
            weekdays=list(spec.weekdays) or None,
            month_days=list(spec.month_days) or None,
            until_date=spec.until_date,
            timezone=spec.timezone,
            is_active=True,
            version=1,
        )
    )
    await db.flush()


async def _complete_task_recurrence(
    db: AsyncSession,
    user: User,
    task: Task,
    current_status: TaskStatus,
    target_status: TaskStatus,
) -> list[ActivityEventRow]:
    """Rows to publish when a transition just completed a recurring task."""
    if current_status.category == "done" or target_status.category != "done":
        return []
    row = await materialize_next_occurrence(db, user, task)
    return [] if row is None else [row]


async def _finish_task_write(
    db: AsyncSession,
    user: User,
    task: Task,
    current_status: TaskStatus,
    target_status: TaskStatus,
    *,
    changes: dict[str, object] | None = None,
    verb: str = "task.field_changed",
    row: ActivityEventRow | None = None,
    extra_rows: list[ActivityEventRow] | None = None,
) -> None:
    """Record (when needed), materialise recurrence, commit, then publish.

    Keeps the completion hook in one place so each mutation site stays a
    single call and can never publish before commit (the bus contract).
    """
    if row is None and changes:
        task.version += 1
        row = await _record(db, task, actor_id=user.id, verb=verb, changes=changes)
    publish_rows = list(extra_rows or [])
    publish_rows.extend(
        await _complete_task_recurrence(
            db, user, task, current_status=current_status, target_status=target_status
        )
    )
    await db.commit()
    if row is not None:
        await publish_activity_row(db, row)
    for extra in publish_rows:
        await publish_activity_row(db, extra)


async def _materialize_status_recurrences(
    db: AsyncSession, user: User, *, status_id: int
) -> list[ActivityEventRow]:
    """Generate successors for recurring tasks bulk-completed in one column.

    A status category rewrite stamps ``completed_at`` for every live task in
    the column without per-task transitions; this replays the same completion
    hook for the recurring ones. The rule row lock and the occurrence ledger
    keep it exactly-once even if the category is toggled to done again later.
    Rows are returned for post-commit publishing by the caller.
    """
    tasks = list(
        (
            await db.scalars(
                select(Task)
                .join(TaskRecurrence, TaskRecurrence.task_id == Task.id)
                .where(Task.status_id == status_id, Task.deleted_at.is_(None))
                .order_by(Task.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    rows: list[ActivityEventRow] = []
    for task in tasks:
        row = await materialize_next_occurrence(db, user, task)
        if row is not None:
            rows.append(row)

    # Every task in the recategorised column just completed, recurring or not:
    # one unblock notice per blocked task even when several blockers completed.
    notified: set[int] = set()
    blocker_ids = (
        await db.scalars(
            select(Task.id)
            .where(Task.status_id == status_id, Task.deleted_at.is_(None))
            .order_by(Task.id)
        )
    ).all()
    for blocker_id in blocker_ids:
        blocked_ids = (
            await db.scalars(
                select(TaskRelation.related_task_id)
                .where(
                    TaskRelation.task_id == int(blocker_id),
                    TaskRelation.relation == "blocks",
                )
                .order_by(TaskRelation.related_task_id)
            )
        ).all()
        for blocked_id in blocked_ids:
            blocked_id = int(blocked_id)
            if blocked_id in notified:
                continue
            blocked = await db.get(Task, blocked_id)
            if blocked is None or blocked.deleted_at is not None:
                continue
            unblocked = await _record_unblocked(db, blocked, actor_id=user.id)
            if unblocked is not None:
                notified.add(blocked_id)
                rows.append(unblocked)
    return rows
