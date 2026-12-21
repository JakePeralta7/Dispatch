"""Derived inbox (Task 12): activity the caller should see, computed live.

An entry exists when the activity's actor is not the caller (system rows
with a NULL actor count as not-me), the caller is at read time the task's
assignee, creator, or a watcher (or the activity is the `comment.mentioned`
event naming the caller), the project is visible at read time, and neither
the task nor its parent task is deleted. Read state is the
``inbox_read`` row per (user, activity); nothing is copied into the inbox,
so assignment/watch changes apply retroactively by construction.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import Integer, Select, and_, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.deps import Caller, DbSession
from app.models import (
    ActivityEvent,
    InboxRead,
    Project,
    Task,
    TaskAssignee,
    TaskStatus,
    TaskWatcher,
    User,
)
from app.schemas.common import Items
from app.schemas.inbox import InboxEntryRead, InboxMarkRead, InboxMarkResult
from app.schemas.users import user_ref
from app.services.authz import visible_project_id_select

router = APIRouter(tags=["inbox"])

_DEFAULT_LIMIT = 50
_MAX_LIMIT = 200


def _derived_conditions(user_id: int, visible_ids: Select[int]) -> list[Any]:
    watched = exists(
        select(1).where(TaskWatcher.task_id == Task.id, TaskWatcher.user_id == user_id)
    )
    # Primary or co-assignee: collaborators get the same inbox as the owner.
    assigned = exists(
        select(1).where(TaskAssignee.task_id == Task.id, TaskAssignee.user_id == user_id)
    )
    parent = aliased(Task)
    parent_deleted = exists(
        select(1).where(parent.id == Task.parent_task_id, parent.deleted_at.is_not(None))
    )
    # A resolved @mention notifies through its dedicated comment.mentioned
    # event: the array in `changes` names exactly the newly mentioned users,
    # so adding a mention later never resurfaces the comment's older activity.
    mentioned = and_(
        ActivityEvent.verb == "comment.mentioned",
        ActivityEvent.changes["mentioned_user_ids"].contains([user_id]),
    )
    return [
        ActivityEvent.task_id.is_not(None),
        or_(ActivityEvent.actor_id.is_(None), ActivityEvent.actor_id != user_id),  # noqa: E712
        or_(
            Task.assignee_id == user_id,
            assigned,
            Task.creator_id == user_id,
            watched,
            mentioned,
        ),
        Task.project_id.in_(visible_ids),
        Project.deleted_at.is_(None),
        Task.deleted_at.is_(None),
        ~parent_deleted,
    ]


def _derived_activity_ids(user_id: int, visible_ids: Select[int]) -> Select[int]:
    return (
        select(ActivityEvent.id)
        .join(Task, Task.id == ActivityEvent.task_id)
        .join(Project, Project.id == Task.project_id)
        .where(*_derived_conditions(user_id, visible_ids))
    )


@router.get("/inbox", response_model=Items[InboxEntryRead])
async def list_inbox(
    db: DbSession,
    current: Caller,
    limit: int = Query(default=_DEFAULT_LIMIT, ge=1),
    before_id: int | None = None,
    unread_only: bool = False,
) -> Items[InboxEntryRead]:
    """Derived inbox entries, newest first, ``before_id`` cursor pagination."""
    user_id = current.user.id
    read_ids = select(InboxRead.activity_id).where(InboxRead.user_id == user_id)
    stmt = (
        select(
            ActivityEvent,
            Task,
            Project,
            TaskStatus,
            InboxRead.activity_id.is_not(None).label("is_read"),
            User,
        )
        .join(Task, Task.id == ActivityEvent.task_id)
        .join(Project, Project.id == Task.project_id)
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .outerjoin(
            InboxRead,
            and_(InboxRead.user_id == user_id, InboxRead.activity_id == ActivityEvent.id),
        )
        .outerjoin(User, User.id == ActivityEvent.actor_id)
        .where(*_derived_conditions(user_id, visible_project_id_select(current.user)))
    )
    if before_id is not None:
        stmt = stmt.where(ActivityEvent.id < before_id)
    if unread_only:
        stmt = stmt.where(ActivityEvent.id.not_in(read_ids))
    stmt = stmt.order_by(ActivityEvent.id.desc()).limit(min(limit, _MAX_LIMIT))
    rows = (await db.execute(stmt)).all()
    items: list[InboxEntryRead] = []
    for event, task, project, _status, is_read, actor in rows:
        items.append(
            InboxEntryRead(
                id=event.id,
                workspace_id=event.workspace_id,
                project_id=project.id,
                project_name=project.name,
                project_key=project.key_prefix,
                task_id=task.id,
                task_key=f"{project.key_prefix}-{task.task_number}",
                task_title=task.title,
                actor_id=event.actor_id,
                actor=user_ref(actor) if actor is not None else None,
                verb=event.verb,
                changes=event.changes,
                is_read=bool(is_read),
                created_at=event.created_at,
            )
        )
    return Items(items=items)


async def _insert_reads(db: AsyncSession, user_id: int, activity_ids: Select[int]) -> int:
    stmt = (
        pg_insert(InboxRead)
        .from_select(
            ["user_id", "activity_id", "created_at", "updated_at"],
            select(
                func.cast(literal(user_id), Integer).label("user_id"),
                activity_ids.subquery().c.id.label("activity_id"),
                func.now().label("created_at"),
                func.now().label("updated_at"),
            ),
        )
        .on_conflict_do_nothing(index_elements=["user_id", "activity_id"])
    )
    result = await db.execute(stmt)
    await db.commit()
    return int(getattr(result, "rowcount", 0) or 0)


@router.post("/inbox/read", response_model=InboxMarkResult)
async def mark_read(payload: InboxMarkRead, db: DbSession, current: Caller) -> InboxMarkResult:
    """Mark the given entries read (only entries that currently match)."""
    if not payload.activity_ids:
        return InboxMarkResult(marked=0)
    matching = _derived_activity_ids(
        current.user.id, visible_project_id_select(current.user)
    ).where(ActivityEvent.id.in_(payload.activity_ids))
    marked = await _insert_reads(db, current.user.id, matching)
    return InboxMarkResult(marked=marked)


@router.post("/inbox/read-all", response_model=InboxMarkResult)
async def mark_all_read(db: DbSession, current: Caller) -> InboxMarkResult:
    """Mark every currently-matching entry read (single INSERT..SELECT)."""
    matching = _derived_activity_ids(current.user.id, visible_project_id_select(current.user))
    marked = await _insert_reads(db, current.user.id, matching)
    return InboxMarkResult(marked=marked)
