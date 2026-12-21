"""Tags, watchers and task relations."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import conflict, forbidden, not_found, validation_error
from app.models import (
    Tag,
    Task,
    TaskRelation,
    TaskTag,
    TaskWatcher,
    User,
)
from app.schemas.common import Items
from app.schemas.tasks import (
    RelationCreate,
    RelationRead,
    TagCreate,
    TagRead,
    tag_read,
)
from app.services.authz import (
    has_role,
    require_workspace_role,
)
from app.services.tasks.activity import (
    _record,
    publish_activity_row,
)
from app.services.tasks.core import (
    _eligible_user,
    _lock_task,
    _parent_deleted,
    _require_role,
    resolve_task,
)
from app.services.tasks.dependencies import (
    _blocked_snapshot,
    _notify_unblocked,
    _would_create_cycle,
)
from app.services.tasks.reads import resolved_relation


def _check_watcher_permission(role: str, current_user_id: int, target_user_id: int) -> None:
    if target_user_id != current_user_id and not has_role(role, "admin"):
        raise forbidden()


async def list_tags(db: AsyncSession, user: User, workspace_id: int) -> Items[TagRead]:
    """List workspace tags (any workspace member, including viewer)."""
    workspace, _ = await require_workspace_role(db, user, workspace_id, "viewer")
    tags = (
        await db.scalars(
            select(Tag).where(Tag.workspace_id == workspace.id).order_by(Tag.name, Tag.id)
        )
    ).all()
    return Items(items=[tag_read(tag) for tag in tags])


async def create_tag(
    db: AsyncSession, user: User, workspace_id: int, payload: TagCreate
) -> TagRead:
    """Create a workspace tag (workspace member+)."""
    workspace, _ = await require_workspace_role(db, user, workspace_id, "member")
    existing = await db.scalar(
        select(Tag.id).where(Tag.workspace_id == workspace.id, Tag.name == payload.name)
    )
    if existing is not None:
        raise conflict("tag_exists", "A tag with that name already exists in this workspace.")
    tag = Tag(workspace_id=workspace.id, name=payload.name, color=payload.color)
    db.add(tag)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "tag_exists", "A tag with that name already exists in this workspace."
        ) from None
    return tag_read(tag)


async def attach_tag(db: AsyncSession, user: User, task_id: int, tag_id: int) -> None:
    """Attach a workspace tag to a task (member+); idempotent."""
    task, _project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    tag = await db.get(Tag, tag_id)
    if tag is None or tag.workspace_id != task.workspace_id:
        raise not_found("Tag")
    existing = await db.get(TaskTag, (task.id, tag.id))
    if existing is None:
        db.add(TaskTag(task_id=task.id, tag_id=tag.id))
        try:
            row = await _record(
                db,
                task,
                actor_id=user.id,
                verb="task.tag_added",
                changes={"tag_id": tag.id},
            )
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return None
        await publish_activity_row(db, row)
    return None


async def detach_tag(db: AsyncSession, user: User, task_id: int, tag_id: int) -> None:
    """Detach a tag from a task (member+); idempotent."""
    task, _project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    tag = await db.get(Tag, tag_id)
    if tag is None or tag.workspace_id != task.workspace_id:
        raise not_found("Tag")
    link = await db.get(TaskTag, (task.id, tag.id))
    if link is not None:
        await db.delete(link)
        row = await _record(
            db,
            task,
            actor_id=user.id,
            verb="task.tag_removed",
            changes={"tag_id": tag.id},
        )
        await db.commit()
        await publish_activity_row(db, row)
    return None


async def add_watcher(db: AsyncSession, user: User, task_id: int, user_id: int) -> None:
    """Watch a task (self or project admin+); target needs project access. Idempotent."""
    task, project, role = await resolve_task(db, user, task_id)
    _check_watcher_permission(role, user.id, user_id)
    await _eligible_user(db, project, user_id, "user_id")
    existing = await db.get(TaskWatcher, (task.id, user_id))
    if existing is None:
        db.add(TaskWatcher(task_id=task.id, user_id=user_id))
        try:
            row = await _record(
                db,
                task,
                actor_id=user.id,
                verb="task.watcher_added",
                changes={"user_id": user_id},
            )
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return None
        await publish_activity_row(db, row)
    return None


async def remove_watcher(db: AsyncSession, user: User, task_id: int, user_id: int) -> None:
    """Unwatch a task (self or project admin+); idempotent."""
    task, _project, role = await resolve_task(db, user, task_id)
    _check_watcher_permission(role, user.id, user_id)
    row = await db.get(TaskWatcher, (task.id, user_id))
    if row is not None:
        await db.delete(row)
        activity_row = await _record(
            db,
            task,
            actor_id=user.id,
            verb="task.watcher_removed",
            changes={"user_id": user_id},
        )
        await db.commit()
        await publish_activity_row(db, activity_row)
    return None


async def create_relation(
    db: AsyncSession, user: User, task_id: int, payload: RelationCreate
) -> RelationRead:
    """Link two live tasks in one project (member+); ``blocks`` rejects cycles."""
    task, project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    if payload.related_task_id == task.id:
        raise validation_error(
            "invalid_related_task",
            "A task cannot relate to itself.",
            "related_task_id",
            "Choose a different task.",
        )
    related = await db.get(Task, payload.related_task_id)
    # Dependencies stay project-scoped (see dependencies module): the same
    # uniform error for a missing, deleted or other-project target keeps the
    # project-private model intact -- a cross-project id never confirms that
    # the other project (or task) exists.
    if (
        related is None
        or related.project_id != project.id
        or related.deleted_at is not None
        or await _parent_deleted(db, related)
    ):
        raise validation_error(
            "invalid_related_task",
            "That task does not belong to this project.",
            "related_task_id",
            "Use a live task from this project.",
        )
    # Serialise reciprocal requests: both rows are locked in id order before
    # the reachability check, so two concurrent "A blocks B" / "B blocks A"
    # calls cannot both pass check-then-insert and commit a live cycle.
    for lock_id in sorted((task.id, related.id)):
        await _lock_task(db, lock_id)
    if task.deleted_at is not None:
        raise not_found("Task")
    if related.deleted_at is not None:
        raise validation_error(
            "invalid_related_task",
            "That task does not belong to this project.",
            "related_task_id",
            "Use a live task from this project.",
        )
    if payload.relation == "blocks" and await _would_create_cycle(db, task.id, related.id):
        raise conflict(
            "dependency_cycle",
            "That dependency would create a cycle: the target already blocks this task.",
        )
    duplicate = await db.scalar(
        select(TaskRelation.id).where(
            TaskRelation.task_id == task.id,
            TaskRelation.related_task_id == related.id,
            TaskRelation.relation == payload.relation,
        )
    )
    reverse_related: int | None = None
    if duplicate is None and payload.relation == "related":
        reverse_related = await db.scalar(
            select(TaskRelation.id).where(
                TaskRelation.task_id == related.id,
                TaskRelation.related_task_id == task.id,
                TaskRelation.relation == "related",
            )
        )
    if duplicate is not None or reverse_related is not None:
        raise conflict("relation_exists", "That relation already exists.")
    row = TaskRelation(task_id=task.id, related_task_id=related.id, relation=payload.relation)
    db.add(row)
    try:
        activity_row = await _record(
            db,
            task,
            actor_id=user.id,
            verb="task.relation_added",
            changes={"related_task_id": related.id, "relation": payload.relation},
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("relation_exists", "That relation already exists.") from None
    await publish_activity_row(db, activity_row)
    return resolved_relation(row, task.id, related, project)


async def delete_relation(db: AsyncSession, user: User, task_id: int, relation_id: int) -> None:
    """Remove a relation touching this task (member+)."""
    task, _project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    row = await db.get(TaskRelation, relation_id)
    if row is None or task.id not in (row.task_id, row.related_task_id):
        raise not_found("Relation")
    other_task_id = row.related_task_id if row.task_id == task.id else row.task_id
    relation_kind = row.relation
    # Removing the last unfinished blocker is an unblock event for the task
    # on the blocked side (row.related_task_id), whichever side asked. The
    # snapshot locks the blocked rows and only keeps tasks blocked right now,
    # so removing an already-satisfied relation stays silent.
    snapshot = await _blocked_snapshot(db, row.task_id) if relation_kind == "blocks" else set()
    await db.delete(row)
    activity_row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.relation_removed",
        changes={"related_task_id": other_task_id, "relation": relation_kind},
    )
    unblocked_rows = await _notify_unblocked(db, snapshot, actor_id=user.id)
    await db.commit()
    await publish_activity_row(db, activity_row)
    for unblocked in unblocked_rows:
        await publish_activity_row(db, unblocked)
    return None
