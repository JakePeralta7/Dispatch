"""Task mutations: create, patch, move, soft-delete, restore and duplicate."""

from __future__ import annotations

import copy

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import json_value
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
from app.services.authz import require_project_role
from app.services.custom_fields import (
    apply_create_task_fields,
    apply_task_field_plan,
    copy_task_values,
    plan_task_patch_fields,
)
from app.services.notifications import notify_assignees
from app.services.task_status import stamp_initial_completed_at
from app.services.tasks.activity import (
    _record,
    publish_activity_row,
)
from app.services.tasks.assignees import (
    _copy_task_assignees,
    _insert_task_assignees,
    _plan_create_assignees,
    _plan_patch_assignees,
    _write_task_assignees,
)
from app.services.tasks.core import (
    _check_version,
    _lock_task,
    _parent_deleted,
    _recheck_live,
    _require_role,
    _resolve_board,
    _validate_status,
    resolve_task,
)
from app.services.tasks.dependencies import (
    _blocked_snapshot,
    _notify_unblocked,
    _transition_with_dependencies,
)
from app.services.tasks.materialize import _attach_recurrence, _finish_task_write
from app.services.tasks.positions import (
    _allocate_task_number,
    _column_locks,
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

    wanted_assignees = await _plan_create_assignees(db, project, payload)

    description_text = derive_text_or_422(payload.description_json, "description_json")
    if payload.is_milestone and payload.due_date is None:
        raise validation_error(
            "milestone_due_date_required",
            "A milestone needs a due date.",
            "due_date",
            "Set due_date when is_milestone is true.",
        )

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
        assignee_id=wanted_assignees.primary_id,
        creator_id=user.id,
        due_date=payload.due_date,
        start_date=payload.start_date,
        estimate=payload.estimate,
        reminder_lead_minutes=payload.reminder_lead_minutes,
        position_key=position_key,
        version=1,
        custom_fields=payload.custom_fields,
        is_milestone=bool(payload.is_milestone),
    )
    stamp_initial_completed_at(task, status)
    db.add(task)
    await db.flush()
    await _insert_task_assignees(db, task, wanted_assignees)
    await apply_create_task_fields(db, project, task, payload)
    await _attach_recurrence(db, task, project, user, payload.recurrence)
    row = await _record(db, task, actor_id=user.id, verb="task.created", changes=None)
    await notify_assignees(
        db,
        task=task,
        project=project,
        actor=user,
        user_ids=wanted_assignees.user_ids,
        activity_id=row.id,
    )
    return task, row


async def create_task_in_transaction(
    db: AsyncSession, user: User, project_id: int, payload: TaskCreate
) -> tuple[Task, ActivityEventRow, Project]:
    """Create a task (member+) without committing; the caller owns the transaction.

    Intake forms use this to write the task, the submission row and its
    attachments atomically, then commit and publish once.
    """
    project, _ = await require_project_role(db, user, project_id, "member")
    task, row = await _create_task_flush(db, user, project, payload)
    return task, row, project


async def create_task(
    db: AsyncSession, user: User, project_id: int, payload: TaskCreate
) -> TaskRead:
    """Create a task (member+); number allocated under the sequence row lock."""
    project, _ = await require_project_role(db, user, project_id, "member")
    task, row = await _create_task_flush(db, user, project, payload)
    await db.commit()
    await publish_activity_row(db, row)
    return await _build_read(db, user, project, task)


async def _resolve_status_position(
    db: AsyncSession,
    task: Task,
    project: Project,
    *,
    target_status_id: int,
    after_id: int | None,
    before_id: int | None,
    require_top_level: bool,
    always: bool,
) -> tuple[TaskStatus, TaskStatus, str | None]:
    current = await _validate_status(db, project, task.status_id)
    anchored = after_id is not None or before_id is not None
    if not (always or target_status_id != task.status_id or anchored):
        return current, await _validate_status(db, project, target_status_id), None
    await _column_locks(db, project.id, [current.id, target_status_id])
    current = await _validate_status(db, project, task.status_id)
    target = await _validate_status(db, project, target_status_id)
    after, before = await _neighbours(
        db,
        project_id=project.id,
        target_status_id=target.id,
        after_id=after_id,
        before_id=before_id,
        require_top_level=require_top_level,
        moving_task_id=task.id,
    )
    return (
        current,
        target,
        await _compute_position_key(
            db,
            project_id=project.id,
            status_id=target.id,
            after=after,
            before=before,
            exclude_id=task.id,
        ),
    )


async def update_task(db: AsyncSession, user: User, task_id: int, payload: TaskPatch) -> TaskRead:
    """Patch fields (member+); ``task.field_changed`` logs changed fields only."""
    task, project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    _check_version(task, payload.version)

    data = payload.model_dump(exclude_unset=True)

    # Validation phase: nothing mutates until every proposal has checked out.
    # Custom-field inputs go through the definition-aware validator; the
    # legacy custom_fields object keeps its opaque keys and gains validated
    # typed values for the names a project has defined.
    field_plan, existing_field_values = await plan_task_patch_fields(
        db, project, task, data, payload
    )
    old_custom_fields = task.custom_fields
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

    assignee_plan = await _plan_patch_assignees(db, project, task, data)

    target_status_id = task.status_id
    if "status_id" in data:
        if data["status_id"] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "status_id",
                "Input should be an integer",
            )
        target_status_id = int(data["status_id"])

    current_status, target_status, new_position = await _resolve_status_position(
        db,
        task,
        project,
        target_status_id=target_status_id,
        after_id=data.get("after_task_id"),
        before_id=data.get("before_task_id"),
        require_top_level=task.parent_task_id is None,
        always=False,
    )
    status_changing = target_status.id != task.status_id

    # Milestone invariant: a milestone must carry a due date. Validate the
    # resulting state, not just the supplied fields (clearing the due date of
    # an existing milestone is the same error).
    if "is_milestone" in data and data["is_milestone"] is None:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "is_milestone",
            "Input should be a boolean",
        )
    resulting_milestone = (
        bool(data["is_milestone"]) if "is_milestone" in data else task.is_milestone
    )
    resulting_due_date = data["due_date"] if "due_date" in data else task.due_date
    if resulting_milestone and resulting_due_date is None:
        raise validation_error(
            "milestone_due_date_required",
            "A milestone needs a due date.",
            "due_date",
            "Set due_date when is_milestone is true.",
        )

    # Apply phase, recording only effective changes.
    changes: dict[str, object] = {}

    def record(field: str, old: object, new: object) -> None:
        changes[field] = [json_value(old), json_value(new)]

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
    if assignee_plan is not None:
        if list(assignee_plan.wanted.user_ids) != list(assignee_plan.old_ids):
            record(
                "assignee_ids",
                list(assignee_plan.old_ids),
                list(assignee_plan.wanted.user_ids),
            )
        if assignee_plan.wanted.primary_id != assignee_plan.old_primary:
            record("assignee_id", assignee_plan.old_primary, assignee_plan.wanted.primary_id)
        await _write_task_assignees(db, task, assignee_plan.wanted)
    if "due_date" in data and data["due_date"] != task.due_date:
        record("due_date", task.due_date, data["due_date"])
        task.due_date = data["due_date"]
    if "start_date" in data and data["start_date"] != task.start_date:
        record("start_date", task.start_date, data["start_date"])
        task.start_date = data["start_date"]
    if "estimate" in data and data["estimate"] != task.estimate:
        record("estimate", task.estimate, data["estimate"])
        task.estimate = data["estimate"]
    lead = data.get("reminder_lead_minutes")
    if "reminder_lead_minutes" in data and lead != task.reminder_lead_minutes:
        record("reminder_lead_minutes", task.reminder_lead_minutes, lead)
        task.reminder_lead_minutes = lead
    if "is_milestone" in data and bool(data["is_milestone"]) != task.is_milestone:
        record("is_milestone", task.is_milestone, bool(data["is_milestone"]))
        task.is_milestone = bool(data["is_milestone"])
    if await apply_task_field_plan(db, task, field_plan, existing_field_values):
        changes["custom_fields"] = [
            json_value(old_custom_fields),
            json_value(task.custom_fields),
        ]
    if status_changing:
        record("status_id", task.status_id, target_status.id)
    elif new_position is not None and new_position != task.position_key:
        record("position_key", task.position_key, new_position)
    unblocked_rows = await _transition_with_dependencies(
        db,
        project,
        task,
        current_status,
        target_status,
        new_position=new_position,
        acknowledge=payload.acknowledge_blockers is True,
        actor_id=user.id,
    )
    if assignee_plan is not None:
        added_assignees = set(assignee_plan.wanted.user_ids) - set(assignee_plan.old_ids)
        if added_assignees:
            # The patch's activity row is written by _finish_task_write below;
            # the notification commits in the same transaction.
            await notify_assignees(
                db,
                task=task,
                project=project,
                actor=user,
                user_ids=sorted(added_assignees),
            )
    await _finish_task_write(
        db,
        user,
        task,
        current_status,
        target_status,
        changes=changes,
        extra_rows=unblocked_rows,
    )
    return await _build_read(db, user, project, task)


async def move_task(db: AsyncSession, user: User, task_id: int, payload: TaskMove) -> TaskRead:
    """Drag endpoint (member+): row-lock, version check, server-side key."""
    task, project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    _check_version(task, payload.version)

    current_status, target_status, position_key = await _resolve_status_position(
        db,
        task,
        project,
        target_status_id=payload.status_id,
        after_id=payload.after_task_id,
        before_id=payload.before_task_id,
        require_top_level=True,
        always=True,
    )
    if position_key is None:  # pragma: no cover - always=True computes a key
        raise RuntimeError("a move always computes a position key")
    unblocked_rows = await _transition_with_dependencies(
        db,
        project,
        task,
        current_status,
        target_status,
        new_position=position_key,
        acknowledge=payload.acknowledge_blockers is True,
        actor_id=user.id,
    )
    await _finish_task_write(
        db,
        user,
        task,
        current_status,
        target_status,
        verb="task.moved",
        changes={"from_status_id": current_status.id, "to_status_id": target_status.id},
        extra_rows=unblocked_rows,
    )
    return await _build_read(db, user, project, task)


async def delete_task(db: AsyncSession, user: User, task_id: int) -> None:
    """Soft-delete a task (member+). Subtasks are NOT cascade-deleted; see module rules."""
    task, _project, role = await resolve_task(db, user, task_id)
    _require_role(role, "member")
    task = await _lock_task(db, task.id)
    await _recheck_live(db, task)
    # Snapshot first: only tasks blocked by this (still live) blocker get the
    # unblock notice, so deleting an already-done blocker stays silent.
    unblocked_candidates = await _blocked_snapshot(db, task.id)
    task.deleted_at = utcnow()
    task.version += 1
    row = await _record(db, task, actor_id=user.id, verb="task.deleted", changes=None)
    unblocked_rows = await _notify_unblocked(db, unblocked_candidates, actor_id=user.id)
    await db.commit()
    await publish_activity_row(db, row)
    for unblocked in unblocked_rows:
        await publish_activity_row(db, unblocked)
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
    await publish_activity_row(db, row)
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
        reminder_lead_minutes=source.reminder_lead_minutes,
        position_key=position_key,
        version=1,
        custom_fields=copy.deepcopy(source.custom_fields),
        is_milestone=source.is_milestone,
    )
    stamp_initial_completed_at(task, status, current=source.completed_at)
    db.add(task)
    await db.flush()
    await _copy_task_assignees(db, source.id, task.id)
    await copy_task_values(db, source, task)
    row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.created",
        changes={"duplicate_of": source.id},
    )
    await db.commit()
    await publish_activity_row(db, row)
    return await _build_read(db, user, project, task)
