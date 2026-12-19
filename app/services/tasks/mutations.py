"""Task mutations: create, patch, move, soft-delete, restore and duplicate."""

from __future__ import annotations

import copy
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.editor_text import derive_text_or_422
from app.errors import conflict, validation_error
from app.models import ActivityEvent as ActivityEventRow
from app.models import (
    Project,
    Task,
    TaskStatus,
    User,
    utcnow,
)
from app.schemas.tasks import (
    TaskCreate,
    TaskMove,
    TaskPatch,
    TaskRead,
)
from app.services.authz import (
    require_project_role,
)
from app.services.tasks.activity import (
    _record,
    publish_activity_row,
)
from app.services.tasks.core import (
    _check_version,
    _eligible_user,
    _lock_task,
    _parent_deleted,
    _recheck_live,
    _require_role,
    _resolve_board,
    _validate_status,
    resolve_task,
)
from app.services.tasks.positions import (
    _allocate_task_number,
    _column_locks,
    _completed_at,
    _compute_position_key,
    _neighbours,
)
from app.services.tasks.reads import _build_read


async def _create_task_flush(
    db: AsyncSession, user: User, project: Project, payload: TaskCreate
) -> tuple[Task, ActivityEventRow]:
    """Insert the task row and its ``task.created`` activity row; no commit.

    Shared by :func:`create_task` (which commits and publishes) and
    :func:`create_task_idempotent` (which commits the idempotency claim in
    the same transaction). The caller has already authorized ``user`` on
    ``project``.
    """
    parent: Task | None = None
    if payload.parent_task_id is not None:
        candidate = await db.get(Task, payload.parent_task_id)
        if (
            candidate is None
            or candidate.project_id != project.id
            or candidate.deleted_at is not None
        ):
            raise validation_error(
                "invalid_parent",
                "That parent task does not belong to this project.",
                "parent_task_id",
                "Use a live task from this project as the parent.",
            )
        if candidate.parent_task_id is not None:
            raise validation_error(
                "subtask_depth",
                "Subtasks cannot have subtasks.",
                "parent_task_id",
                "The parent task must be a top-level task.",
            )
        parent = candidate

    # Omitted status_id always means the project's default status —
    # subtasks included (no parent-status inheritance).
    status: TaskStatus
    if payload.status_id is not None:
        status = await _validate_status(db, project, payload.status_id)
    else:
        default_status = await db.scalar(
            select(TaskStatus).where(
                TaskStatus.project_id == project.id, TaskStatus.is_default.is_(True)
            )
        )
        if default_status is None:
            raise validation_error(
                "no_default_status",
                "This project has no default status.",
                "status_id",
                "Create or restore a default status first.",
            )
        status = default_status

    board = await _resolve_board(db, project, payload.board_id)

    assignee: User | None = None
    if payload.assignee_id is not None:
        assignee = await _eligible_user(db, project, payload.assignee_id, "assignee_id")

    description_text = derive_text_or_422(payload.description_json, "description_json")

    await _column_locks(db, project.id, [status.id])
    after, before = await _neighbours(
        db,
        project_id=project.id,
        target_status_id=status.id,
        after_id=payload.after_task_id,
        before_id=payload.before_task_id,
        require_top_level=False,
        moving_task_id=None,
    )
    number = await _allocate_task_number(db, project.id)
    position_key = await _compute_position_key(
        db, project_id=project.id, status_id=status.id, after=after, before=before
    )
    task = Task(
        project_id=project.id,
        workspace_id=project.workspace_id,
        board_id=board.id if board is not None else None,
        status_id=status.id,
        parent_task_id=parent.id if parent is not None else None,
        task_number=number,
        title=payload.title,
        description_json=payload.description_json,
        description_text=description_text,
        priority=payload.priority,
        assignee_id=assignee.id if assignee is not None else None,
        creator_id=user.id,
        due_date=payload.due_date,
        start_date=payload.start_date,
        estimate=payload.estimate,
        completed_at=utcnow() if status.category == "done" else None,
        position_key=position_key,
        version=1,
        custom_fields=payload.custom_fields,
    )
    db.add(task)
    await db.flush()
    row = await _record(db, task, actor_id=user.id, verb="task.created", changes=None)
    return task, row


async def create_task(
    db: AsyncSession, user: User, project_id: int, payload: TaskCreate
) -> TaskRead:
    """Create a task (member+); number allocated under the sequence row lock."""
    project, _ = await require_project_role(db, user, project_id, "member")
    task, row = await _create_task_flush(db, user, project, payload)
    await db.commit()
    await publish_activity_row(row)
    return await _build_read(db, user, project, task)


def _json_value(value: object) -> object:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


async def update_task(db: AsyncSession, user: User, task_id: int, payload: TaskPatch) -> TaskRead:
    """Patch fields (member+); ``task.field_changed`` logs changed fields only."""
    task, project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    _check_version(task, payload.version)

    data = payload.model_dump(exclude_unset=True)

    # Validation phase: nothing mutates until every proposal has checked out.
    if "title" in data and data["title"] is None:
        raise validation_error(
            "validation_error", "Request validation failed.", "title", "Input should be a string"
        )
    if "priority" in data and data["priority"] is None:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "priority",
            "Input should be a string",
        )
    new_description_text: str | None = None
    if "description_json" in data:
        new_description_text = derive_text_or_422(data["description_json"], "description_json")

    assignee: User | None = None
    if "assignee_id" in data and data["assignee_id"] is not None:
        assignee = await _eligible_user(db, project, int(data["assignee_id"]), "assignee_id")

    current_status = await _validate_status(db, project, task.status_id)
    target_status = current_status
    if "status_id" in data:
        if data["status_id"] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "status_id",
                "Input should be an integer",
            )
        target_status = await _validate_status(db, project, int(data["status_id"]))

    after_id = data.get("after_task_id")
    before_id = data.get("before_task_id")
    has_neighbours = after_id is not None or before_id is not None
    status_changing = target_status.id != task.status_id
    after = before = None
    new_position: str | None = None
    if status_changing or has_neighbours:
        await _column_locks(db, project.id, [current_status.id, target_status.id])
        # Fresh post-lock reads: statuses/neighbours may have changed while
        # this writer waited for the column lock(s).
        current_status = await _validate_status(db, project, task.status_id)
        if "status_id" in data:
            target_status = await _validate_status(db, project, target_status.id)
        if has_neighbours:
            after, before = await _neighbours(
                db,
                project_id=project.id,
                target_status_id=target_status.id,
                after_id=after_id,
                before_id=before_id,
                require_top_level=task.parent_task_id is None,
                moving_task_id=task.id,
            )
        new_position = await _compute_position_key(
            db,
            project_id=project.id,
            status_id=target_status.id,
            after=after,
            before=before,
            exclude_id=task.id,
        )

    # Apply phase, recording only effective changes.
    changes: dict[str, object] = {}

    def record(field: str, old: object, new: object) -> None:
        changes[field] = [_json_value(old), _json_value(new)]

    if "title" in data and data["title"] != task.title:
        record("title", task.title, data["title"])
        task.title = str(data["title"])
    if "description_json" in data and data["description_json"] != task.description_json:
        changes["description"] = True
        task.description_json = data["description_json"]
        task.description_text = new_description_text
    if "priority" in data and data["priority"] != task.priority:
        record("priority", task.priority, data["priority"])
        task.priority = str(data["priority"])
    if "assignee_id" in data:
        new_assignee_id = assignee.id if assignee is not None else None
        if new_assignee_id != task.assignee_id:
            record("assignee_id", task.assignee_id, new_assignee_id)
            task.assignee_id = new_assignee_id
    if "due_date" in data and data["due_date"] != task.due_date:
        record("due_date", task.due_date, data["due_date"])
        task.due_date = data["due_date"]
    if "start_date" in data and data["start_date"] != task.start_date:
        record("start_date", task.start_date, data["start_date"])
        task.start_date = data["start_date"]
    if "estimate" in data and data["estimate"] != task.estimate:
        record("estimate", task.estimate, data["estimate"])
        task.estimate = data["estimate"]
    if "custom_fields" in data and data["custom_fields"] != task.custom_fields:
        record("custom_fields", task.custom_fields, data["custom_fields"])
        task.custom_fields = data["custom_fields"]
    if status_changing:
        record("status_id", task.status_id, target_status.id)
        task.completed_at = _completed_at(
            current_status.category, target_status.category, task.completed_at
        )
        task.status_id = target_status.id
    if new_position is not None and new_position != task.position_key:
        if not status_changing:
            record("position_key", task.position_key, new_position)
        task.position_key = new_position

    row: ActivityEventRow | None = None
    if changes:
        task.version += 1
        row = await _record(db, task, actor_id=user.id, verb="task.field_changed", changes=changes)
    await db.commit()
    if row is not None:
        await publish_activity_row(row)
    return await _build_read(db, user, project, task)


async def move_task(db: AsyncSession, user: User, task_id: int, payload: TaskMove) -> TaskRead:
    """Drag endpoint (member+): row-lock, version check, server-side key."""
    task, project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    _check_version(task, payload.version)

    await _column_locks(db, project.id, [task.status_id, payload.status_id])
    target_status = await _validate_status(db, project, payload.status_id)
    after, before = await _neighbours(
        db,
        project_id=project.id,
        target_status_id=target_status.id,
        after_id=payload.after_task_id,
        before_id=payload.before_task_id,
        require_top_level=True,
        moving_task_id=task.id,
    )
    position_key = await _compute_position_key(
        db,
        project_id=project.id,
        status_id=target_status.id,
        after=after,
        before=before,
        exclude_id=task.id,
    )
    current_status = await _validate_status(db, project, task.status_id)
    old_category = current_status.category
    from_status_id = task.status_id
    task.completed_at = _completed_at(old_category, target_status.category, task.completed_at)
    task.status_id = target_status.id
    task.position_key = position_key
    task.version += 1
    row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.moved",
        changes={"from_status_id": from_status_id, "to_status_id": target_status.id},
    )
    await db.commit()
    await publish_activity_row(row)
    return await _build_read(db, user, project, task)


async def delete_task(db: AsyncSession, user: User, task_id: int) -> None:
    """Soft-delete a task (member+). Subtasks are NOT cascade-deleted; see module rules."""
    task, _project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    task.deleted_at = utcnow()
    task.version += 1
    row = await _record(db, task, actor_id=user.id, verb="task.deleted", changes=None)
    await db.commit()
    await publish_activity_row(row)
    return None


async def restore_task(db: AsyncSession, user: User, task_id: int) -> TaskRead:
    """Restore a soft-deleted task (member+); 409 when not deleted or parent deleted."""
    task, project, _role = await resolve_task(
        db, user, task_id, minimum="member", allow_deleted=True
    )
    task = await _lock_task(db, task.id)
    if task.deleted_at is None:
        raise conflict("not_deleted", "This task is not deleted.")
    if await _parent_deleted(db, task):
        raise conflict("parent_deleted", "The parent task is deleted; restore it first.")
    task.deleted_at = None
    task.version += 1
    row = await _record(db, task, actor_id=user.id, verb="task.restored", changes=None)
    await db.commit()
    await publish_activity_row(row)
    return await _build_read(db, user, project, task)


async def duplicate_task(db: AsyncSession, user: User, task_id: int) -> TaskRead:
    """Copy a task's fields (member+); comments/attachments/activity/subtasks excluded."""
    source, project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    status = await _validate_status(db, project, source.status_id)
    board_id = source.board_id
    if board_id is None:
        board = await _resolve_board(db, project, None)
        board_id = board.id if board is not None else None
    await _column_locks(db, project.id, [status.id])
    number = await _allocate_task_number(db, project.id)
    position_key = await _compute_position_key(
        db, project_id=project.id, status_id=status.id, after=None, before=None
    )
    task = Task(
        project_id=project.id,
        workspace_id=project.workspace_id,
        board_id=board_id,
        status_id=status.id,
        parent_task_id=source.parent_task_id,
        task_number=number,
        title=f"{source.title} (copy)"[:500],
        description_json=copy.deepcopy(source.description_json),
        description_text=source.description_text,
        priority=source.priority,
        assignee_id=source.assignee_id,
        creator_id=user.id,
        due_date=source.due_date,
        start_date=source.start_date,
        estimate=source.estimate,
        completed_at=source.completed_at if status.category == "done" else None,
        position_key=position_key,
        version=1,
        custom_fields=copy.deepcopy(source.custom_fields),
    )
    db.add(task)
    await db.flush()
    row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.created",
        changes={"duplicate_of": source.id},
    )
    await db.commit()
    await publish_activity_row(row)
    return await _build_read(db, user, project, task)
