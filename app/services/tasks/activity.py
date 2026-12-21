"""Activity recording, the post-commit event seam, and the activity read pages."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.activity import record_activity
from app.events import AUTOMATION_DEPTH_KEY, ActivityEvent, session_event_bus
from app.models import ActivityEvent as ActivityEventRow
from app.models import (
    Task,
    User,
)
from app.schemas.common import Items
from app.schemas.tasks import (
    ActivityRead,
    activity_read,
)
from app.services.authz import (
    require_project_role,
)
from app.services.pagination import MAX_PAGE_SIZE
from app.services.tasks.core import resolve_task


async def _record(
    db: AsyncSession,
    task: Task,
    *,
    actor_id: int | None,
    verb: str,
    changes: dict[str, object] | None,
) -> ActivityEventRow:
    return await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=actor_id,
        verb=verb,
        changes=changes,
    )


async def publish_activity_row(db: AsyncSession, row: ActivityEventRow) -> None:
    """Publish one committed activity row on the session's injected bus."""
    await session_event_bus(db.info).publish_activity(
        ActivityEvent(
            activity_id=row.id,
            verb=row.verb,
            workspace_id=row.workspace_id,
            project_id=row.project_id,
            task_id=row.task_id,
            changes=row.changes,
            automation_depth=int(db.info.get(AUTOMATION_DEPTH_KEY, 0) or 0),
        )
    )


async def _activity_page(
    db: AsyncSession,
    condition: ColumnElement[bool],
    *,
    after_id: int,
    limit: int,
) -> Items[ActivityRead]:
    rows = await db.execute(
        select(ActivityEventRow, User)
        .outerjoin(User, User.id == ActivityEventRow.actor_id)
        .where(condition, ActivityEventRow.id > after_id)
        .order_by(ActivityEventRow.id)
        .limit(min(limit, MAX_PAGE_SIZE))
    )
    return Items(items=[activity_read(event, actor) for event, actor in rows.all()])


async def list_task_activity(
    db: AsyncSession, user: User, task_id: int, *, after_id: int = 0, limit: int = 100
) -> Items[ActivityRead]:
    """Activity for one task (viewer+), id ascending (the resync cursor order)."""
    task, _project, _role = await resolve_task(db, user, task_id)
    return await _activity_page(
        db, ActivityEventRow.task_id == task.id, after_id=after_id, limit=limit
    )


async def list_project_activity(
    db: AsyncSession, user: User, project_id: int, *, after_id: int = 0, limit: int = 100
) -> Items[ActivityRead]:
    """Project activity cursor (viewer+): entries with id > ``after_id``, ascending."""
    project, _ = await require_project_role(db, user, project_id, "viewer")
    return await _activity_page(
        db, ActivityEventRow.project_id == project.id, after_id=after_id, limit=limit
    )
