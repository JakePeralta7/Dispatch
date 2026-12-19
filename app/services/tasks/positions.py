"""Fractional ordering: per-column advisory locks, neighbour validation,
position-key computation and task-number allocation.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import validation_error
from app.models import (
    ProjectTaskSequence,
    Task,
    utcnow,
)
from app.ordering import key_between
from app.services.tasks.core import (
    _parent_deleted,
    not_orphan_condition,
)


async def _column_locks(db: AsyncSession, project_id: int, status_ids: Iterable[int]) -> None:
    """Serialise position computation per (project, status) column.

    ``pg_advisory_xact_lock`` holds until commit/rollback. Multiple locks
    are taken in ascending status_id order so cross-column moves cannot
    deadlock each other. Callers must take these BEFORE reading neighbours
    or the pool, then re-read those rows fresh (populate_existing below).
    """
    for status_id in sorted(set(status_ids)):
        await db.execute(
            text("SELECT pg_advisory_xact_lock(:project_id, :status_id)"),
            {"project_id": project_id, "status_id": status_id},
        )


async def _pool_tasks(
    db: AsyncSession, project_id: int, status_id: int, exclude_id: int | None = None
) -> list[Task]:
    stmt = (
        select(Task)
        .where(
            Task.project_id == project_id,
            Task.status_id == status_id,
            Task.deleted_at.is_(None),
            not_orphan_condition(),
        )
        .order_by(Task.position_key, Task.id)
    )
    if exclude_id is not None:
        stmt = stmt.where(Task.id != exclude_id)
    # populate_existing: pool rows already in the identity map (e.g. a
    # neighbour resolved before a lock wait) must refresh to row state as
    # of this read, or a concurrent move yields a stale candidate key.
    stmt = stmt.execution_options(populate_existing=True)
    return list((await db.scalars(stmt)).all())


async def _neighbour(
    db: AsyncSession,
    *,
    neighbour_id: int,
    field: str,
    project_id: int,
    target_status_id: int,
    require_top_level: bool,
    moving_task_id: int | None,
) -> Task:
    task = await db.scalar(
        select(Task).where(Task.id == neighbour_id).execution_options(populate_existing=True)
    )
    invalid = (
        task is None
        or task.project_id != project_id
        or task.status_id != target_status_id
        or task.deleted_at is not None
        or (moving_task_id is not None and task.id == moving_task_id)
        or (require_top_level and task.parent_task_id is not None)
    )
    if not invalid and task is not None and await _parent_deleted(db, task):
        invalid = True
    if invalid or task is None:
        raise validation_error(
            "invalid_position",
            "The position neighbours are invalid.",
            field,
            "Neighbours must be live tasks in the target status of this project.",
        )
    return task


async def _neighbours(
    db: AsyncSession,
    *,
    project_id: int,
    target_status_id: int,
    after_id: int | None,
    before_id: int | None,
    require_top_level: bool,
    moving_task_id: int | None,
) -> tuple[Task | None, Task | None]:
    after = before = None
    if after_id is not None:
        after = await _neighbour(
            db,
            neighbour_id=after_id,
            field="after_task_id",
            project_id=project_id,
            target_status_id=target_status_id,
            require_top_level=require_top_level,
            moving_task_id=moving_task_id,
        )
    if before_id is not None:
        before = await _neighbour(
            db,
            neighbour_id=before_id,
            field="before_task_id",
            project_id=project_id,
            target_status_id=target_status_id,
            require_top_level=require_top_level,
            moving_task_id=moving_task_id,
        )
    if after is not None and before is not None and not after.position_key < before.position_key:
        raise validation_error(
            "invalid_position",
            "The position neighbours are in the wrong order.",
            "position",
            "after_task_id must currently sit before before_task_id.",
        )
    return after, before


async def _compute_position_key(
    db: AsyncSession,
    *,
    project_id: int,
    status_id: int,
    after: Task | None,
    before: Task | None,
    exclude_id: int | None = None,
) -> str:
    pool = await _pool_tasks(db, project_id, status_id, exclude_id)
    pool_keys = {task.position_key for task in pool}
    try:
        bound: str | None
        if after is not None and before is not None:
            candidate = key_between(after.position_key, before.position_key)
            bound = before.position_key
        elif after is not None:
            following = next(
                (task for task in pool if task.position_key > after.position_key), None
            )
            bound = following.position_key if following is not None else None
            candidate = key_between(after.position_key, bound)
        elif before is not None:
            previous = None
            for task in pool:
                if task.position_key < before.position_key:
                    previous = task
            bound = before.position_key
            candidate = key_between(previous.position_key if previous else None, bound)
        else:
            bound = None
            candidate = key_between(pool[-1].position_key if pool else None, None)
        # The candidate strictly increases towards ``bound`` each step and
        # the pool is finite, so this terminates with a free key.
        while candidate in pool_keys:
            candidate = key_between(candidate, bound)
    except ValueError:
        raise validation_error(
            "invalid_position",
            "There is no room to place the task there.",
            "position",
            "Ask for a refresh and try again.",
        ) from None
    return candidate


async def _allocate_task_number(db: AsyncSession, project_id: int) -> int:
    sequence = await db.scalar(
        select(ProjectTaskSequence)
        .where(ProjectTaskSequence.project_id == project_id)
        .with_for_update()
    )
    if sequence is None:
        sequence = ProjectTaskSequence(project_id=project_id, next_number=2)
        db.add(sequence)
        await db.flush()
        return 1
    number = sequence.next_number
    sequence.next_number = number + 1
    return number


def _completed_at(
    old_category: str | None, new_category: str, current: datetime | None
) -> datetime | None:
    if new_category == "done" and old_category != "done":
        return utcnow()
    if new_category != "done" and old_category == "done":
        return None
    return current
