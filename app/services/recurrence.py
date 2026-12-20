"""Recurrence rule CRUD for one task (the series' current occurrence).

The rule is a sub-resource of the task: every mutation resolves the task
through the project-scoped 404/403 gate, locks the task row, checks the
task's optimistic ``version`` and bumps it (with an activity row) so the
change participates in the same concurrency contract as other task writes.
Completion-time generation lives in ``app.services.tasks.materialize``.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import not_found, validation_error
from app.models import TaskRecurrence, User
from app.schemas.recurrence import (
    RecurrenceFrequency,
    RecurrenceInput,
    RecurrenceRead,
    RecurrenceUpsert,
)
from app.services.recurrence_rules import RecurrenceSpec, render_rrule, spec_from_payload
from app.services.tasks.activity import _record, publish_activity_row
from app.services.tasks.core import (
    _check_version,
    _lock_task,
    _recheck_live,
    _require_role,
    resolve_task,
)


def recurrence_spec(rule: TaskRecurrence) -> RecurrenceSpec:
    return RecurrenceSpec(
        freq=str(rule.freq),
        interval=int(rule.interval),
        weekdays=tuple(int(day) for day in rule.weekdays or ()),
        month_days=tuple(int(day) for day in rule.month_days or ()),
        until_date=rule.until_date,
        timezone=rule.timezone,
    )


def recurrence_read(rule: TaskRecurrence) -> RecurrenceRead:
    """Safe read model: structured parts plus the canonical RRULE text."""
    return RecurrenceRead(
        id=rule.id,
        task_id=rule.task_id,
        project_id=rule.project_id,
        freq=cast_frequency(rule.freq),
        interval=rule.interval,
        weekdays=[int(day) for day in rule.weekdays or ()],
        month_days=[int(day) for day in rule.month_days or ()],
        until_date=rule.until_date,
        timezone=rule.timezone,
        is_active=rule.is_active,
        rrule=render_rrule(recurrence_spec(rule)),
        version=rule.version,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


def cast_frequency(value: str) -> RecurrenceFrequency:
    """The stored string as its Literal type (DB CHECK guarantees the value)."""
    return value  # type: ignore[return-value]


def spec_from_input(payload: RecurrenceInput) -> RecurrenceSpec:
    """Validate an API payload into a spec, mapping failures to a 422."""
    try:
        return spec_from_payload(payload.model_dump(exclude_none=True))
    except ValueError as exc:
        field = "rrule" if payload.rrule else "recurrence"
        raise validation_error(
            "invalid_recurrence",
            "That recurrence rule is invalid.",
            field,
            str(exc),
        ) from None


async def get_recurrence(db: AsyncSession, user: User, task_id: int) -> RecurrenceRead:
    """The task's recurrence rule (viewer+); 404 when it has none."""
    task, _project, _role = await resolve_task(db, user, task_id)
    rule = await db.scalar(select(TaskRecurrence).where(TaskRecurrence.task_id == task.id))
    if rule is None:
        raise not_found("Recurrence")
    return recurrence_read(rule)


async def upsert_recurrence(
    db: AsyncSession, user: User, task_id: int, payload: RecurrenceUpsert
) -> RecurrenceRead:
    """Create or replace the task's rule (member+), version-checked."""
    task, _project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    _check_version(task, payload.version)
    spec = spec_from_input(payload)

    rule = await db.scalar(
        select(TaskRecurrence)
        .where(TaskRecurrence.task_id == task.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if rule is None:
        rule = TaskRecurrence(
            project_id=task.project_id,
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
        db.add(rule)
    else:
        rule.freq = spec.freq
        rule.interval = spec.interval
        rule.weekdays = list(spec.weekdays) or None
        rule.month_days = list(spec.month_days) or None
        rule.until_date = spec.until_date
        rule.timezone = spec.timezone
        rule.is_active = True
        rule.version += 1

    task.version += 1
    row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.recurrence_changed",
        changes={"recurrence": render_rrule(spec)},
    )
    await db.flush()
    await db.commit()
    await publish_activity_row(db, row)
    return recurrence_read(rule)


async def delete_recurrence(db: AsyncSession, user: User, task_id: int, *, version: int) -> None:
    """Remove the task's rule (member+), version-checked; 404 when absent."""
    task, _project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    _check_version(task, version)
    rule = await db.scalar(
        select(TaskRecurrence).where(TaskRecurrence.task_id == task.id).with_for_update()
    )
    if rule is None:
        raise not_found("Recurrence")
    await db.delete(rule)
    task.version += 1
    row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.recurrence_removed",
        changes=None,
    )
    await db.commit()
    await publish_activity_row(db, row)
