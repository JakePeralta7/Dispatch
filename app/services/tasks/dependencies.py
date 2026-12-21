"""Finish-to-start dependencies on top of ``TaskRelation``.

A ``blocks`` row is a finish-to-start dependency: ``task_id`` (the blocker)
must reach a done status before ``related_task_id`` (the blocked task) can
start. ``related`` stays purely informational. The module owns the derived
read summaries, cycle prevention, the blocked-transition policy and the
"became unblocked" activity.

Policy (EAB-94):

- Dependencies stay **within one project**. The project-private visibility
  model makes a cross-project dependency either a leak (the target project
  is invisible to some readers) or an unenforceable link (a hidden blocker
  could never be explained when it blocks a move), so cross-project targets
  are rejected with the same uniform validation error regardless of whether
  the caller can see them.
- Soft-deleted tasks and subtasks whose parent is deleted never block.
- A task is blocked while at least one live blocker sits outside a ``done``
  status. Enforcement applies when a task enters an ``in_progress`` status:
  ``off`` ignores blockers, ``warn`` (the default) answers 409
  ``task_blocked_warning`` until the client resends with
  ``acknowledge_blockers=true``, and ``block`` refuses with 409
  ``task_blocked``.
"""

from __future__ import annotations

from typing import NamedTuple

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.errors import AppError
from app.models import ActivityEvent as ActivityEventRow
from app.models import Project, Task, TaskRelation, TaskStatus
from app.services.task_status import apply_status_transition
from app.services.tasks.core import not_orphan_condition

BLOCKS = "blocks"

#: Rendered blocker keys listed in an enforcement error before summarising.
_MAX_LISTED_BLOCKERS = 5


class DependencySummary(NamedTuple):
    """Derived dependency state for one task.

    The counts are what the board/list badges show; the id lists are the
    live edges themselves (blockers of this task and tasks it blocks), read
    by the timeline to draw dependency arrows.
    """

    is_blocked: bool
    blocked_by_count: int
    blocks_count: int
    blocked_by_ids: list[int]
    blocks_ids: list[int]


async def _is_blocked(db: AsyncSession, task_id: int) -> bool:
    """Whether *task_id* has at least one live unfinished blocker."""
    return bool(await _unfinished_blockers(db, task_id))


async def _unfinished_blockers(db: AsyncSession, task_id: int) -> list[Task]:
    """Live blockers of *task_id* whose status category is not done, by id."""
    return list(
        (
            await db.scalars(
                select(Task)
                .join(TaskRelation, TaskRelation.task_id == Task.id)
                .join(TaskStatus, TaskStatus.id == Task.status_id)
                .where(
                    TaskRelation.related_task_id == task_id,
                    TaskRelation.relation == BLOCKS,
                    Task.deleted_at.is_(None),
                    TaskStatus.category != "done",
                    not_orphan_condition(),
                )
                .order_by(Task.id)
            )
        ).all()
    )


async def _dependency_maps(
    db: AsyncSession, task_ids: list[int], project_id: int
) -> dict[int, DependencySummary]:
    """Batched derived dependency summary per task.

    One grouped query per direction; blocked_by counts every live blocker
    (done or not) while is_blocked only counts unfinished ones. The id lists
    are ordered by task id so a payload is deterministic. Both sides are
    pinned to the caller's project: relations are same-project today, and the
    predicate keeps that privacy property local to the read instead of
    trusting every writer/import path forever.
    """
    summary: dict[int, DependencySummary] = {
        task_id: DependencySummary(False, 0, 0, [], []) for task_id in task_ids
    }
    if not task_ids:
        return summary
    blocker_rows = await db.execute(
        select(TaskRelation.related_task_id, TaskStatus.category, TaskRelation.task_id)
        .join(Task, Task.id == TaskRelation.task_id)
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .where(
            TaskRelation.related_task_id.in_(task_ids),
            TaskRelation.relation == BLOCKS,
            Task.project_id == project_id,
            Task.deleted_at.is_(None),
            not_orphan_condition(),
        )
        .order_by(TaskRelation.related_task_id, TaskRelation.task_id)
    )
    blocked: dict[int, bool] = {}
    counts: dict[int, int] = {}
    blocked_by_ids: dict[int, list[int]] = {}
    for blocked_task_id, category, blocker_task_id in blocker_rows.all():
        blocked_task_id = int(blocked_task_id)
        counts[blocked_task_id] = counts.get(blocked_task_id, 0) + 1
        blocked_by_ids.setdefault(blocked_task_id, []).append(int(blocker_task_id))
        if category != "done":
            blocked[blocked_task_id] = True
    blocking_rows = await db.execute(
        select(TaskRelation.task_id, TaskRelation.related_task_id)
        .join(Task, Task.id == TaskRelation.related_task_id)
        .where(
            TaskRelation.task_id.in_(task_ids),
            TaskRelation.relation == BLOCKS,
            Task.project_id == project_id,
            Task.deleted_at.is_(None),
            not_orphan_condition(),
        )
        .order_by(TaskRelation.task_id, TaskRelation.related_task_id)
    )
    blocks_counts: dict[int, int] = {}
    blocks_ids: dict[int, list[int]] = {}
    for blocker_task_id, blocked_task_id in blocking_rows.all():
        blocker_task_id = int(blocker_task_id)
        blocks_counts[blocker_task_id] = blocks_counts.get(blocker_task_id, 0) + 1
        blocks_ids.setdefault(blocker_task_id, []).append(int(blocked_task_id))
    for task_id in task_ids:
        summary[task_id] = DependencySummary(
            blocked.get(task_id, False),
            counts.get(task_id, 0),
            blocks_counts.get(task_id, 0),
            blocked_by_ids.get(task_id, []),
            blocks_ids.get(task_id, []),
        )
    return summary


async def _would_create_cycle(db: AsyncSession, blocker_id: int, blocked_id: int) -> bool:
    """Whether adding ``blocker_id -> blocked_id`` closes a blocks cycle.

    Reachability runs ``blocked_id -> ... -> blocker_id`` over existing
    ``blocks`` edges (UNION deduplicates, so pre-existing cyclic data cannot
    loop forever).
    """
    if blocker_id == blocked_id:
        return True
    found = await db.scalar(
        text(
            "WITH RECURSIVE reach(id) AS ("
            "  SELECT relation.related_task_id FROM task_relation AS relation"
            "  JOIN task ON task.id = relation.task_id"
            "  WHERE relation.task_id = :start AND relation.relation = 'blocks'"
            "  AND task.deleted_at IS NULL"
            "  UNION"
            "  SELECT relation.related_task_id FROM task_relation AS relation"
            "  JOIN reach ON relation.task_id = reach.id"
            "  JOIN task ON task.id = relation.task_id"
            "  WHERE relation.relation = 'blocks' AND task.deleted_at IS NULL"
            ") SELECT 1 FROM reach WHERE id = :target LIMIT 1"
        ),
        {"start": blocked_id, "target": blocker_id},
    )
    return found is not None


def _blocked_error(project: Project, blockers: list[Task], *, warning: bool) -> AppError:
    keys = [f"{project.key_prefix}-{task.task_number}" for task in blockers]
    listed = ", ".join(keys[:_MAX_LISTED_BLOCKERS])
    if len(keys) > _MAX_LISTED_BLOCKERS:
        listed += f" and {len(keys) - _MAX_LISTED_BLOCKERS} more"
    if warning:
        return AppError(
            "task_blocked_warning",
            f"This task is blocked by unfinished dependencies: {listed}. "
            "Resend with acknowledge_blockers=true to start it anyway.",
            409,
            fields={"blocked_by": keys},
        )
    return AppError(
        "task_blocked",
        f"This task is blocked by unfinished dependencies: {listed}.",
        409,
        fields={"blocked_by": keys},
    )


async def _enforce_blocked_transition(
    db: AsyncSession,
    project: Project,
    task: Task,
    *,
    acknowledge: bool,
) -> None:
    """Apply the project's dependency policy for a move into in-progress.

    Callers invoke this only when the status category actually changes to
    ``in_progress``; ``off`` never looks at blockers.
    """
    policy = project.dependency_enforcement
    if policy == "off":
        return
    blockers = await _unfinished_blockers(db, task.id)
    if not blockers:
        return
    if policy == "block":
        raise _blocked_error(project, blockers, warning=False)
    if not acknowledge:
        raise _blocked_error(project, blockers, warning=True)


async def _record_unblocked(
    db: AsyncSession, blocked: Task, *, actor_id: int | None
) -> ActivityEventRow | None:
    """Record one ``task.unblocked`` row when *blocked* has no unfinished blocker."""
    if await _is_blocked(db, blocked.id):
        return None
    return await record_activity(
        db,
        workspace_id=blocked.workspace_id,
        project_id=blocked.project_id,
        task_id=blocked.id,
        actor_id=actor_id,
        verb="task.unblocked",
        changes=None,
    )


async def _blocked_snapshot(db: AsyncSession, blocker_id: int) -> set[int]:
    """Blocked task ids behind *blocker_id* that are blocked right now.

    The candidate rows are locked in id order for the rest of the
    transaction: concurrent completions of two different blockers of the
    same task then serialise, so exactly one of them observes "blocked
    before" and emits the unblock event instead of both seeing the other
    blocker as unfinished and emitting none.
    """
    candidate_ids = (
        await db.scalars(
            select(TaskRelation.related_task_id)
            .where(TaskRelation.task_id == blocker_id, TaskRelation.relation == BLOCKS)
            .order_by(TaskRelation.related_task_id)
        )
    ).all()
    if not candidate_ids:
        return set()
    locked_ids = (
        await db.scalars(
            select(Task.id)
            .where(Task.id.in_([int(value) for value in candidate_ids]), Task.deleted_at.is_(None))
            .order_by(Task.id)
            .with_for_update()
        )
    ).all()
    return {int(task_id) for task_id in locked_ids if await _is_blocked(db, int(task_id))}


async def _notify_unblocked(
    db: AsyncSession, blocked_ids: set[int], *, actor_id: int | None
) -> list[ActivityEventRow]:
    """Record one ``task.unblocked`` row for each now-free task in *blocked_ids*."""
    rows: list[ActivityEventRow] = []
    for blocked_id in sorted(blocked_ids):
        blocked = await db.get(Task, blocked_id)
        if blocked is None or blocked.deleted_at is not None:
            continue
        row = await _record_unblocked(db, blocked, actor_id=actor_id)
        if row is not None:
            rows.append(row)
    return rows


async def _transition_with_dependencies(
    db: AsyncSession,
    project: Project,
    task: Task,
    current_status: TaskStatus,
    target_status: TaskStatus,
    *,
    new_position: str | None = None,
    acknowledge: bool = False,
    actor_id: int | None,
) -> list[ActivityEventRow]:
    """Apply one status transition with the dependency policy and unblock hooks.

    The single entry point for every status writer (PATCH/move today; bulk
    operations and recurrence materialisation call it too once merged):
    it enforces the project policy when the task enters an in-progress
    status and records the unblock notices when it enters done. Returns the
    unblock activity rows for the caller to publish after commit.
    """
    if target_status.category == "in_progress" and current_status.category != "in_progress":
        await _enforce_blocked_transition(db, project, task, acknowledge=acknowledge)
    snapshot: set[int] = set()
    if current_status.category != "done" and target_status.category == "done":
        snapshot = await _blocked_snapshot(db, task.id)
    apply_status_transition(task, current_status, target_status, new_position=new_position)
    if not snapshot:
        return []
    return await _notify_unblocked(db, snapshot, actor_id=actor_id)
