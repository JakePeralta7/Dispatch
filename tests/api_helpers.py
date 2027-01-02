"""Direct-model seeding helpers shared by the Task 4 API tests.

Only tests use these: they create rows without going through the endpoints, so
a test can arrange hidden projects, membership matrices, or an in-use status
that no endpoint would produce.
"""

from __future__ import annotations

import asyncio
import time

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    Board,
    Project,
    ProjectMember,
    ProjectTaskSequence,
    Task,
    TaskStatus,
    User,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.ordering import initial_key, key_between
from app.services.slugs import slugify, unique_project_slug, unique_workspace_slug


def error_identity(body: dict) -> dict:
    """Stable identity of an error body: drop per-request members.

    ``request_id`` is unique per request and ``instance`` is the request
    path, so two otherwise-identical errors from different requests differ
    only in those two members.
    """
    return {key: value for key, value in body.items() if key not in {"request_id", "instance"}}


def error_fields(body: dict) -> set[str]:
    """Field paths carried by the canonical ``errors`` array."""
    return {entry["field"] for entry in body.get("errors") or []}


async def create_user(
    db: AsyncSession,
    username: str,
    *,
    is_instance_admin: bool = False,
    display_name: str | None = None,
) -> User:
    user = User(
        username=username,
        display_name=display_name or username.replace("-", " ").title(),
        password_hash="not-a-real-hash",
        is_instance_admin=is_instance_admin,
    )
    db.add(user)
    await db.commit()
    return user


async def create_workspace(
    db: AsyncSession,
    *,
    name: str = "Workspace",
    slug: str | None = None,
) -> Workspace:
    workspace = Workspace(
        name=name,
        slug=slug or await unique_workspace_slug(db, slugify(name)),
    )
    db.add(workspace)
    await db.commit()
    return workspace


async def add_workspace_member(
    db: AsyncSession, workspace: Workspace, user: User, role: str = "member"
) -> WorkspaceMember:
    member = WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=role)
    db.add(member)
    await db.commit()
    return member


async def create_project(
    db: AsyncSession,
    workspace: Workspace,
    *,
    name: str = "Project",
    key_prefix: str = "DSP",
    slug: str | None = None,
    is_archived: bool = False,
) -> Project:
    project = Project(
        workspace_id=workspace.id,
        name=name,
        slug=slug or await unique_project_slug(db, workspace.id, slugify(name)),
        key_prefix=key_prefix,
        is_archived=is_archived,
    )
    db.add(project)
    await db.commit()
    return project


async def add_project_member(
    db: AsyncSession, project: Project, user: User, role: str = "member"
) -> ProjectMember:
    member = ProjectMember(project_id=project.id, user_id=user.id, role=role)
    db.add(member)
    await db.commit()
    return member


async def create_board(
    db: AsyncSession, project: Project, *, name: str = "Board", is_default: bool = False
) -> Board:
    board = Board(project_id=project.id, name=name, is_default=is_default)
    db.add(board)
    await db.commit()
    return board


async def create_status(
    db: AsyncSession,
    project: Project,
    *,
    name: str = "Todo",
    category: str = "todo",
    is_default: bool = False,
    color: str | None = None,
    wip_limit: int | None = None,
) -> TaskStatus:
    last_key = await db.scalar(
        select(TaskStatus.position_key)
        .where(TaskStatus.project_id == project.id)
        .order_by(TaskStatus.position_key.desc())
        .limit(1)
    )
    status = TaskStatus(
        project_id=project.id,
        name=name,
        category=category,
        color=color,
        wip_limit=wip_limit,
        is_default=is_default,
        position_key=initial_key() if last_key is None else key_between(last_key, None),
    )
    db.add(status)
    await db.commit()
    return status


async def create_sequence(db: AsyncSession, project: Project) -> ProjectTaskSequence:
    sequence = ProjectTaskSequence(project_id=project.id, next_number=1)
    db.add(sequence)
    await db.commit()
    return sequence


async def create_seeded_project(
    db: AsyncSession,
    workspace: Workspace,
    *,
    name: str = "Project",
    key_prefix: str = "DSP",
    slug: str | None = None,
) -> tuple[Project, Board, TaskStatus, TaskStatus, TaskStatus]:
    """A project with Task 4's creation seeds: default board, Todo default
    status, In Progress, Done, and the task-number sequence at 1.

    Tasks 5+ tests arrange through this fixture instead of HTTP project
    creation when the test is not about seeding itself.
    """
    project = await create_project(db, workspace, name=name, key_prefix=key_prefix, slug=slug)
    board = await create_board(db, project, name="Board", is_default=True)
    todo = await create_status(db, project, name="Todo", category="todo", is_default=True)
    doing = await create_status(db, project, name="In Progress", category="in_progress")
    done = await create_status(db, project, name="Done", category="done")
    await create_sequence(db, project)
    return project, board, todo, doing, done


async def create_task(
    db: AsyncSession,
    project: Project,
    status: TaskStatus,
    creator: User,
    *,
    number: int = 1,
    title: str = "Task",
    deleted: bool = False,
) -> Task:
    task = Task(
        project_id=project.id,
        workspace_id=project.workspace_id,
        status_id=status.id,
        task_number=number,
        title=title,
        creator_id=creator.id,
        position_key=initial_key(),
        deleted_at=utcnow() if deleted else None,
    )
    db.add(task)
    await db.commit()
    return task


async def wait_for_lock_waiter(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    query_pattern: str | None = None,
    min_count: int = 1,
    max_wait: float = 15.0,
) -> None:
    """Wait until PostgreSQL observes ``min_count`` blocked backends.

    Polls the real lock state (``pg_locks`` or ``pg_stat_activity`` filtered
    by ``query_pattern``) instead of sleeping a fixed interval, so a test can
    release a blocker only after the competing request actually waits.
    """
    deadline = time.monotonic() + max_wait
    while True:
        async with session_factory() as probe:
            if query_pattern is None:
                waiting = await probe.scalar(
                    text("SELECT count(*) FROM pg_locks WHERE NOT granted")
                )
            else:
                waiting = await probe.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' AND state = 'active' "
                        "AND query ILIKE :pattern"
                    ),
                    {"pattern": query_pattern},
                )
        if int(waiting or 0) >= min_count:
            return
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"timed out waiting for {min_count} lock waiter(s)"
                + (f" matching {query_pattern!r}" if query_pattern else "")
            )
        await asyncio.sleep(0)
