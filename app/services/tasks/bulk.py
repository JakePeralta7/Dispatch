"""Bulk task operations: per-item update, move, delete and restore.

One request applies one operation to up to 100 tasks in one project. Each
item runs in its own savepoint: a version conflict, a missing/invisible
task or a domain validation failure rolls that item back and is reported in
the response, while the other items commit. The response therefore always
lists every requested task id with an outcome -- success, conflict or error
-- so a partial result is explicit, never silent.

Concurrency is opt-in per item through expected_version: supplied and stale
is a version_conflict result; omitted applies last-write-wins. Every status
write still goes through app.services.task_status (the single owner of
completed_at), and project-private visibility keeps its usual semantics:
an invisible project is a request-level 404, a viewer is 403, and a task id
that is not a live task of this project is an item-level not_found.

Successful items carry an undo descriptor (inverse fields for updates and
moves, restore for deletes, delete for restores) so the web client can offer
an undo without server-side state.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from functools import partial
from typing import NoReturn

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import json_value
from app.errors import AppError, not_found, validation_error
from app.models import (
    ActivityEvent as ActivityEventRow,
)
from app.models import (
    Project,
    Tag,
    Task,
    TaskTag,
    User,
    utcnow,
)
from app.schemas.tasks import (
    BulkTaskDelete,
    BulkTaskItem,
    BulkTaskItemResult,
    BulkTaskMove,
    BulkTaskMoveItem,
    BulkTaskOperation,
    BulkTaskRestore,
    BulkTaskResult,
    BulkTaskUndo,
    BulkTaskUpdate,
    BulkTaskUpdateFields,
    BulkTaskUpdateItem,
)
from app.services.authz import has_role, require_project_role
from app.services.notifications import notify_assignees
from app.services.tasks.activity import _record, publish_activity_row
from app.services.tasks.assignees import (
    _plan_patch_assignees,
    _write_task_assignees,
)
from app.services.tasks.core import (
    _eligible_user,
    _lock_task,
    _parent_deleted,
    _recheck_live,
    _validate_status,
)
from app.services.tasks.dependencies import (
    _blocked_snapshot,
    _notify_unblocked,
    _transition_with_dependencies,
)
from app.services.tasks.mutations import _resolve_status_position
from app.services.tasks.positions import _column_locks
from app.services.tasks.reads import _build_read

logger = logging.getLogger("dispatch.tasks.bulk")

MAX_BULK_ITEMS = 100


class _VersionConflict(Exception):
    """Item-local stale expected_version; carries the current version."""

    def __init__(self, current_version: int) -> None:
        super().__init__(f"version conflict at {current_version}")
        self.current_version = current_version


def _check_expected_version(task: Task, expected: int | None) -> None:
    if expected is not None and expected != task.version:
        raise _VersionConflict(task.version)


def _validate_unique_items(items: Iterable[BulkTaskItem]) -> None:
    seen: set[int] = set()
    for item in items:
        if item.task_id in seen:
            raise validation_error(
                "duplicate_task_ids",
                "Each task may appear only once per bulk request.",
                "items",
                f"Task {item.task_id} appears more than once.",
            )
        seen.add(item.task_id)


def _merge_fields(
    base: BulkTaskUpdateFields | None, override: BulkTaskUpdateFields | None
) -> BulkTaskUpdateFields:
    merged: dict[str, object] = {}
    if base is not None:
        merged.update(base.model_dump(exclude_unset=True))
    if override is not None:
        merged.update(override.model_dump(exclude_unset=True))
    return BulkTaskUpdateFields.model_validate(merged)


def _reject_overlapping_tags(data: BulkTaskUpdateFields) -> None:
    added = set(data.add_tag_ids or [])
    removed = set(data.remove_tag_ids or [])
    overlap = sorted(added & removed)
    if overlap:
        raise validation_error(
            "tag_ids_overlap",
            "A tag cannot be added and removed in one bulk item.",
            "add_tag_ids",
            f"Tag ids in both lists: {overlap}.",
        )


async def _resolve_live(db: AsyncSession, project: Project, task_id: int) -> Task:
    """Resolve a live task of *project* (item-level 404 otherwise).

    Project visibility and the member role are already established once for
    the whole request, so an item only checks the task's project, its
    soft-delete/orphan state and takes the row lock -- no per-item authz
    queries.
    """
    candidate = await db.get(Task, task_id)
    if candidate is None or candidate.project_id != project.id:
        raise not_found("Task")
    if candidate.deleted_at is not None or await _parent_deleted(db, candidate):
        raise not_found("Task")
    return await _lock_task(db, candidate.id)


async def _resolve_deleted(db: AsyncSession, project: Project, task_id: int) -> Task:
    """Resolve any task of *project* for restore (item-level 404 otherwise)."""
    candidate = await db.get(Task, task_id)
    if candidate is None or candidate.project_id != project.id:
        raise not_found("Task")
    return await _lock_task(db, candidate.id)


async def _validate_base_fields(
    db: AsyncSession, project: Project, fields: BulkTaskUpdateFields | None
) -> None:
    """Validate the operation-level field set once (request-level 422)."""
    if fields is None:
        return
    data = fields.model_dump(exclude_unset=True)
    if "status_id" in data:
        if data["status_id"] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "status_id",
                "Input should be an integer",
            )
        await _validate_status(db, project, int(data["status_id"]))
    if "priority" in data and data["priority"] is None:
        raise validation_error(
            "validation_error", "Request validation failed.", "priority", "Input should be a string"
        )
    # The full-set path validates per item (it must preserve assignees who
    # lost access); a lone assignee_id keeps the request-level check.
    if "assignee_id" in data and data["assignee_id"] is not None and "assignees" not in data:
        await _eligible_user(db, project, int(data["assignee_id"]), "assignee_id")
    for tag_id in (data.get("add_tag_ids") or []) + (data.get("remove_tag_ids") or []):
        tag = await db.get(Tag, int(tag_id))
        if tag is None or tag.workspace_id != project.workspace_id:
            raise not_found("Tag")
    _reject_overlapping_tags(fields)


async def _apply_update_item(
    db: AsyncSession,
    user: User,
    project: Project,
    item: BulkTaskUpdateItem,
    fields: BulkTaskUpdateFields,
    pending_rows: list[ActivityEventRow],
) -> BulkTaskItemResult:
    task = await _resolve_live(db, project, item.task_id)
    await _recheck_live(db, task)
    _check_expected_version(task, item.expected_version)

    data = fields.model_dump(exclude_unset=True)
    if not data:
        raise validation_error(
            "no_fields",
            "No fields were supplied for this item.",
            "fields",
            "Send at least one field to update.",
        )
    _reject_overlapping_tags(fields)
    changes: dict[str, object] = {}
    undo = BulkTaskUpdateFields()
    rows: list[ActivityEventRow] = []

    def record(field: str, old: object, new: object) -> None:
        changes[field] = [json_value(old), json_value(new)]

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
        after_id=None,
        before_id=None,
        require_top_level=task.parent_task_id is None,
        always=False,
    )
    if target_status.id != task.status_id:
        record("status_id", task.status_id, target_status.id)
        undo.status_id = current_status.id

    assignee_plan = await _plan_patch_assignees(db, project, task, data)
    if assignee_plan is not None:
        membership_changed = list(assignee_plan.wanted.user_ids) != list(assignee_plan.old_ids)
        primary_changed = assignee_plan.wanted.primary_id != assignee_plan.old_primary
        if membership_changed:
            record(
                "assignee_ids",
                list(assignee_plan.old_ids),
                list(assignee_plan.wanted.user_ids),
            )
        if primary_changed:
            record(
                "assignee_id",
                assignee_plan.old_primary,
                assignee_plan.wanted.primary_id,
            )
        if membership_changed or primary_changed:
            # Undo restores the whole set and its primary: a lone assignee_id
            # could not put co-assignees back after a clear.
            undo.assignees = list(assignee_plan.old_ids)
            undo.assignee_id = (
                assignee_plan.old_primary
                if assignee_plan.old_primary in assignee_plan.old_ids
                else (assignee_plan.old_ids[0] if assignee_plan.old_ids else None)
            )
            await _write_task_assignees(db, task, assignee_plan.wanted)
            added_assignees = set(assignee_plan.wanted.user_ids) - set(assignee_plan.old_ids)
            if added_assignees:
                await notify_assignees(
                    db,
                    task=task,
                    project=project,
                    actor=user,
                    user_ids=sorted(added_assignees),
                )

    if "priority" in data:
        if data["priority"] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "priority",
                "Input should be a string",
            )
        if data["priority"] != task.priority:
            record("priority", task.priority, data["priority"])
            undo.priority = task.priority  # type: ignore[assignment]
            task.priority = str(data["priority"])

    if "due_date" in data and data["due_date"] != task.due_date:
        record("due_date", task.due_date, data["due_date"])
        undo.due_date = task.due_date
        task.due_date = data["due_date"]

    if "start_date" in data and data["start_date"] != task.start_date:
        record("start_date", task.start_date, data["start_date"])
        undo.start_date = task.start_date
        task.start_date = data["start_date"]

    for tag_id in sorted(set(data.get("add_tag_ids") or [])):
        tag = await db.get(Tag, int(tag_id))
        if tag is None or tag.workspace_id != task.workspace_id:
            raise not_found("Tag")
        if await db.get(TaskTag, (task.id, tag.id)) is None:
            db.add(TaskTag(task_id=task.id, tag_id=tag.id))
            rows.append(
                await _record(
                    db, task, actor_id=user.id, verb="task.tag_added", changes={"tag_id": tag.id}
                )
            )
            undo.remove_tag_ids = [*(undo.remove_tag_ids or []), tag.id]
    for tag_id in sorted(set(data.get("remove_tag_ids") or [])):
        tag = await db.get(Tag, int(tag_id))
        if tag is None or tag.workspace_id != task.workspace_id:
            raise not_found("Tag")
        link = await db.get(TaskTag, (task.id, tag.id))
        if link is not None:
            await db.delete(link)
            rows.append(
                await _record(
                    db, task, actor_id=user.id, verb="task.tag_removed", changes={"tag_id": tag.id}
                )
            )
            undo.add_tag_ids = [*(undo.add_tag_ids or []), tag.id]

    rows.extend(
        await _transition_with_dependencies(
            db,
            project,
            task,
            current_status,
            target_status,
            new_position=new_position,
            acknowledge=item.acknowledge_blockers is True,
            actor_id=user.id,
        )
    )
    if changes:
        task.version += 1
        rows.insert(
            0,
            await _record(db, task, actor_id=user.id, verb="task.field_changed", changes=changes),
        )
    await db.flush()
    read = await _build_read(db, user, project, task)
    pending_rows.extend(rows)
    return BulkTaskItemResult(
        task_id=item.task_id,
        outcome="success",
        task=read,
        # A no-op item has nothing to revert; emitting an empty undo would
        # make Undo send a no_fields item and report a false failure.
        undo=None
        if not undo.model_fields_set
        else BulkTaskUndo(
            operation="update",
            task_id=task.id,
            expected_version=task.version,
            fields=undo,
        ),
    )


async def _apply_move_item(
    db: AsyncSession,
    user: User,
    project: Project,
    item: BulkTaskMoveItem,
    pending_rows: list[ActivityEventRow],
) -> BulkTaskItemResult:
    task = await _resolve_live(db, project, item.task_id)
    await _recheck_live(db, task)
    _check_expected_version(task, item.expected_version)
    current_status, target_status, position_key = await _resolve_status_position(
        db,
        task,
        project,
        target_status_id=item.status_id,
        after_id=item.after_task_id,
        before_id=item.before_task_id,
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
        acknowledge=item.acknowledge_blockers is True,
        actor_id=user.id,
    )
    task.version += 1
    row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.moved",
        changes={"from_status_id": current_status.id, "to_status_id": target_status.id},
    )
    await db.flush()
    read = await _build_read(db, user, project, task)
    pending_rows.extend([row, *unblocked_rows])
    return BulkTaskItemResult(
        task_id=item.task_id,
        outcome="success",
        task=read,
        # A same-status reorder cannot be undone by a status write (the
        # position would only append), so it carries no undo descriptor.
        undo=None
        if current_status.id == target_status.id
        else BulkTaskUndo(
            operation="update",
            task_id=task.id,
            expected_version=task.version,
            fields=BulkTaskUpdateFields(status_id=current_status.id),
        ),
    )


async def _apply_delete_item(
    db: AsyncSession,
    user: User,
    project: Project,
    item: BulkTaskItem,
    pending_rows: list[ActivityEventRow],
) -> BulkTaskItemResult:
    task = await _resolve_live(db, project, item.task_id)
    await _recheck_live(db, task)
    _check_expected_version(task, item.expected_version)
    # Snapshot first so deleting an already-done blocker cannot emit a
    # spurious unblock notice for a task that was already free.
    unblocked_candidates = await _blocked_snapshot(db, task.id)
    task.deleted_at = utcnow()
    task.version += 1
    row = await _record(db, task, actor_id=user.id, verb="task.deleted", changes=None)
    await db.flush()
    unblocked_rows = await _notify_unblocked(db, unblocked_candidates, actor_id=user.id)
    pending_rows.extend([row, *unblocked_rows])
    return BulkTaskItemResult(
        task_id=item.task_id,
        outcome="success",
        undo=BulkTaskUndo(operation="restore", task_id=task.id),
    )


async def _apply_restore_item(
    db: AsyncSession,
    user: User,
    project: Project,
    item: BulkTaskItem,
    pending_rows: list[ActivityEventRow],
) -> BulkTaskItemResult:
    task = await _resolve_deleted(db, project, item.task_id)
    if task.deleted_at is None:
        raise AppError("not_deleted", "This task is not deleted.", 409)
    if await _parent_deleted(db, task):
        raise AppError("parent_deleted", "The parent task is deleted; restore it first.", 409)
    _check_expected_version(task, item.expected_version)
    task.deleted_at = None
    task.version += 1
    row = await _record(db, task, actor_id=user.id, verb="task.restored", changes=None)
    await db.flush()
    read = await _build_read(db, user, project, task)
    pending_rows.append(row)
    return BulkTaskItemResult(
        task_id=item.task_id,
        outcome="success",
        task=read,
        undo=BulkTaskUndo(operation="delete", task_id=task.id, expected_version=task.version),
    )


async def _prelock_tasks(
    db: AsyncSession,
    project: Project,
    items: Iterable[BulkTaskItem],
    target_status_ids: Iterable[int],
) -> None:
    """Take every row and column lock this request needs in a fixed order.

    Row locks come first, in ascending task id, then the per-column advisory
    locks, in ascending status id (the ordering _column_locks documents).
    That matches the single-task writers' row-then-column order and makes it
    global for the request, so two bulk requests over the same tasks or
    columns cannot acquire them in opposite orders and deadlock. Later
    per-item _lock_task/_column_locks calls re-acquire locks this request
    already holds.
    """
    task_ids = [item.task_id for item in items]
    status_ids = {int(status_id) for status_id in target_status_ids}
    if task_ids:
        rows = await db.execute(
            select(Task.id, Task.status_id)
            .where(Task.project_id == project.id, Task.id.in_(task_ids))
            .order_by(Task.id)
            .with_for_update()
        )
        status_ids.update(int(status_id) for _, status_id in rows.all())
    if status_ids:
        await _column_locks(db, project.id, status_ids)


async def _prelock_or_retry(
    db: AsyncSession,
    project: Project,
    items: Iterable[BulkTaskItem],
    target_status_ids: Iterable[int],
) -> None:
    """Pre-lock, mapping a rare lock abort to a retryable 409 instead of a 500."""
    try:
        await _prelock_tasks(db, project, items, target_status_ids)
    except OperationalError as exc:
        code = _retryable_transaction_code(exc)
        if code is None:
            raise
        raise AppError(
            code,
            "The database aborted the request to resolve a lock conflict; retry.",
            409,
        ) from None


_RETRYABLE_PG_CODES = {"40P01": "deadlock", "40001": "serialization_failure"}


def _retryable_transaction_code(exc: OperationalError) -> str | None:
    """The retryable code for a Postgres deadlock/serialization abort."""
    original = exc.orig
    for attribute in ("pgcode", "sqlstate"):
        code = getattr(original, attribute, None)
        if isinstance(code, str) and code in _RETRYABLE_PG_CODES:
            return _RETRYABLE_PG_CODES[code]
    return None


async def _run_item(
    db: AsyncSession, item: BulkTaskItem, apply: Callable[[], Awaitable[BulkTaskItemResult]]
) -> BulkTaskItemResult:
    try:
        async with db.begin_nested():
            result = await apply()
        return result
    except OperationalError as exc:
        code = _retryable_transaction_code(exc)
        if code is None:
            raise
        # Postgres aborted this item to break a lock cycle. The savepoint
        # rollback restores the transaction, so report a retryable item
        # error instead of failing the whole request with a 500.
        logger.warning(
            "bulk item hit a retryable database abort",
            extra={"task_id": item.task_id, "code": code},
        )
        return BulkTaskItemResult(
            task_id=item.task_id,
            outcome="error",
            code=code,
            message="The database aborted this item to resolve a lock conflict; retry.",
        )
    except _VersionConflict as conflict:
        return BulkTaskItemResult(
            task_id=item.task_id,
            outcome="conflict",
            code="version_conflict",
            message=f"Version conflict: current version is {conflict.current_version}.",
            current_version=conflict.current_version,
        )
    except AppError as exc:
        return BulkTaskItemResult(
            task_id=item.task_id,
            outcome="conflict" if exc.status == 409 else "error",
            code=exc.code,
            message=exc.message,
        )
    except IntegrityError:
        # A concurrent writer won a unique constraint inside this item
        # (for example a tag link); the savepoint rolled back, so report the
        # item instead of failing the whole request.
        logger.warning("bulk item hit an integrity error", extra={"task_id": item.task_id})
        return BulkTaskItemResult(
            task_id=item.task_id,
            outcome="error",
            code="integrity_error",
            message="The change conflicted with another writer; retry.",
        )


def _no_items() -> NoReturn:  # pragma: no cover - schema enforces min_length
    raise validation_error(
        "validation_error", "Request validation failed.", "items", "Send at least one item."
    )


async def bulk_tasks(
    db: AsyncSession, user: User, project_id: int, payload: BulkTaskOperation
) -> BulkTaskResult:
    """Apply one bulk operation to many tasks with per-item outcomes."""
    project, role = await require_project_role(db, user, project_id, "viewer")
    if not has_role(role, "member"):
        raise AppError("forbidden", "You do not have permission to perform this action.", 403)
    if len(payload.items) > MAX_BULK_ITEMS:  # pragma: no cover - schema enforces max
        raise validation_error(
            "too_many_items",
            "Too many tasks in one bulk request.",
            "items",
            f"At most {MAX_BULK_ITEMS} tasks are allowed.",
        )
    _validate_unique_items(payload.items)

    results: list[BulkTaskItemResult] = []
    pending_rows: list[ActivityEventRow] = []

    if isinstance(payload, BulkTaskUpdate):
        await _validate_base_fields(db, project, payload.fields)
        planned = [
            (update_item, _merge_fields(payload.fields, update_item.fields))
            for update_item in payload.items
        ]
        target_status_ids = [
            int(data["status_id"])
            for _, fields in planned
            for data in [fields.model_dump(exclude_unset=True)]
            if data.get("status_id") is not None
        ]
        await _prelock_or_retry(db, project, payload.items, target_status_ids)
        for update_item, fields in planned:
            results.append(
                await _run_item(
                    db,
                    update_item,
                    partial(
                        _apply_update_item,
                        db,
                        user,
                        project,
                        update_item,
                        fields,
                        pending_rows,
                    ),
                )
            )
    elif isinstance(payload, BulkTaskMove):
        await _prelock_or_retry(
            db, project, payload.items, [item.status_id for item in payload.items]
        )
        for move_item in payload.items:
            results.append(
                await _run_item(
                    db,
                    move_item,
                    partial(_apply_move_item, db, user, project, move_item, pending_rows),
                )
            )
    elif isinstance(payload, BulkTaskDelete):
        await _prelock_or_retry(db, project, payload.items, [])
        for delete_item in payload.items:
            results.append(
                await _run_item(
                    db,
                    delete_item,
                    partial(_apply_delete_item, db, user, project, delete_item, pending_rows),
                )
            )
    elif isinstance(payload, BulkTaskRestore):
        await _prelock_or_retry(db, project, payload.items, [])
        for restore_item in payload.items:
            results.append(
                await _run_item(
                    db,
                    restore_item,
                    partial(_apply_restore_item, db, user, project, restore_item, pending_rows),
                )
            )
    else:  # pragma: no cover - discriminated union covers every operation
        _no_items()

    await db.commit()
    for row in pending_rows:
        await publish_activity_row(db, row)

    return BulkTaskResult(
        operation=payload.operation,
        results=results,
        succeeded=sum(1 for result in results if result.outcome == "success"),
        conflicts=sum(1 for result in results if result.outcome == "conflict"),
        failed=sum(1 for result in results if result.outcome == "error"),
    )
