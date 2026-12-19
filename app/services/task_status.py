"""Single owner of task status transitions and completion stamps.

``Task.completed_at`` mirrors the category of the task's status: it is
stamped when a task enters a ``done`` status, kept while it moves between
done statuses, and cleared when it leaves done. Every writer -- task
create/duplicate, the PATCH and drag endpoints, and a status category
change that rewrites a whole column -- goes through this module so those
rules cannot drift apart.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Task, TaskStatus, utcnow


def completed_at_for_transition(
    old_category: str | None, new_category: str, current: datetime | None
) -> datetime | None:
    """The stamp after moving from *old_category* to *new_category*."""
    if new_category == "done" and old_category != "done":
        return utcnow()
    if new_category != "done" and old_category == "done":
        return None
    return current


def stamp_initial_completed_at(
    task: Task, status: TaskStatus, *, current: datetime | None = None
) -> None:
    """Stamp a brand-new row (create/duplicate) from its status category.

    *current* carries an existing stamp over on duplicate: a done copy
    keeps the source completion time instead of restarting the clock.
    """
    if status.category != "done":
        task.completed_at = None
    else:
        task.completed_at = current if current is not None else utcnow()


def apply_status_transition(
    task: Task,
    current: TaskStatus,
    target: TaskStatus,
    *,
    new_position: str | None = None,
) -> None:
    """Move *task* to *target*, keeping completion and position in sync."""
    task.completed_at = completed_at_for_transition(
        current.category, target.category, task.completed_at
    )
    task.status_id = target.id
    if new_position is not None:
        task.position_key = new_position


async def sync_category_completed_at(
    db: AsyncSession,
    *,
    status_id: int,
    previous_category: str,
    new_category: str,
) -> None:
    """Rewrite the column's stamps when a status changes category.

    Live tasks in the status enter done (stamp only the unstamped) or
    leave it (clear every stamp). Soft-deleted tasks are left alone: they
    keep their history until restored.
    """
    if new_category == previous_category:
        return
    if new_category == "done":
        await db.execute(
            update(Task)
            .where(
                Task.status_id == status_id,
                Task.deleted_at.is_(None),
                Task.completed_at.is_(None),
            )
            .values(completed_at=utcnow())
            .execution_options(synchronize_session=False)
        )
    elif previous_category == "done":
        await db.execute(
            update(Task)
            .where(
                Task.status_id == status_id,
                Task.deleted_at.is_(None),
                Task.completed_at.is_not(None),
            )
            .values(completed_at=None)
            .execution_options(synchronize_session=False)
        )
