"""Task engine service: keys, CRUD, fractional moves, subtasks, tags,
watchers, relations and the activity log.

This module owns the SQL, authorization gates and activity recording
that used to live inline in the tasks router; the router now only
translates HTTP requests/responses. Every function here takes an
AsyncSession and the acting User explicitly, so the logic is callable
from tests and future non-HTTP callers without HTTP fixtures.

Visibility is project-scoped on every path: invisible task/project
ids are 404, visible-but-insufficient writes are 403, and viewers are
read-only (except watching/unwatching themselves).

Soft-delete rule (pinned): deleting a parent does not cascade. Subtask
rows keep deleted_at IS NULL but become unreachable while the parent is
deleted -- detail 404s via the parent, list/columns exclude orphans of
deleted parents, and restoring a subtask is 409 while its parent is deleted.
Restoring the parent makes its subtasks reachable again.

Ordering keys are scoped per (project, status): appends, moves and patches
compute one fresh key between the live neighbours in that scope. Every
position-computing path first takes pg_advisory_xact_lock per touched
(project, status) column (ascending status_id when two columns change), so
concurrent writers in one column serialise and can never compute the same
candidate key from snapshots that exclude each other's uncommitted rows.
Neighbours and pool rows are re-read fresh after the locks. Task
numbers come from project_task_sequence under a row lock, so numbers are
sequential per project and never reused, even after deletes.

Activity rows are written in the caller's transaction; the bus publish
happens strictly after commit (see publish_activity_row).
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import String, delete, exists, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from app.activity import record_activity
from app.editor_text import derive_text
from app.errors import AppError, conflict, forbidden, not_found, validation_error
from app.events import ActivityEvent, get_event_bus
from app.models import ActivityEvent as ActivityEventRow
from app.models import (
    Attachment,
    Board,
    Project,
    ProjectTaskSequence,
    Tag,
    Task,
    TaskIdempotency,
    TaskRelation,
    TaskStatus,
    TaskTag,
    TaskWatcher,
    User,
    utcnow,
)
from app.ordering import key_between
from app.schemas.common import Items
from app.schemas.statuses import status_summary
from app.schemas.tasks import (
    ActivityRead,
    BoardColumnRead,
    BoardColumnsRead,
    RelationCreate,
    RelationDirection,
    RelationRead,
    TagCreate,
    TagRead,
    TaskCreate,
    TaskDetailRead,
    TaskKeyRead,
    TaskMove,
    TaskPatch,
    TaskRead,
    activity_read,
    tag_read,
    task_read,
)
from app.schemas.users import user_ref
from app.services.authz import (
    effective_project_role,
    get_accessible_project,
    has_role,
    require_project_role,
    require_workspace_role,
)

_DUE_FILTERS = ("overdue", "today", "week", "none")


# --- shared helpers ----------------------------------------------------------


def _check_version(task: Task, supplied: int | None) -> None:
    # Omitted/null version fails closed as a conflict: callers must send the
    # task's current version (fetch-then-send); omitting it must not silently
    # disable optimistic-concurrency protection.
    if supplied is None or supplied != task.version:
        raise AppError(
            "version_conflict",
            f"Version conflict: current version is {task.version}.",
            409,
            fields={"version": [f"Current version is {task.version}."]},
        )


def _require_role(role: str, minimum: str) -> None:
    if not has_role(role, minimum):
        raise forbidden()


def not_orphan_condition() -> ColumnElement[bool]:
    """Condition excluding tasks whose parent task is soft-deleted."""
    parent = aliased(Task)
    return ~exists(
        select(1).where(parent.id == Task.parent_task_id, parent.deleted_at.is_not(None))
    )


async def _parent_deleted(db: AsyncSession, task: Task) -> bool:
    if task.parent_task_id is None:
        return False
    # Fresh scalar read of the column only: ``db.get`` would return the
    # identity-cached parent loaded during resolution, hiding a delete that
    # committed while this writer waited on the subtask's row lock.
    row = (await db.execute(select(Task.deleted_at).where(Task.id == task.parent_task_id))).first()
    return row is None or row[0] is not None


async def resolve_task(
    db: AsyncSession,
    user: User,
    task_id: int,
    *,
    minimum: str = "viewer",
    allow_deleted: bool = False,
) -> tuple[Task, Project, str]:
    """Resolve a live task through its project (404 invisible/deleted/orphan)."""
    task = await db.get(Task, task_id)
    if task is None:
        raise not_found("Task")
    project, role = await require_project_role(db, user, task.project_id, "viewer")
    if not allow_deleted:
        if task.deleted_at is not None:
            raise not_found("Task")
        if await _parent_deleted(db, task):
            raise not_found("Task")
    _require_role(role, minimum)
    return task, project, role


async def _recheck_live(db: AsyncSession, task: Task) -> None:
    if task.deleted_at is not None or await _parent_deleted(db, task):
        raise not_found("Task")


async def _lock_task(db: AsyncSession, task_id: int) -> Task:
    # populate_existing: the row may have been read earlier in this session
    # (resolution) and changed by the lock holder while we waited; the
    # identity-mapped copy must take the locked row's fresh values, or the
    # version check below would run against stale state.
    task = await db.scalar(
        select(Task)
        .where(Task.id == task_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if task is None:  # pragma: no cover - resolution already found the row
        raise not_found("Task")
    return task


async def _eligible_user(db: AsyncSession, project: Project, user_id: int, field: str) -> User:
    """The target user when they may be assigned/watch: effective access != None."""
    target = await db.get(User, user_id)
    if target is None or await effective_project_role(db, target, project) is None:
        raise validation_error(
            "not_project_member",
            "The user does not have access to this project.",
            field,
            "Only users with access to this project can be assigned or watch its tasks.",
        )
    return target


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


async def _validate_status(
    db: AsyncSession, project: Project, status_id: int, field: str = "status_id"
) -> TaskStatus:
    # populate_existing: always take this read's fresh row values over any
    # identity-cached copy from earlier in the session.
    status = await db.scalar(
        select(TaskStatus)
        .where(TaskStatus.id == status_id)
        .execution_options(populate_existing=True)
    )
    if status is None or status.project_id != project.id:
        raise validation_error(
            "invalid_status",
            "That status does not belong to this project.",
            field,
            "Use a status from this project.",
        )
    return status


async def _resolve_board(db: AsyncSession, project: Project, board_id: int | None) -> Board | None:
    if board_id is not None:
        board = await db.get(Board, board_id)
        if board is None or board.project_id != project.id:
            raise validation_error(
                "invalid_board",
                "That board does not belong to this project.",
                "board_id",
                "Use a board from this project.",
            )
        return board
    return await db.scalar(
        select(Board)
        .where(Board.project_id == project.id)
        .order_by(Board.is_default.desc(), Board.created_at, Board.id)
        .limit(1)
    )


def _derive_description(document: dict[str, object] | None) -> str:
    try:
        return derive_text(document)
    except ValueError:
        raise validation_error(
            "invalid_editor_json",
            "The editor document is invalid.",
            "description_json",
            "Send a valid editor document with an object root.",
        ) from None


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


async def publish_activity_row(row: ActivityEventRow) -> None:
    await get_event_bus().publish_activity(
        ActivityEvent(
            activity_id=row.id,
            verb=row.verb,
            workspace_id=row.workspace_id,
            project_id=row.project_id,
            task_id=row.task_id,
            changes=row.changes,
        )
    )


async def _status_map(db: AsyncSession, project_id: int) -> dict[int, TaskStatus]:
    statuses = (
        await db.scalars(
            select(TaskStatus)
            .where(TaskStatus.project_id == project_id)
            .order_by(TaskStatus.position_key, TaskStatus.id)
        )
    ).all()
    return {status.id: status for status in statuses}


async def _user_map(db: AsyncSession, user_ids: set[int]) -> dict[int, User]:
    if not user_ids:
        return {}
    users = (await db.scalars(select(User).where(User.id.in_(user_ids)))).all()
    return {user.id: user for user in users}


async def _tasks_by_id(db: AsyncSession, task_ids: set[int]) -> dict[int, Task]:
    """Live, non-orphan tasks by id (relation counterparts on detail)."""
    if not task_ids:
        return {}
    tasks = (
        await db.scalars(
            select(Task).where(
                Task.id.in_(task_ids),
                Task.deleted_at.is_(None),
                not_orphan_condition(),
            )
        )
    ).all()
    return {task.id: task for task in tasks}


async def _subtask_counts(db: AsyncSession, task_ids: list[int]) -> dict[int, tuple[int, int]]:
    if not task_ids:
        return {}
    rows = await db.execute(
        select(Task.parent_task_id, TaskStatus.category, func.count())
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .where(Task.parent_task_id.in_(task_ids), Task.deleted_at.is_(None))
        .group_by(Task.parent_task_id, TaskStatus.category)
    )
    counts: dict[int, tuple[int, int]] = {}
    for parent_id, category, count in rows.all():
        assert parent_id is not None  # grouped on the parent id filter itself
        total, done = counts.get(parent_id, (0, 0))
        total += int(count)
        if category == "done":
            done += int(count)
        counts[parent_id] = (total, done)
    return counts


async def _attachment_counts(db: AsyncSession, task_ids: list[int]) -> dict[int, int]:
    """Non-deleted attachment counts for *task_ids* in one grouped query."""
    if not task_ids:
        return {}
    rows = await db.execute(
        select(Attachment.task_id, func.count())
        .where(Attachment.task_id.in_(task_ids), Attachment.deleted_at.is_(None))
        .group_by(Attachment.task_id)
    )
    return {int(task_id): int(count) for task_id, count in rows.all()}


async def _watching_ids(db: AsyncSession, user_id: int, task_ids: list[int]) -> set[int]:
    if not task_ids:
        return set()
    watched = await db.scalars(
        select(TaskWatcher.task_id).where(
            TaskWatcher.user_id == user_id, TaskWatcher.task_id.in_(task_ids)
        )
    )
    return set(watched.all())


async def _tag_ids_by_task(db: AsyncSession, task_ids: list[int]) -> dict[int, list[int]]:
    """Attached tag ids per task (one grouped query, tag-id order)."""
    if not task_ids:
        return {}
    rows = await db.execute(
        select(TaskTag.task_id, TaskTag.tag_id)
        .where(TaskTag.task_id.in_(task_ids))
        .order_by(TaskTag.task_id, TaskTag.tag_id)
    )
    grouped: dict[int, list[int]] = {}
    for task_id, tag_id in rows.all():
        grouped.setdefault(int(task_id), []).append(int(tag_id))
    return grouped


async def _build_reads(
    db: AsyncSession, user: User, project: Project, tasks: list[Task]
) -> list[TaskRead]:
    if not tasks:
        return []
    statuses = await _status_map(db, project.id)
    assignees = await _user_map(
        db, {task.assignee_id for task in tasks if task.assignee_id is not None}
    )
    counts = await _subtask_counts(db, [task.id for task in tasks])
    attachment_counts = await _attachment_counts(db, [task.id for task in tasks])
    tag_ids = await _tag_ids_by_task(db, [task.id for task in tasks])
    watching = await _watching_ids(db, user.id, [task.id for task in tasks])
    reads: list[TaskRead] = []
    for task in tasks:
        status = statuses.get(task.status_id)
        if status is None:  # pragma: no cover - FK guarantees the status exists
            status = await _validate_status(db, project, task.status_id)
        total, done = counts.get(task.id, (0, 0))
        reads.append(
            task_read(
                task,
                status=status,
                assignee=assignees.get(task.assignee_id) if task.assignee_id else None,
                key_prefix=project.key_prefix,
                subtask_total=total,
                subtask_done=done,
                attachment_count=attachment_counts.get(task.id, 0),
                tag_ids=tag_ids.get(task.id, []),
                watching=task.id in watching,
            )
        )
    return reads


async def _build_read(db: AsyncSession, user: User, project: Project, task: Task) -> TaskRead:
    reads = await _build_reads(db, user, project, [task])
    return reads[0]


def _task_key(project: Project, task: Task) -> str:
    return f"{project.key_prefix}-{task.task_number}"


def resolved_relation(
    row: TaskRelation, task_id: int, other: Task, project: Project
) -> RelationRead:
    direction: RelationDirection
    if row.relation == "related":
        direction = "related"
    elif row.task_id == task_id:
        direction = "blocks"
    else:
        direction = "blocked_by"
    return RelationRead(
        id=row.id,
        direction=direction,
        other_task_id=other.id,
        other_key=_task_key(project, other),
        other_title=other.title,
    )


def _parse_int_filter(value: str, field: str) -> int:
    try:
        return int(value)
    except ValueError:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            field,
            "Input should be an integer id.",
        ) from None


def _parse_key_number(key: str, prefix: str) -> int | None:
    """Task number from a rendered key, or None when malformed.

    The prefix match is case-insensitive (dsp-12 resolves DSP-12) and must
    equal this project's key_prefix; the number part must be all digits
    and positive.
    """
    head = prefix + "-"
    candidate = key.strip()
    if len(candidate) <= len(head) or candidate[: len(head)].lower() != head.lower():
        return None
    tail = candidate[len(head) :]
    # ASCII digits only and a bounded length before int(): unbounded tails
    # trip Python's int-string limit and non-ASCII digits (Arabic-Indic,
    # superscripts) pass isdigit() -- both must be the uniform 404, not 500.
    if len(tail) > 10 or not tail.isascii() or not tail.isdigit():
        return None
    number = int(tail)
    return number if number > 0 else None


def _json_value(value: object) -> object:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _check_watcher_permission(role: str, current_user_id: int, target_user_id: int) -> None:
    if target_user_id != current_user_id and not has_role(role, "admin"):
        raise forbidden()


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
        .limit(min(limit, 500))
    )
    return Items(items=[activity_read(event, actor) for event, actor in rows.all()])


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

    description_text = _derive_description(payload.description_json)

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


# --- idempotent task creation -------------------------------------------------
# POST /projects/{id}/tasks accepts an optional Idempotency-Key. The key is
# scoped to (project, caller, endpoint, key) and only ever stored hashed; a
# retry with the same key and fingerprint replays the stored response instead
# of creating a second task or a second task.created activity. The claim row
# is inserted in the SAME transaction as the task, so a validation failure
# rolls the claim back and a corrected retry can succeed.

_IDEMPOTENCY_KEY_MAX_LENGTH = 255
_IDEMPOTENCY_TTL = timedelta(days=7)
#: No real HTTP status: a claimed row carries this until its creator commits.
_IDEMPOTENCY_IN_PROGRESS_STATUS = 0
#: Bound for waiting on the unique index while another transaction holds an
#: uncommitted claim for the same key. A concurrent duplicate must fail fast
#: with 409 idempotency_in_progress instead of blocking until the winner
#: commits and turning into a replay.
_IDEMPOTENCY_CLAIM_LOCK_TIMEOUT_MS = 100
_CREATE_TASK_ENDPOINT = "POST /api/v1/projects/{project_id}/tasks"
#: Exactly the creation-affecting TaskCreate fields, in fingerprint order.
_FINGERPRINT_FIELDS = (
    "title",
    "description_json",
    "status_id",
    "board_id",
    "parent_task_id",
    "priority",
    "assignee_id",
    "due_date",
    "start_date",
    "estimate",
    "custom_fields",
    "after_task_id",
    "before_task_id",
)


@dataclass(frozen=True, slots=True)
class TaskCreateOutcome:
    """A create response: the body plus whether it was replayed."""

    task: TaskRead
    status_code: int
    replayed: bool


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _validate_idempotency_key(key: str) -> None:
    # Deliberately not a FastAPI Header constraint: the contract is 400
    # (idempotency_key_invalid), not the framework's 422.
    if not key.strip() or len(key) > _IDEMPOTENCY_KEY_MAX_LENGTH:
        raise AppError(
            "idempotency_key_invalid",
            f"Idempotency-Key must be a non-empty string of at most "
            f"{_IDEMPOTENCY_KEY_MAX_LENGTH} characters.",
            400,
        )


def _idempotency_scope_hash(project_id: int, user_id: int) -> str:
    """SHA-256 of the canonical (project, caller, endpoint) scope.

    The key hash is the second half of the unique pair, and the token id is
    deliberately absent: rotating a token for the same user still replays.
    """
    return _sha256_hex(
        json.dumps([project_id, user_id, _CREATE_TASK_ENDPOINT], separators=(",", ":"))
    )


def _idempotency_key_hash(key: str) -> str:
    return _sha256_hex(key)


def _task_create_fingerprint(payload: TaskCreate) -> str:
    """SHA-256 over canonical JSON of the creation-affecting fields."""
    canonical = json.dumps(
        payload.model_dump(mode="json", include=set(_FINGERPRINT_FIELDS)),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return _sha256_hex(canonical)


def _is_lock_timeout_error(exc: DBAPIError) -> bool:
    """Whether ``exc`` is PostgreSQL lock_timeout (SQLSTATE 55P03)."""
    return getattr(getattr(exc, "orig", None), "sqlstate", None) == "55P03"


async def _claim_idempotency_row(
    db: AsyncSession,
    *,
    scope_hash: str,
    key_hash: str,
    fingerprint: str,
    now: datetime,
) -> int | None:
    """Insert the in-progress claim row; the winning id or None on conflict.

    A committed conflicting row still makes ``ON CONFLICT DO NOTHING`` return
    no id so the caller replays or reports key reuse. An *uncommitted* row from
    a concurrent transaction would otherwise make this statement wait on the
    unique index until that transaction commits; a short transaction-local
    ``lock_timeout`` turns that in-flight contention into 409
    ``idempotency_in_progress`` while keeping the rest of the transaction's
    setting untouched.
    """
    statement = (
        pg_insert(TaskIdempotency)
        .values(
            scope_hash=scope_hash,
            key_hash=key_hash,
            fingerprint=fingerprint,
            response_status=_IDEMPOTENCY_IN_PROGRESS_STATUS,
            response_body={},
            task_id=None,
            expires_at=now + _IDEMPOTENCY_TTL,
            created_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_task_idempotency_scope_key")
        .returning(TaskIdempotency.id)
    )
    previous_timeout = str(await db.scalar(text("SELECT current_setting('lock_timeout')")) or "0")
    try:
        async with db.begin_nested():
            await db.execute(
                text("SELECT set_config('lock_timeout', :timeout, true)"),
                {"timeout": f"{_IDEMPOTENCY_CLAIM_LOCK_TIMEOUT_MS}ms"},
            )
            claimed = await db.scalar(statement)
    except DBAPIError as exc:
        lock_timeout = _is_lock_timeout_error(exc)
        # The savepoint rolled back; restore the outer transaction's setting
        # before mapping the failure or re-raising the original error.
        await db.execute(
            text("SELECT set_config('lock_timeout', :timeout, true)"),
            {"timeout": previous_timeout},
        )
        if lock_timeout:
            raise _in_progress_error() from None
        raise
    await db.execute(
        text("SELECT set_config('lock_timeout', :timeout, true)"),
        {"timeout": previous_timeout},
    )
    return int(claimed) if claimed is not None else None


async def _read_idempotency_row(
    db: AsyncSession, *, scope_hash: str, key_hash: str
) -> TaskIdempotency | None:
    # populate_existing: a row read before a lock wait must refresh to the
    # state the conflicting transaction committed.
    return await db.scalar(
        select(TaskIdempotency)
        .where(
            TaskIdempotency.scope_hash == scope_hash,
            TaskIdempotency.key_hash == key_hash,
        )
        .execution_options(populate_existing=True)
    )


def _in_progress_error() -> AppError:
    return conflict(
        "idempotency_in_progress",
        "A request with this Idempotency-Key is still in progress; retry later.",
    )


async def _complete_idempotent_create(
    db: AsyncSession,
    user: User,
    project: Project,
    payload: TaskCreate,
    claimed_id: int,
) -> TaskCreateOutcome:
    """Create the task, store the response on the claim, commit once, publish."""
    task, activity_row = await _create_task_flush(db, user, project, payload)
    read = await _build_read(db, user, project, task)
    await db.execute(
        update(TaskIdempotency)
        .where(TaskIdempotency.id == claimed_id)
        .values(
            response_status=201,
            response_body=read.model_dump(mode="json"),
            task_id=task.id,
        )
    )
    await db.commit()
    await publish_activity_row(activity_row)
    return TaskCreateOutcome(task=read, status_code=201, replayed=False)


async def create_task_idempotent(
    db: AsyncSession,
    user: User,
    project_id: int,
    payload: TaskCreate,
    idempotency_key: str | None,
) -> TaskCreateOutcome:
    """Create a task, optionally replaying a stored ``Idempotency-Key`` outcome.

    Without a key this is exactly :func:`create_task`. With a key: validate
    syntax, authorize (member+), then claim the hashed scope/key row with an
    ``INSERT ... ON CONFLICT DO NOTHING`` in the same transaction as the task.
    A lost claim either replays the stored response (same fingerprint), is a
    422 reuse (different fingerprint), a 409 while still in flight, or treats
    an expired row as new.
    """
    if idempotency_key is None:
        created = await create_task(db, user, project_id, payload)
        return TaskCreateOutcome(task=created, status_code=201, replayed=False)

    _validate_idempotency_key(idempotency_key)
    project, _role = await require_project_role(db, user, project_id, "member")
    scope_hash = _idempotency_scope_hash(project.id, user.id)
    key_hash = _idempotency_key_hash(idempotency_key)
    fingerprint = _task_create_fingerprint(payload)

    claimed_id = await _claim_idempotency_row(
        db,
        scope_hash=scope_hash,
        key_hash=key_hash,
        fingerprint=fingerprint,
        now=utcnow(),
    )
    if claimed_id is None:
        row = await _read_idempotency_row(db, scope_hash=scope_hash, key_hash=key_hash)
        if row is not None and row.expires_at <= utcnow():
            # Expired: treat as a new request, discarding the stale row.
            await db.execute(delete(TaskIdempotency).where(TaskIdempotency.id == row.id))
            claimed_id = await _claim_idempotency_row(
                db,
                scope_hash=scope_hash,
                key_hash=key_hash,
                fingerprint=fingerprint,
                now=utcnow(),
            )
            row = (
                None
                if claimed_id is not None
                else await _read_idempotency_row(db, scope_hash=scope_hash, key_hash=key_hash)
            )
        if claimed_id is None:
            if row is None:
                # The conflicting row vanished (concurrent rollback or purge)
                # after our claim lost; the safe answer is a retryable 409.
                raise _in_progress_error()
            if row.fingerprint != fingerprint:
                raise AppError(
                    "idempotency_key_reused",
                    "This Idempotency-Key was already used with a different request.",
                    422,
                )
            if row.response_status == _IDEMPOTENCY_IN_PROGRESS_STATUS:
                raise _in_progress_error()
            return TaskCreateOutcome(
                task=TaskRead.model_validate(row.response_body),
                status_code=row.response_status,
                replayed=True,
            )
    return await _complete_idempotent_create(db, user, project, payload, claimed_id)


async def list_tasks(
    db: AsyncSession,
    user: User,
    project_id: int,
    *,
    status_id: list[int] | None = None,
    status_category: str | None = None,
    assignee_id: str | None = None,
    parent_task_id: str | None = None,
    due: str | None = None,
    tag_id: list[int] | None = None,
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> Items[TaskRead]:
    """List project tasks (viewer+), ordered by (status position, position key)."""
    project, _ = await require_project_role(db, user, project_id, "viewer")
    stmt = (
        select(Task)
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .where(
            Task.project_id == project.id,
            Task.deleted_at.is_(None),
            not_orphan_condition(),
        )
    )
    if status_id:
        stmt = stmt.where(Task.status_id.in_(status_id))
    if status_category is not None:
        if status_category not in ("todo", "in_progress", "done"):
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "status_category",
                "Use one of todo, in_progress, done.",
            )
        stmt = stmt.where(TaskStatus.category == status_category)
    if tag_id:
        tagged = select(TaskTag.task_id).where(TaskTag.tag_id.in_(tag_id))
        stmt = stmt.where(Task.id.in_(tagged))
    if assignee_id is not None:
        wanted = user.id if assignee_id == "me" else _parse_int_filter(assignee_id, "assignee_id")
        stmt = stmt.where(Task.assignee_id == wanted)
    if parent_task_id is not None:
        if parent_task_id == "none":
            stmt = stmt.where(Task.parent_task_id.is_(None))
        else:
            stmt = stmt.where(
                Task.parent_task_id == _parse_int_filter(parent_task_id, "parent_task_id")
            )
    if due is not None:
        if due not in _DUE_FILTERS:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "due",
                "Use one of overdue, today, week, none.",
            )
        today = datetime.now(UTC).date()
        if due == "overdue":
            stmt = stmt.where(Task.due_date < today)
        elif due == "today":
            stmt = stmt.where(Task.due_date == today)
        elif due == "week":
            stmt = stmt.where(Task.due_date >= today, Task.due_date <= today + timedelta(days=7))
        else:
            stmt = stmt.where(Task.due_date.is_(None))
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        key_expr = func.concat(project.key_prefix, "-", func.cast(Task.task_number, String))
        stmt = stmt.where(
            or_(Task.title.ilike(pattern, escape="\\"), key_expr.ilike(pattern, escape="\\"))
        )
    stmt = (
        stmt.order_by(TaskStatus.position_key, Task.position_key, Task.id)
        .offset(offset)
        .limit(min(limit, 500))
    )
    tasks = list((await db.scalars(stmt)).all())
    return Items(items=await _build_reads(db, user, project, tasks))


async def get_task_by_key(db: AsyncSession, user: User, project_id: int, key: str) -> TaskKeyRead:
    """Resolve a rendered task key inside one project (viewer+).

    Invisible projects and missing, malformed, deleted or orphaned keys
    all return the same 404 task_not_found, so key existence never leaks
    across projects. Subtasks are included.
    """

    def missing() -> AppError:
        return AppError("task_not_found", "Task not found.", 404)

    pair = await get_accessible_project(db, user, project_id)
    if pair is None:
        raise missing()
    project, _role = pair
    number = _parse_key_number(key, project.key_prefix)
    if number is None:
        raise missing()
    task = await db.scalar(
        select(Task).where(
            Task.project_id == project.id,
            Task.task_number == number,
            Task.deleted_at.is_(None),
            not_orphan_condition(),
        )
    )
    if task is None:
        raise missing()
    return TaskKeyRead(
        id=task.id,
        key=f"{project.key_prefix}-{task.task_number}",
        title=task.title,
        status_id=task.status_id,
    )


async def get_board_columns(
    db: AsyncSession, user: User, project_id: int, board_id: int
) -> BoardColumnsRead:
    """Board payload (viewer+): ordered statuses with top-level tasks and counts."""
    project, _ = await require_project_role(db, user, project_id, "viewer")
    board = await db.get(Board, board_id)
    if board is None or board.project_id != project.id:
        raise not_found("Board")
    statuses = list(
        (
            await db.scalars(
                select(TaskStatus)
                .where(TaskStatus.project_id == project.id)
                .order_by(TaskStatus.position_key, TaskStatus.id)
            )
        ).all()
    )
    tasks = list(
        (
            await db.scalars(
                select(Task)
                .join(TaskStatus, TaskStatus.id == Task.status_id)
                .where(
                    Task.project_id == project.id,
                    Task.board_id == board.id,
                    Task.parent_task_id.is_(None),
                    Task.deleted_at.is_(None),
                )
                .order_by(TaskStatus.position_key, Task.position_key, Task.id)
            )
        ).all()
    )
    reads = await _build_reads(db, user, project, tasks)
    read_by_id = {read.id: read for read in reads}
    columns: list[BoardColumnRead] = []
    for status in statuses:
        column_tasks = [read_by_id[task.id] for task in tasks if task.status_id == status.id]
        columns.append(
            BoardColumnRead(
                status=status_summary(status),
                wip_limit=status.wip_limit,
                task_count=len(column_tasks),
                tasks=column_tasks,
            )
        )
    return BoardColumnsRead(board_id=board.id, project_id=project.id, columns=columns)


async def get_task(db: AsyncSession, user: User, task_id: int) -> TaskDetailRead:
    """Task detail (viewer+): subtasks, watchers, tags and resolved relations."""
    task, project, _ = await resolve_task(db, user, task_id)
    main = await _build_read(db, user, project, task)

    subtasks = list(
        (
            await db.scalars(
                select(Task)
                .where(
                    Task.parent_task_id == task.id,
                    Task.project_id == project.id,
                    Task.deleted_at.is_(None),
                )
                .order_by(Task.position_key, Task.id)
            )
        ).all()
    )
    subtask_reads = await _build_reads(db, user, project, subtasks)

    watcher_rows = await db.execute(
        select(TaskWatcher.user_id, User)
        .join(User, User.id == TaskWatcher.user_id)
        .where(TaskWatcher.task_id == task.id)
        .order_by(TaskWatcher.user_id)
    )
    watcher_pairs = watcher_rows.all()

    tag_rows = (
        await db.scalars(
            select(Tag)
            .join(TaskTag, TaskTag.tag_id == Tag.id)
            .where(TaskTag.task_id == task.id)
            .order_by(Tag.name, Tag.id)
        )
    ).all()

    relation_rows = (
        await db.scalars(
            select(TaskRelation)
            .where(or_(TaskRelation.task_id == task.id, TaskRelation.related_task_id == task.id))
            .order_by(TaskRelation.id)
        )
    ).all()
    other_ids = {
        row.related_task_id if row.task_id == task.id else row.task_id for row in relation_rows
    }
    others = await _tasks_by_id(db, other_ids)
    relations: list[RelationRead] = []
    for row in relation_rows:
        other_task = others.get(row.related_task_id if row.task_id == task.id else row.task_id)
        if other_task is not None:
            relations.append(resolved_relation(row, task.id, other_task, project))

    return TaskDetailRead(
        **main.model_dump(),
        subtasks=subtask_reads,
        watcher_ids=[user_id for user_id, _ in watcher_pairs],
        watchers=[user_ref(user) for _, user in watcher_pairs],
        tags=[tag_read(tag) for tag in tag_rows],
        relations=relations,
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
        new_description_text = _derive_description(data["description_json"])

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
        await publish_activity_row(row)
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
        await publish_activity_row(row)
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
        await publish_activity_row(row)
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
        await publish_activity_row(activity_row)
    return None


async def create_relation(
    db: AsyncSession, user: User, task_id: int, payload: RelationCreate
) -> RelationRead:
    """Link two tasks in one project (member+); cycles allowed in v1."""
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
    await publish_activity_row(activity_row)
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
    await db.delete(row)
    activity_row = await _record(
        db,
        task,
        actor_id=user.id,
        verb="task.relation_removed",
        changes={"related_task_id": other_task_id, "relation": relation_kind},
    )
    await db.commit()
    await publish_activity_row(activity_row)
    return None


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
