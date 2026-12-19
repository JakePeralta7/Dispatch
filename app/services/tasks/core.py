"""Shared task-engine foundation: project-scoped resolution, row locks,
status/board validation and the common authorization helpers.
"""

from __future__ import annotations

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from app.errors import AppError, forbidden, not_found, validation_error
from app.models import (
    Board,
    Project,
    Task,
    TaskStatus,
    User,
)
from app.services.authz import (
    effective_project_role,
    has_role,
    require_project_role,
)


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
