"""Strategy service: goals/OKRs, portfolios, rollups and strategy map.

Visibility is the project-private rule applied to every rollup:

* goals and portfolios are workspace resources: any workspace member may
  read them; non-members get the same 404 as a missing id;
* writers are workspace members (member+) who own the goal/portfolio or are
  workspace admins+; viewers are read-only;
* linked projects/tasks are validated against the caller's visible projects
  on write, and every read filters links through ``visible_project_ids``
  so a hidden project or its task counts never appear in a rollup (progress
  is recomputed over the caller-visible links only).

Optimistic concurrency: goal/portfolio rows carry ``version``; PATCH accepts
an optional expected version (409 ``version_conflict``) and link add/remove
subresources bump it exactly like task assignees.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, forbidden, not_found, validation_error
from app.models import (
    Goal,
    GoalProject,
    GoalTask,
    Portfolio,
    PortfolioProject,
    Project,
    Task,
    TaskStatus,
    User,
    WorkspaceMember,
    utcnow,
)
from app.schemas.common import Items
from app.schemas.goals import (
    MAX_GOAL_PROJECTS,
    MAX_GOAL_TASKS,
    MAX_PORTFOLIO_PROJECTS,
    GoalCreate,
    GoalLinkedTaskRead,
    GoalPatch,
    GoalRead,
    GoalSummaryRead,
    PortfolioCreate,
    PortfolioDetailRead,
    PortfolioPatch,
    PortfolioRead,
    ProjectRollupRead,
    StrategyMapRead,
)
from app.services.authz import (
    effective_workspace_role,
    get_accessible_workspace,
    has_role,
    require_project_role,
    require_workspace_role,
    visible_project_ids,
    workspace_role_for,
)
from app.vocabularies import PortfolioHealth, ProjectHealth

#: Uniform 404 for a missing/hidden/deleted task (same as task reads).
_TASK_NOT_FOUND_MESSAGE = "Task not found."


def _invalid(field: str, detail: str) -> AppError:
    return validation_error("validation_error", "Request validation failed.", field, detail)


def _task_not_found() -> AppError:
    return AppError("task_not_found", _TASK_NOT_FOUND_MESSAGE, 404)


def _unique(values: Sequence[int]) -> list[int]:
    seen: set[int] = set()
    result: list[int] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _percent(completed: int, total: int) -> int:
    return int(round(100 * completed / total)) if total else 0


@dataclass(frozen=True, slots=True)
class ProjectStats:
    task_count: int
    completed_tasks: int
    overdue_tasks: int

    @property
    def open_tasks(self) -> int:
        return self.task_count - self.completed_tasks

    @property
    def completion_percent(self) -> int:
        return _percent(self.completed_tasks, self.task_count)

    @property
    def health(self) -> ProjectHealth:
        if self.task_count == 0:
            return "no_tasks"
        if self.overdue_tasks == 0:
            return "on_track"
        open_tasks = self.open_tasks
        if open_tasks > 0 and self.overdue_tasks * 4 >= open_tasks:
            return "off_track"
        return "at_risk"


@dataclass(frozen=True, slots=True)
class PortfolioStats:
    projects: list[ProjectRollupRead]
    task_count: int
    completed_tasks: int
    open_tasks: int
    overdue_tasks: int

    @property
    def completion_percent(self) -> int:
        return _percent(self.completed_tasks, self.task_count)

    @property
    def health(self) -> PortfolioHealth:
        if not self.projects:
            return "no_projects"
        if self.task_count == 0:
            return "no_tasks"
        if self.overdue_tasks == 0:
            return "on_track"
        if any(project.health == "off_track" for project in self.projects):
            return "off_track"
        # Defensive: the per-project health already flags a quarter-overdue
        # project, but recompute the aggregate ratio so the rule is explicit.
        if self.open_tasks > 0 and self.overdue_tasks * 4 >= self.open_tasks:
            return "off_track"
        return "at_risk"


# --- shared lookups ------------------------------------------------------------


async def _display_names(db: AsyncSession, user_ids: Sequence[int]) -> dict[int, str]:
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.display_name).where(User.id.in_(ids)))
    return {int(user_id): str(name) for user_id, name in rows.all()}


async def _validate_owner(db: AsyncSession, workspace_id: int, owner_id: int) -> int:
    target = await db.get(User, owner_id)
    if target is None or target.is_disabled:
        raise _invalid("owner_id", "That user is not a workspace member.")
    membership_role = await db.scalar(
        select(WorkspaceMember.role).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == owner_id,
        )
    )
    effective = effective_workspace_role(target, membership_role)
    if not has_role(effective, "member"):
        raise _invalid("owner_id", "That user is not a workspace member.")
    return owner_id


async def _validate_parent(
    db: AsyncSession,
    workspace_id: int,
    kind: str,
    parent_goal_id: int | None,
    *,
    goal_id: int | None = None,
) -> None:
    if parent_goal_id is None:
        return
    if goal_id is not None and parent_goal_id == goal_id:
        raise _invalid("parent_goal_id", "A goal cannot be its own parent.")
    if kind != "key_result":
        raise _invalid("parent_goal_id", "Only key results can have a parent objective.")
    parent = await db.get(Goal, parent_goal_id)
    if parent is None or parent.workspace_id != workspace_id or parent.kind != "objective":
        raise _invalid("parent_goal_id", "Use an objective from this workspace.")


async def _accessible_goal(
    db: AsyncSession, user: User, goal_id: int, *, lock: bool = False
) -> tuple[Goal, str]:
    if lock:
        # Lock the row before version/link-cap checks so concurrent writes
        # serialize instead of both reading version N (lost update) or both
        # inserting past a cap / duplicate PK. populate_existing makes a
        # waiting session re-read the post-lock version.
        goal = await db.scalar(
            select(Goal)
            .where(Goal.id == goal_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        goal = await db.get(Goal, goal_id)
    if goal is None:
        raise not_found("Goal")
    workspace = await get_accessible_workspace(db, user, goal.workspace_id)
    if workspace is None:
        raise not_found("Goal")
    role = await workspace_role_for(db, user, goal.workspace_id)
    assert role is not None  # get_accessible_workspace proved membership
    if not has_role(role, "viewer"):
        # A guest ranks below viewer: goals are workspace-wide, so even a
        # project grant does not expose one by id.
        raise not_found("Goal")
    return goal, role


async def _accessible_portfolio(
    db: AsyncSession, user: User, portfolio_id: int, *, lock: bool = False
) -> tuple[Portfolio, str]:
    if lock:
        portfolio = await db.scalar(
            select(Portfolio)
            .where(Portfolio.id == portfolio_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        portfolio = await db.get(Portfolio, portfolio_id)
    if portfolio is None:
        raise not_found("Portfolio")
    workspace = await get_accessible_workspace(db, user, portfolio.workspace_id)
    if workspace is None:
        raise not_found("Portfolio")
    role = await workspace_role_for(db, user, portfolio.workspace_id)
    assert role is not None
    if not has_role(role, "viewer"):
        # Same rule as goals: portfolio data is workspace-wide.
        raise not_found("Portfolio")
    return portfolio, role


def _can_write(user: User, role: str, owner_id: int) -> bool:
    return has_role(role, "member") and (owner_id == user.id or has_role(role, "admin"))


async def _require_link_project(
    db: AsyncSession, user: User, workspace_id: int, project_id: int
) -> Project:
    """A visible, live project in the same workspace the caller can link (member+)."""
    project, _role = await require_project_role(db, user, project_id, "member")
    if project.workspace_id != workspace_id:
        raise not_found("Project")
    return project


async def _require_link_task(db: AsyncSession, user: User, workspace_id: int, task_id: int) -> Task:
    """A visible, live task in the same workspace; invisible/missing is one 404."""
    task = await db.get(Task, task_id)
    if task is None or task.deleted_at is not None:
        raise _task_not_found()
    project = await db.get(Project, task.project_id)
    if project is None or project.deleted_at is not None or project.workspace_id != workspace_id:
        raise _task_not_found()
    pair = await _project_role_pair(db, user, project)
    if pair is None:
        raise _task_not_found()
    role = pair[1]
    if not has_role(role, "member"):
        raise forbidden()
    return task


async def _project_role_pair(
    db: AsyncSession, user: User, project: Project
) -> tuple[Project, str] | None:
    from app.services.authz import get_accessible_project

    return await get_accessible_project(db, user, project.id)


async def _project_links(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    link_model: type[GoalProject] | type[PortfolioProject],
    owner_column: Any,
    owner_ids: Sequence[int],
    *,
    project_scope: Select[int] | None = None,
) -> dict[int, list[Project]]:
    """Visible live linked projects per owner id, ordered by project name."""
    if not owner_ids:
        return {}
    visible = await visible_project_ids(db, user, workspace_id)
    if visible is None:
        return {}
    stmt = (
        select(owner_column, Project)
        .join(Project, Project.id == link_model.project_id)
        .where(
            owner_column.in_(owner_ids),
            Project.workspace_id == workspace_id,
            Project.deleted_at.is_(None),
            Project.id.in_(visible),
        )
    )
    if project_scope is not None:
        stmt = stmt.where(Project.id.in_(project_scope))
    rows = await db.execute(stmt.order_by(owner_column, Project.name, Project.id))
    grouped: dict[int, list[Project]] = {owner_id: [] for owner_id in owner_ids}
    for owner_id, project in rows.all():
        grouped.setdefault(int(owner_id), []).append(project)
    return grouped


async def _project_stats_map(
    db: AsyncSession,
    project_ids: Sequence[int],
    *,
    task_scope: Select[int] | None = None,
) -> dict[int, ProjectStats]:
    ids = sorted(set(project_ids))
    result = {project_id: ProjectStats(0, 0, 0) for project_id in ids}
    if not ids:
        return result
    today = utcnow().date()
    stmt = (
        select(
            Task.project_id,
            func.count(Task.id),
            func.count(Task.id).filter(Task.completed_at.is_not(None)),
            func.count(Task.id).filter(
                and_(
                    Task.completed_at.is_(None),
                    Task.due_date.is_not(None),
                    Task.due_date < today,
                )
            ),
        )
        .where(Task.project_id.in_(ids), Task.deleted_at.is_(None))
        .group_by(Task.project_id)
    )
    if task_scope is not None:
        stmt = stmt.where(Task.id.in_(task_scope))
    rows = await db.execute(stmt)
    for project_id, task_count, completed, overdue in rows.all():
        result[int(project_id)] = ProjectStats(
            task_count=int(task_count),
            completed_tasks=int(completed),
            overdue_tasks=int(overdue),
        )
    return result


async def _rollups(db: AsyncSession, projects: Sequence[Project]) -> list[ProjectRollupRead]:
    stats = await _project_stats_map(db, [project.id for project in projects])
    rollups: list[ProjectRollupRead] = []
    for project in projects:
        item = stats[project.id]
        rollups.append(
            ProjectRollupRead(
                id=project.id,
                name=project.name,
                slug=project.slug,
                key_prefix=project.key_prefix,
                is_archived=project.is_archived,
                task_count=item.task_count,
                completed_tasks=item.completed_tasks,
                open_tasks=item.open_tasks,
                overdue_tasks=item.overdue_tasks,
                completion_percent=item.completion_percent,
                health=item.health,
            )
        )
    return rollups


# --- goal reads ----------------------------------------------------------------


async def _goal_reads(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    goals: Sequence[Goal],
    role: str,
    *,
    project_scope: Select[int] | None = None,
    task_scope: Select[int] | None = None,
) -> list[GoalRead]:
    if not goals:
        return []
    goal_ids = [goal.id for goal in goals]
    names = await _display_names(db, [goal.owner_id for goal in goals])
    project_groups = await _project_links(
        db,
        user,
        workspace_id,
        GoalProject,
        GoalProject.goal_id,
        goal_ids,
        project_scope=project_scope,
    )
    all_projects = [project for group in project_groups.values() for project in group]
    stats = await _project_stats_map(
        db, [project.id for project in all_projects], task_scope=task_scope
    )

    visible = await visible_project_ids(db, user, workspace_id)
    task_groups: dict[int, list[GoalLinkedTaskRead]] = {goal_id: [] for goal_id in goal_ids}
    if visible is not None:
        task_stmt = (
            select(
                GoalTask.goal_id,
                Task.id,
                Task.task_number,
                Task.title,
                Task.completed_at,
                Task.due_date,
                Task.project_id,
                Project.name,
                Project.key_prefix,
                TaskStatus.name,
            )
            .join(Task, Task.id == GoalTask.task_id)
            .join(Project, Project.id == Task.project_id)
            .join(TaskStatus, TaskStatus.id == Task.status_id)
            .where(
                GoalTask.goal_id.in_(goal_ids),
                Task.deleted_at.is_(None),
                Project.deleted_at.is_(None),
                Project.workspace_id == workspace_id,
                Project.id.in_(visible),
            )
        )
        if task_scope is not None:
            task_stmt = task_stmt.where(Task.id.in_(task_scope))
        rows = await db.execute(
            task_stmt.order_by(GoalTask.goal_id, Project.key_prefix, Task.task_number)
        )
        for (
            goal_id,
            task_id,
            task_number,
            title,
            completed_at,
            due_date,
            project_id,
            project_name,
            key_prefix,
            status_name,
        ) in rows.all():
            task_groups.setdefault(int(goal_id), []).append(
                GoalLinkedTaskRead(
                    id=int(task_id),
                    key=f"{key_prefix}-{task_number}",
                    title=str(title),
                    project_id=int(project_id),
                    project_name=str(project_name),
                    status_name=str(status_name),
                    completed=completed_at is not None,
                    due_date=due_date,
                )
            )

    reads: list[GoalRead] = []
    for goal in goals:
        projects = project_groups.get(goal.id, [])
        rollups: list[ProjectRollupRead] = []
        for project in projects:
            item = stats[project.id]
            rollups.append(
                ProjectRollupRead(
                    id=project.id,
                    name=project.name,
                    slug=project.slug,
                    key_prefix=project.key_prefix,
                    is_archived=project.is_archived,
                    task_count=item.task_count,
                    completed_tasks=item.completed_tasks,
                    open_tasks=item.open_tasks,
                    overdue_tasks=item.overdue_tasks,
                    completion_percent=item.completion_percent,
                    health=item.health,
                )
            )
        linked_tasks = task_groups.get(goal.id, [])
        mode = str(goal.progress_mode)
        if mode == "projects":
            progress_total = sum(project.task_count for project in rollups)
            progress_completed = sum(project.completed_tasks for project in rollups)
            progress = _percent(progress_completed, progress_total)
        elif mode == "tasks":
            progress_total = len(linked_tasks)
            progress_completed = sum(1 for task in linked_tasks if task.completed)
            progress = _percent(progress_completed, progress_total)
        else:
            progress = int(goal.progress)
            progress_total = 0
            progress_completed = 0
        reads.append(
            GoalRead(
                id=goal.id,
                workspace_id=goal.workspace_id,
                title=goal.title,
                description=goal.description,
                kind=goal.kind,  # type: ignore[arg-type]  # CHECK-constrained
                parent_goal_id=goal.parent_goal_id,
                owner_id=goal.owner_id,
                owner_display_name=names.get(goal.owner_id),
                status=goal.status,  # type: ignore[arg-type]  # CHECK-constrained
                progress_mode=goal.progress_mode,  # type: ignore[arg-type]
                progress=progress,
                progress_total=progress_total,
                progress_completed=progress_completed,
                linked_project_count=len(rollups),
                linked_task_count=len(linked_tasks),
                linked_projects=rollups,
                linked_tasks=linked_tasks,
                can_write=_can_write(user, role, goal.owner_id),
                version=goal.version,
                created_at=goal.created_at,
                updated_at=goal.updated_at,
            )
        )
    return reads


def _summary_of(goal: GoalRead) -> GoalSummaryRead:
    return GoalSummaryRead.model_validate(
        goal.model_dump(exclude={"linked_projects", "linked_tasks"})
    )


async def _goal_detail(db: AsyncSession, user: User, goal: Goal, role: str) -> GoalRead:
    reads = await _goal_reads(db, user, goal.workspace_id, [goal], role)
    return reads[0]


async def list_goals(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    *,
    kind: str | None = None,
    status: str | None = None,
    owner_id: int | None = None,
    parent_goal_id: int | None = None,
) -> Items[GoalSummaryRead]:
    """Goals of one workspace visible to the caller (workspace members)."""
    workspace, role = await require_workspace_role(db, user, workspace_id, "viewer")
    stmt = select(Goal).where(Goal.workspace_id == workspace.id)
    if kind is not None:
        stmt = stmt.where(Goal.kind == kind)
    if status is not None:
        stmt = stmt.where(Goal.status == status)
    if owner_id is not None:
        stmt = stmt.where(Goal.owner_id == owner_id)
    if parent_goal_id is not None:
        stmt = stmt.where(Goal.parent_goal_id == parent_goal_id)
    goals = (await db.scalars(stmt.order_by(Goal.id))).all()
    reads = await _goal_reads(db, user, workspace.id, goals, role)
    return Items(items=[_summary_of(goal) for goal in reads])


async def get_goal(db: AsyncSession, user: User, goal_id: int) -> GoalRead:
    """One goal with its caller-visible linked projects/tasks."""
    goal, role = await _accessible_goal(db, user, goal_id)
    return await _goal_detail(db, user, goal, role)


# --- goal writes ---------------------------------------------------------------


async def create_goal(
    db: AsyncSession, user: User, workspace_id: int, payload: GoalCreate
) -> GoalRead:
    """Create a goal (workspace member+), optionally seeding links."""
    workspace, role = await require_workspace_role(db, user, workspace_id, "member")
    if payload.progress_mode != "manual" and payload.progress != 0:
        raise _invalid("progress", "Progress is only settable in manual mode.")
    await _validate_parent(db, workspace.id, payload.kind, payload.parent_goal_id)
    owner_id = await _validate_owner(db, workspace.id, payload.owner_id or user.id)
    project_ids = _unique(payload.project_ids)
    task_ids = _unique(payload.task_ids)
    if len(project_ids) > MAX_GOAL_PROJECTS:
        raise _invalid("project_ids", f"At most {MAX_GOAL_PROJECTS} projects per goal.")
    if len(task_ids) > MAX_GOAL_TASKS:
        raise _invalid("task_ids", f"At most {MAX_GOAL_TASKS} tasks per goal.")
    for project_id in project_ids:
        await _require_link_project(db, user, workspace.id, project_id)
    for task_id in task_ids:
        await _require_link_task(db, user, workspace.id, task_id)

    goal = Goal(
        workspace_id=workspace.id,
        parent_goal_id=payload.parent_goal_id,
        owner_id=owner_id,
        title=payload.title,
        description=payload.description,
        kind=payload.kind,
        status=payload.status,
        progress_mode=payload.progress_mode,
        progress=payload.progress,
    )
    db.add(goal)
    await db.flush()
    for project_id in project_ids:
        db.add(GoalProject(goal_id=goal.id, project_id=project_id))
    for task_id in task_ids:
        db.add(GoalTask(goal_id=goal.id, task_id=task_id))
    await db.commit()
    await db.refresh(goal)
    return await _goal_detail(db, user, goal, role)


_NON_NULL_GOAL_FIELDS = ("title", "kind", "owner_id", "status", "progress_mode", "progress")


async def update_goal(db: AsyncSession, user: User, goal_id: int, payload: GoalPatch) -> GoalRead:
    """Patch a goal; a stale version is a 409 and any change bumps the version."""
    goal, role = await _accessible_goal(db, user, goal_id, lock=True)
    if not _can_write(user, role, goal.owner_id):
        raise forbidden()
    data = payload.model_dump(exclude_unset=True)
    if data.get("version") is not None and data["version"] != goal.version:
        raise conflict("version_conflict", "This goal changed on the server; reload and retry.")
    data.pop("version", None)
    for field in _NON_NULL_GOAL_FIELDS:
        if field in data and data[field] is None:
            raise _invalid(field, "This field cannot be null.")

    new_kind = str(data.get("kind", goal.kind))
    if "kind" in data and data["kind"] is not None and data["kind"] != goal.kind:
        if data["kind"] != "objective":
            children = await db.scalar(
                select(func.count()).select_from(Goal).where(Goal.parent_goal_id == goal.id)
            )
            if children:
                raise _invalid("kind", "An objective with key results cannot become a key result.")
    new_parent = data["parent_goal_id"] if "parent_goal_id" in data else goal.parent_goal_id
    await _validate_parent(db, goal.workspace_id, new_kind, new_parent, goal_id=goal.id)

    new_mode = str(data.get("progress_mode", goal.progress_mode))
    if "progress" in data and new_mode != "manual":
        raise _invalid("progress", "Progress is only settable in manual mode.")
    if "owner_id" in data:
        await _validate_owner(db, goal.workspace_id, int(data["owner_id"]))

    changed = False
    for field in (
        "title",
        "description",
        "kind",
        "parent_goal_id",
        "owner_id",
        "status",
        "progress_mode",
        "progress",
    ):
        if field in data and data[field] != getattr(goal, field):
            setattr(goal, field, data[field])
            changed = True
    if changed:
        goal.version += 1
    await db.commit()
    await db.refresh(goal)
    return await _goal_detail(db, user, goal, role)


async def delete_goal(db: AsyncSession, user: User, goal_id: int) -> None:
    """Delete a goal and its links (owner or workspace admin+)."""
    goal, role = await _accessible_goal(db, user, goal_id, lock=True)
    if not _can_write(user, role, goal.owner_id):
        raise forbidden()
    await db.delete(goal)
    await db.commit()


async def link_goal_project(
    db: AsyncSession, user: User, goal_id: int, project_id: int
) -> GoalRead:
    """Link a visible project to a goal (idempotent; bumps version on change)."""
    goal, role = await _accessible_goal(db, user, goal_id, lock=True)
    if not _can_write(user, role, goal.owner_id):
        raise forbidden()
    await _require_link_project(db, user, goal.workspace_id, project_id)
    existing = await db.get(GoalProject, (goal.id, project_id))
    if existing is None:
        count = await db.scalar(
            select(func.count()).select_from(GoalProject).where(GoalProject.goal_id == goal.id)
        )
        if int(count or 0) >= MAX_GOAL_PROJECTS:
            raise _invalid("project_ids", f"At most {MAX_GOAL_PROJECTS} projects per goal.")
        db.add(GoalProject(goal_id=goal.id, project_id=project_id))
        goal.version += 1
        await db.commit()
        await db.refresh(goal)
    return await _goal_detail(db, user, goal, role)


async def unlink_goal_project(db: AsyncSession, user: User, goal_id: int, project_id: int) -> None:
    """Unlink a visible project from a goal (idempotent 204)."""
    goal, role = await _accessible_goal(db, user, goal_id, lock=True)
    if not _can_write(user, role, goal.owner_id):
        raise forbidden()
    await _require_link_project(db, user, goal.workspace_id, project_id)
    existing = await db.get(GoalProject, (goal.id, project_id))
    if existing is not None:
        await db.delete(existing)
        goal.version += 1
        await db.commit()


async def link_goal_task(db: AsyncSession, user: User, goal_id: int, task_id: int) -> GoalRead:
    """Link a visible task to a goal (idempotent; bumps version on change)."""
    goal, role = await _accessible_goal(db, user, goal_id, lock=True)
    if not _can_write(user, role, goal.owner_id):
        raise forbidden()
    await _require_link_task(db, user, goal.workspace_id, task_id)
    existing = await db.get(GoalTask, (goal.id, task_id))
    if existing is None:
        count = await db.scalar(
            select(func.count()).select_from(GoalTask).where(GoalTask.goal_id == goal.id)
        )
        if int(count or 0) >= MAX_GOAL_TASKS:
            raise _invalid("task_ids", f"At most {MAX_GOAL_TASKS} tasks per goal.")
        db.add(GoalTask(goal_id=goal.id, task_id=task_id))
        goal.version += 1
        await db.commit()
        await db.refresh(goal)
    return await _goal_detail(db, user, goal, role)


async def unlink_goal_task(db: AsyncSession, user: User, goal_id: int, task_id: int) -> None:
    """Unlink a visible task from a goal (idempotent 204)."""
    goal, role = await _accessible_goal(db, user, goal_id, lock=True)
    if not _can_write(user, role, goal.owner_id):
        raise forbidden()
    await _require_link_task(db, user, goal.workspace_id, task_id)
    existing = await db.get(GoalTask, (goal.id, task_id))
    if existing is not None:
        await db.delete(existing)
        goal.version += 1
        await db.commit()


# --- portfolios ----------------------------------------------------------------


async def _portfolio_detail(
    db: AsyncSession, user: User, portfolio: Portfolio, role: str
) -> PortfolioDetailRead:
    reads = await _portfolio_reads(db, user, portfolio.workspace_id, [portfolio], role)
    return reads[0]


async def _portfolio_reads(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    portfolios: Sequence[Portfolio],
    role: str,
    *,
    project_scope: Select[int] | None = None,
    task_scope: Select[int] | None = None,
) -> list[PortfolioDetailRead]:
    if not portfolios:
        return []
    ids = [portfolio.id for portfolio in portfolios]
    names = await _display_names(db, [portfolio.owner_id for portfolio in portfolios])
    project_groups = await _project_links(
        db,
        user,
        workspace_id,
        PortfolioProject,
        PortfolioProject.portfolio_id,
        ids,
        project_scope=project_scope,
    )
    all_projects = [project for group in project_groups.values() for project in group]
    stats = await _project_stats_map(
        db, [project.id for project in all_projects], task_scope=task_scope
    )
    reads: list[PortfolioDetailRead] = []
    for portfolio in portfolios:
        projects = project_groups.get(portfolio.id, [])
        rollups: list[ProjectRollupRead] = []
        for project in projects:
            item = stats[project.id]
            rollups.append(
                ProjectRollupRead(
                    id=project.id,
                    name=project.name,
                    slug=project.slug,
                    key_prefix=project.key_prefix,
                    is_archived=project.is_archived,
                    task_count=item.task_count,
                    completed_tasks=item.completed_tasks,
                    open_tasks=item.open_tasks,
                    overdue_tasks=item.overdue_tasks,
                    completion_percent=item.completion_percent,
                    health=item.health,
                )
            )
        task_count = sum(project.task_count for project in rollups)
        completed_tasks = sum(project.completed_tasks for project in rollups)
        pstats = PortfolioStats(
            projects=rollups,
            task_count=task_count,
            completed_tasks=completed_tasks,
            open_tasks=task_count - completed_tasks,
            overdue_tasks=sum(project.overdue_tasks for project in rollups),
        )
        reads.append(
            PortfolioDetailRead(
                id=portfolio.id,
                workspace_id=portfolio.workspace_id,
                name=portfolio.name,
                description=portfolio.description,
                owner_id=portfolio.owner_id,
                owner_display_name=names.get(portfolio.owner_id),
                health=pstats.health,
                project_count=len(rollups),
                task_count=pstats.task_count,
                completed_tasks=pstats.completed_tasks,
                open_tasks=pstats.open_tasks,
                overdue_tasks=pstats.overdue_tasks,
                completion_percent=pstats.completion_percent,
                can_write=_can_write(user, role, portfolio.owner_id),
                version=portfolio.version,
                created_at=portfolio.created_at,
                updated_at=portfolio.updated_at,
                projects=rollups,
            )
        )
    return reads


def _portfolio_summary_of(portfolio: PortfolioDetailRead) -> PortfolioRead:
    return PortfolioRead.model_validate(portfolio.model_dump(exclude={"projects"}))


async def list_portfolios(db: AsyncSession, user: User, workspace_id: int) -> Items[PortfolioRead]:
    """Portfolios of one workspace visible to the caller (workspace members)."""
    workspace, role = await require_workspace_role(db, user, workspace_id, "viewer")
    portfolios = (
        await db.scalars(
            select(Portfolio)
            .where(Portfolio.workspace_id == workspace.id)
            .order_by(Portfolio.name, Portfolio.id)
        )
    ).all()
    reads = await _portfolio_reads(db, user, workspace.id, portfolios, role)
    return Items(items=[_portfolio_summary_of(portfolio) for portfolio in reads])


async def get_portfolio(db: AsyncSession, user: User, portfolio_id: int) -> PortfolioDetailRead:
    portfolio, role = await _accessible_portfolio(db, user, portfolio_id)
    return await _portfolio_detail(db, user, portfolio, role)


async def create_portfolio(
    db: AsyncSession, user: User, workspace_id: int, payload: PortfolioCreate
) -> PortfolioDetailRead:
    workspace, role = await require_workspace_role(db, user, workspace_id, "member")
    owner_id = await _validate_owner(db, workspace.id, payload.owner_id or user.id)
    project_ids = _unique(payload.project_ids)
    if len(project_ids) > MAX_PORTFOLIO_PROJECTS:
        raise _invalid("project_ids", f"At most {MAX_PORTFOLIO_PROJECTS} projects per portfolio.")
    for project_id in project_ids:
        await _require_link_project(db, user, workspace.id, project_id)
    portfolio = Portfolio(
        workspace_id=workspace.id,
        owner_id=owner_id,
        name=payload.name,
        description=payload.description,
    )
    db.add(portfolio)
    await db.flush()
    for project_id in project_ids:
        db.add(PortfolioProject(portfolio_id=portfolio.id, project_id=project_id))
    await db.commit()
    await db.refresh(portfolio)
    return await _portfolio_detail(db, user, portfolio, role)


async def update_portfolio(
    db: AsyncSession, user: User, portfolio_id: int, payload: PortfolioPatch
) -> PortfolioDetailRead:
    portfolio, role = await _accessible_portfolio(db, user, portfolio_id, lock=True)
    if not _can_write(user, role, portfolio.owner_id):
        raise forbidden()
    data = payload.model_dump(exclude_unset=True)
    if data.get("version") is not None and data["version"] != portfolio.version:
        raise conflict(
            "version_conflict", "This portfolio changed on the server; reload and retry."
        )
    data.pop("version", None)
    for field in ("name", "owner_id"):
        if field in data and data[field] is None:
            raise _invalid(field, "This field cannot be null.")
    if "owner_id" in data:
        await _validate_owner(db, portfolio.workspace_id, int(data["owner_id"]))
    changed = False
    for field in ("name", "description", "owner_id"):
        if field in data and data[field] != getattr(portfolio, field):
            setattr(portfolio, field, data[field])
            changed = True
    if changed:
        portfolio.version += 1
    await db.commit()
    await db.refresh(portfolio)
    return await _portfolio_detail(db, user, portfolio, role)


async def delete_portfolio(db: AsyncSession, user: User, portfolio_id: int) -> None:
    portfolio, role = await _accessible_portfolio(db, user, portfolio_id, lock=True)
    if not _can_write(user, role, portfolio.owner_id):
        raise forbidden()
    await db.delete(portfolio)
    await db.commit()


async def link_portfolio_project(
    db: AsyncSession, user: User, portfolio_id: int, project_id: int
) -> PortfolioDetailRead:
    portfolio, role = await _accessible_portfolio(db, user, portfolio_id, lock=True)
    if not _can_write(user, role, portfolio.owner_id):
        raise forbidden()
    await _require_link_project(db, user, portfolio.workspace_id, project_id)
    existing = await db.get(PortfolioProject, (portfolio.id, project_id))
    if existing is None:
        count = await db.scalar(
            select(func.count())
            .select_from(PortfolioProject)
            .where(PortfolioProject.portfolio_id == portfolio.id)
        )
        if int(count or 0) >= MAX_PORTFOLIO_PROJECTS:
            raise _invalid(
                "project_ids",
                f"At most {MAX_PORTFOLIO_PROJECTS} projects per portfolio.",
            )
        db.add(PortfolioProject(portfolio_id=portfolio.id, project_id=project_id))
        portfolio.version += 1
        await db.commit()
        await db.refresh(portfolio)
    return await _portfolio_detail(db, user, portfolio, role)


async def unlink_portfolio_project(
    db: AsyncSession, user: User, portfolio_id: int, project_id: int
) -> None:
    portfolio, role = await _accessible_portfolio(db, user, portfolio_id, lock=True)
    if not _can_write(user, role, portfolio.owner_id):
        raise forbidden()
    await _require_link_project(db, user, portfolio.workspace_id, project_id)
    existing = await db.get(PortfolioProject, (portfolio.id, project_id))
    if existing is not None:
        await db.delete(existing)
        portfolio.version += 1
        await db.commit()


# --- strategy map and dashboard widgets ---------------------------------------


async def strategy_map(db: AsyncSession, user: User, workspace_id: int) -> StrategyMapRead:
    """Every goal summary and portfolio summary of one workspace."""
    workspace, role = await require_workspace_role(db, user, workspace_id, "viewer")
    goals = (
        await db.scalars(select(Goal).where(Goal.workspace_id == workspace.id).order_by(Goal.id))
    ).all()
    portfolios = (
        await db.scalars(
            select(Portfolio)
            .where(Portfolio.workspace_id == workspace.id)
            .order_by(Portfolio.name, Portfolio.id)
        )
    ).all()
    goal_reads = await _goal_reads(db, user, workspace.id, goals, role)
    portfolio_reads = await _portfolio_reads(db, user, workspace.id, portfolios, role)
    return StrategyMapRead(
        workspace_id=workspace.id,
        goals=[_summary_of(goal) for goal in goal_reads],
        portfolios=[_portfolio_summary_of(portfolio) for portfolio in portfolio_reads],
        generated_at=utcnow(),
    )


async def goal_widget_data(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    goal_id: int,
    *,
    project_scope: Select[int] | None = None,
    task_scope: Select[int] | None = None,
) -> GoalSummaryRead | None:
    """One goal summary for a dashboard widget, or None when gone/invisible."""
    goal = await db.get(Goal, goal_id)
    if goal is None or goal.workspace_id != workspace_id:
        return None
    workspace = await get_accessible_workspace(db, user, workspace_id)
    if workspace is None:
        return None
    role = await workspace_role_for(db, user, workspace_id)
    if role is None or not has_role(role, "viewer"):
        # A guest with a project grant must not read workspace-wide goal data
        # through a project-shared dashboard widget.
        return None
    reads = await _goal_reads(
        db,
        user,
        workspace_id,
        [goal],
        role,
        project_scope=project_scope,
        task_scope=task_scope,
    )
    return _summary_of(reads[0]) if reads else None


async def portfolio_widget_data(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    portfolio_id: int,
    *,
    project_scope: Select[int] | None = None,
    task_scope: Select[int] | None = None,
) -> PortfolioRead | None:
    """One portfolio summary for a dashboard widget, or None when gone/invisible."""
    portfolio = await db.get(Portfolio, portfolio_id)
    if portfolio is None or portfolio.workspace_id != workspace_id:
        return None
    workspace = await get_accessible_workspace(db, user, workspace_id)
    if workspace is None:
        return None
    role = await workspace_role_for(db, user, workspace_id)
    if role is None or not has_role(role, "viewer"):
        return None
    reads = await _portfolio_reads(
        db,
        user,
        workspace_id,
        [portfolio],
        role,
        project_scope=project_scope,
        task_scope=task_scope,
    )
    return _portfolio_summary_of(reads[0]) if reads else None
