"""Small batched aggregate helpers used by task reads and time endpoints."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TimeEntry


async def task_time_totals(db: AsyncSession, task_ids: Iterable[int]) -> dict[int, int]:
    """Completed tracked seconds per task id (one grouped query)."""
    ids = list(dict.fromkeys(task_ids))
    if not ids:
        return {}
    rows = await db.execute(
        select(TimeEntry.task_id, func.coalesce(func.sum(TimeEntry.duration_seconds), 0))
        .where(
            TimeEntry.task_id.in_(ids),
            TimeEntry.duration_seconds.is_not(None),
        )
        .group_by(TimeEntry.task_id)
    )
    return {int(task_id): int(total) for task_id, total in rows.all()}
