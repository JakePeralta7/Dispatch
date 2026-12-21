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
    NotificationMute,
    Project,
    Task,
    TaskApproval,
    TaskApprovalApprover,
    TaskAssignee,
    TaskStatus,
    TaskWatcher,
    User,
)
from app.schemas.common import Items
from app.schemas.inbox import InboxEntryRead, InboxMarkRead, InboxMarkResult
from app.schemas.notifications import InboxUnreadCount
from app.schemas.users import user_ref
from app.services.authz import visible_project_id_select
from app.services.notifications import get_preference_row
from app.vocabularies import InboxFilterType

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
    # Approval events reach their approvers even when they are neither
    # assignee, creator nor watcher (EAB-103); the subscription is limited to
    # approval activity, not every event on a task they merely approve.
    approving = and_(
        ActivityEvent.verb.like("task.approval%"),
        exists(
            select(1)
            .select_from(TaskApprovalApprover)
            .join(TaskApproval, TaskApproval.id == TaskApprovalApprover.approval_id)
            .where(
                TaskApproval.task_id == Task.id,
                TaskApprovalApprover.user_id == user_id,
            )
        ),
    )
    muted_projects = select(NotificationMute.project_id).where(
        NotificationMute.user_id == user_id, NotificationMute.project_id.is_not(None)
    )
    muted_tasks = select(NotificationMute.task_id).where(
        NotificationMute.user_id == user_id, NotificationMute.task_id.is_not(None)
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
            approving,
        ),
        Task.project_id.in_(visible_ids),
        Project.deleted_at.is_(None),
        Task.deleted_at.is_(None),
        ~parent_deleted,
        # Muted projects/tasks are hidden from the inbox and its badge.
        Task.project_id.not_in(muted_projects),
        Task.id.not_in(muted_tasks),
    ]


def _type_condition(filter_type: InboxFilterType) -> Any:
    """Map an inbox filter group to its activity predicate."""
    if filter_type == "mention":
        return ActivityEvent.verb == "comment.mentioned"
    if filter_type == "comment":
        return ActivityEvent.verb.like("comment.%")
    if filter_type == "assignment":
        # Primary patch, multi-assignee plan, or the assignee subresource.
        return or_(
            ActivityEvent.verb.in_(
                (
                    "task.assignee_added",
                    "task.assignee_removed",
                    "task.assignee_primary_changed",
                )
            ),
            ActivityEvent.changes.has_key("assignee_id"),  # noqa: W601 - JSONB key test
            ActivityEvent.changes.has_key("assignee_ids"),  # noqa: W601 - JSONB key test
        )
    if filter_type == "reminder":
        return ActivityEvent.verb.in_(("task.due_soon", "task.overdue"))
    if filter_type == "approval":
        return ActivityEvent.verb.like("task.approval%")
    return ActivityEvent.verb.like("task.%")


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
    project_id: int | None = Query(default=None, ge=1),
    task_id: int | None = Query(default=None, ge=1),
    type: InboxFilterType | None = None,  # noqa: A002 - public query-param name
) -> Items[InboxEntryRead]:
    """Derived inbox entries, newest first, ``before_id`` cursor pagination.

    Filters: ``unread_only``, ``project_id``, ``task_id`` and the ``type``
    group (mention/comment/assignment/reminder/task). A user who turned
    in-app notifications off gets an empty inbox; muted projects/tasks are
    excluded by the shared derived conditions.
    """
    user_id = current.user.id
    preference = await get_preference_row(db, user_id)
    if preference is not None and not preference.in_app_enabled:
        return Items(items=[])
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
    if project_id is not None:
        stmt = stmt.where(Task.project_id == project_id)
    if task_id is not None:
        stmt = stmt.where(Task.id == task_id)
    if type is not None:
        stmt = stmt.where(_type_condition(type))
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


@router.get("/inbox/unread-count", response_model=InboxUnreadCount)
async def inbox_unread_count(db: DbSession, current: Caller) -> InboxUnreadCount:
    """Unread inbox entries for the nav badge (same visibility as the list)."""
    user_id = current.user.id
    preference = await get_preference_row(db, user_id)
    if preference is not None and not preference.in_app_enabled:
        return InboxUnreadCount(unread=0)
    read_ids = select(InboxRead.activity_id).where(InboxRead.user_id == user_id)
    matching = _derived_activity_ids(user_id, visible_project_id_select(current.user)).where(
        ActivityEvent.id.not_in(read_ids)
    )
    unread = await db.scalar(select(func.count()).select_from(matching.subquery()))
    return InboxUnreadCount(unread=int(unread or 0))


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
async def mark_all_read(
    db: DbSession,
    current: Caller,
    project_id: int | None = Query(default=None, ge=1),
    task_id: int | None = Query(default=None, ge=1),
    type: InboxFilterType | None = None,  # noqa: A002 - public query-param name
) -> InboxMarkResult:
    """Mark the currently-matching entries read (single INSERT..SELECT).

    Accepts the same ``project_id``/``task_id``/``type`` filters as the list,
    so "Mark all read" while a filter is active never clears the rest of the
    inbox.
    """
    matching = _derived_activity_ids(current.user.id, visible_project_id_select(current.user))
    if project_id is not None:
        matching = matching.where(Task.project_id == project_id)
    if task_id is not None:
        matching = matching.where(Task.id == task_id)
    if type is not None:
        matching = matching.where(_type_condition(type))
    marked = await _insert_reads(db, current.user.id, matching)
    return InboxMarkResult(marked=marked)
