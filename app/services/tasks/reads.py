"""Read models and read endpoints: batched task reads, listing, board
columns, detail and key lookup.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import String, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, not_found, validation_error
from app.models import (
    Attachment,
    Board,
    Project,
    Tag,
    Task,
    TaskAssignee,
    TaskRelation,
    TaskStatus,
    TaskTag,
    TaskWatcher,
    User,
)
from app.schemas.common import Items
from app.schemas.custom_fields import TaskFieldQuery
from app.schemas.statuses import status_summary
from app.schemas.tasks import (
    BoardColumnRead,
    BoardColumnsRead,
    RelationDirection,
    RelationRead,
    TaskDetailRead,
    TaskKeyRead,
    TaskRead,
    tag_read,
    task_read,
)
from app.schemas.users import user_ref
from app.services.approval_queries import approval_summaries, load_approval
from app.services.authz import (
    get_accessible_project,
    require_project_role,
    visible_project_id_select,
)
from app.services.custom_fields import apply_task_field_query, task_values_map
from app.services.pagination import MAX_PAGE_SIZE
from app.services.task_grouping import apply_grouping
from app.services.task_queries import apply_due_filter, apply_task_list_filters, apply_task_sort
from app.services.tasks.assignees import _assignee_reads_by_task
from app.services.tasks.core import (
    _validate_status,
    not_orphan_condition,
    resolve_task,
)
from app.services.tasks.dependencies import DependencySummary, _dependency_maps
from app.services.time_totals import task_time_totals
from app.services.users import users_by_id
from app.vocabularies import TASK_CATEGORIES


async def _status_map(db: AsyncSession, project_id: int) -> dict[int, TaskStatus]:
    statuses = (
        await db.scalars(
            select(TaskStatus)
            .where(TaskStatus.project_id == project_id)
            .order_by(TaskStatus.position_key, TaskStatus.id)
        )
    ).all()
    return {status.id: status for status in statuses}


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
    assignees = await users_by_id(
        db, {task.assignee_id for task in tasks if task.assignee_id is not None}
    )
    assignee_sets = await _assignee_reads_by_task(db, [task.id for task in tasks])
    counts = await _subtask_counts(db, [task.id for task in tasks])
    attachment_counts = await _attachment_counts(db, [task.id for task in tasks])
    tag_ids = await _tag_ids_by_task(db, [task.id for task in tasks])
    watching = await _watching_ids(db, user.id, [task.id for task in tasks])
    field_values = await task_values_map(db, [task.id for task in tasks])
    dependencies = await _dependency_maps(db, [task.id for task in tasks], project.id)
    approvals = await approval_summaries(db, user.id, [task.id for task in tasks])
    time_totals = await task_time_totals(db, [task.id for task in tasks])
    reads: list[TaskRead] = []
    for task in tasks:
        status = statuses.get(task.status_id)
        if status is None:  # pragma: no cover - FK guarantees the status exists
            status = await _validate_status(db, project, task.status_id)
        total, done = counts.get(task.id, (0, 0))
        dependency = dependencies.get(task.id) or DependencySummary(False, 0, 0, [], [])
        approval = approvals[task.id]
        reads.append(
            task_read(
                task,
                status=status,
                assignee=assignees.get(task.assignee_id) if task.assignee_id else None,
                key_prefix=project.key_prefix,
                assignees=assignee_sets.get(task.id, []),
                subtask_total=total,
                subtask_done=done,
                attachment_count=attachment_counts.get(task.id, 0),
                time_tracked_seconds=time_totals.get(task.id, 0),
                tag_ids=tag_ids.get(task.id, []),
                watching=task.id in watching,
                approval_state=approval.state,
                approval_pending=approval.pending,
                approval_approver_ids=approval.approver_ids,
                my_approval_decision=approval.my_decision,
                custom_field_values=field_values.get(task.id, []),
                is_blocked=dependency.is_blocked,
                blocked_by_count=dependency.blocked_by_count,
                blocks_count=dependency.blocks_count,
                blocked_by_task_ids=dependency.blocked_by_ids,
                blocks_task_ids=dependency.blocks_ids,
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
    priority: list[str] | None = None,
    due_before: date | None = None,
    due_after: date | None = None,
    start_before: date | None = None,
    start_after: date | None = None,
    created_by: str | None = None,
    watcher: str | None = None,
    completed: bool | None = None,
    is_milestone: bool | None = None,
    approval_state: list[str] | None = None,
    approver_id: str | None = None,
    sort: str | None = None,
    group_by: str | None = None,
    field_query: TaskFieldQuery | None = None,
    limit: int = 100,
    offset: int = 0,
) -> Items[TaskRead]:
    """List project tasks (viewer+), filtered and optionally sorted server-side.

    The default order stays (status position, position key, id); ``sort``
    accepts ``field:asc|desc`` and always appends the task id as a stable
    tiebreak. Date-range bounds are inclusive; ``completed`` reads the
    ``completed_at`` stamp owned by the status transition service.
    ``field_query`` adds typed custom-field filters and an exclusive field sort.
    ``group_by`` (status, assignee, priority, due_date or field:<id>) only
    reorders rows so groups are contiguous; the response shape is unchanged.
    """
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
    stmt = apply_task_list_filters(
        stmt,
        project=project,
        user_id=user.id,
        status_id=status_id,
        status_category=status_category,
        assignee_id=assignee_id,
        parent_task_id=parent_task_id,
        due=due,
        tag_id=tag_id,
        q=q,
        priority=priority,
        due_before=due_before,
        due_after=due_after,
        start_before=start_before,
        start_after=start_after,
        created_by=created_by,
        watcher=watcher,
        completed=completed,
        is_milestone=is_milestone,
        approval_state=approval_state,
        approver_id=approver_id,
    )
    stmt = await apply_grouping(db, project.id, stmt, group_by)
    query = field_query or TaskFieldQuery()
    stmt = await apply_task_field_query(db, project.id, stmt, query, default_sort=sort)
    if query.custom_sort is None:
        stmt = apply_task_sort(stmt, sort)
    stmt = stmt.offset(offset).limit(min(limit, MAX_PAGE_SIZE))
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
    task, project, role = await resolve_task(db, user, task_id)
    main = await _build_read(db, user, project, task)
    approval = await load_approval(db, task, user=user, role=role)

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
        approval=approval,
    )





async def list_my_tasks(
    db: AsyncSession,
    user: User,
    *,
    status_category: str | None = None,
    due: str | None = None,
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> Items[TaskRead]:
    """List tasks assigned to the current user across projects they can see.

    Visibility is enforced by the cross-workspace project id select (deleted
    projects/workspaces excluded). Only tasks assigned to the caller as the
    primary or a co-assignee are returned. Deleted/orphaned tasks are
    excluded. Ordering is stable: due date ascending (unset last), then
    updated_at descending, then task id descending.
    """
    assigned = exists(
        select(1).where(TaskAssignee.task_id == Task.id, TaskAssignee.user_id == user.id)
    )
    stmt = (
        select(Task, Project)
        .join(Project, Project.id == Task.project_id)
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .where(
            Task.deleted_at.is_(None),
            not_orphan_condition(),
            Project.deleted_at.is_(None),
            Task.project_id.in_(visible_project_id_select(user)),
            or_(Task.assignee_id == user.id, assigned),
        )
    )
    if status_category is not None:
        if status_category not in TASK_CATEGORIES:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "status_category",
                "Use one of " + ", ".join(TASK_CATEGORIES) + ".",
            )
        stmt = stmt.where(TaskStatus.category == status_category)
    stmt = apply_due_filter(stmt, due)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        key_expr = func.concat(Project.key_prefix, "-", func.cast(Task.task_number, String))
        stmt = stmt.where(
            or_(Task.title.ilike(pattern, escape="\\"), key_expr.ilike(pattern, escape="\\"))
        )
    stmt = stmt.order_by(Task.due_date.asc().nulls_last(), Task.updated_at.desc(), Task.id.desc())
    stmt = stmt.offset(offset).limit(min(limit, MAX_PAGE_SIZE))
    rows = (await db.execute(stmt)).all()
    if not rows:
        return Items(items=[])

    # Build reads grouped by project to reuse the batched single-project
    # builder (no N+1 per task; fixed queries per distinct project in page).
    by_project: dict[int, list[Task]] = {}
    projects: dict[int, Project] = {}
    for task, project in rows:
        by_project.setdefault(project.id, []).append(task)
        projects[project.id] = project
    reads_by_id: dict[int, TaskRead] = {}
    for project_id, project_tasks in by_project.items():
        for read in await _build_reads(db, user, projects[project_id], project_tasks):
            reads_by_id[read.id] = read
    # Preserve the page order.
    items = [reads_by_id[task.id] for task, _project in rows if task.id in reads_by_id]
    return Items(items=items)
