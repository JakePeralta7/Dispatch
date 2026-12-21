"""Goal/OKR and portfolio schemas.

Goals are workspace-scoped objectives and key results. Progress is either
manual (stored 0-100) or computed on read from visible linked projects/tasks;
the response carries the counts that produced it. Portfolios roll up health
from visible linked projects. All list inputs are capped by schema constraints
and the service.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.common import Name100, Name150
from app.vocabularies import (
    GoalKind,
    GoalProgressMode,
    GoalStatus,
    PortfolioHealth,
    ProjectHealth,
)

#: Most projects one goal or portfolio may link.
MAX_GOAL_PROJECTS = 50
MAX_GOAL_TASKS = 200
MAX_PORTFOLIO_PROJECTS = 100
#: Longest goal/portfolio description (chars, trimmed).
DescriptionText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
ProgressValue = Annotated[int, Field(ge=0, le=100)]
PositiveId = Annotated[int, Field(ge=1)]
VersionValue = Annotated[int, Field(ge=1)]


class ProjectRollupRead(BaseModel):
    """One visible linked project with its task counts and derived health."""

    id: int
    name: str
    slug: str
    key_prefix: str
    is_archived: bool
    task_count: int
    completed_tasks: int
    open_tasks: int
    overdue_tasks: int
    completion_percent: int
    health: ProjectHealth


class GoalLinkedTaskRead(BaseModel):
    """One visible linked task with its completion state."""

    id: int
    key: str
    title: str
    project_id: int
    project_name: str
    status_name: str
    completed: bool
    due_date: date | None


class GoalSummaryRead(BaseModel):
    """Goal progress without the per-link lists (list/widget/map views)."""

    id: int
    workspace_id: int
    title: str
    description: str | None
    kind: GoalKind
    parent_goal_id: int | None
    owner_id: int
    owner_display_name: str | None
    status: GoalStatus
    progress_mode: GoalProgressMode
    #: 0-100: stored manual value or computed rollup over visible links.
    progress: int
    #: Number of tasks that fed the rollup (0 for manual goals).
    progress_total: int
    #: Completed tasks that fed the rollup (0 for manual goals).
    progress_completed: int
    linked_project_count: int
    linked_task_count: int
    can_write: bool
    version: int
    created_at: datetime
    updated_at: datetime


class GoalRead(GoalSummaryRead):
    """One goal with its caller-visible linked projects and tasks."""

    linked_projects: list[ProjectRollupRead] = Field(default_factory=list)
    linked_tasks: list[GoalLinkedTaskRead] = Field(default_factory=list)


class GoalCreate(BaseModel):
    title: Name150
    description: DescriptionText | None = None
    kind: GoalKind = "objective"
    parent_goal_id: PositiveId | None = None
    owner_id: PositiveId | None = None
    status: GoalStatus = "not_started"
    progress_mode: GoalProgressMode = "manual"
    progress: ProgressValue = 0
    #: Convenience seeding on create; links are validated and capped.
    project_ids: list[PositiveId] = Field(default_factory=list, max_length=MAX_GOAL_PROJECTS)
    task_ids: list[PositiveId] = Field(default_factory=list, max_length=MAX_GOAL_TASKS)


class GoalPatch(BaseModel):
    title: Name150 | None = None
    description: DescriptionText | None = None
    kind: GoalKind | None = None
    parent_goal_id: PositiveId | None = None
    owner_id: PositiveId | None = None
    status: GoalStatus | None = None
    progress_mode: GoalProgressMode | None = None
    progress: ProgressValue | None = None
    #: When supplied, the stored version must match or it is a 409.
    version: VersionValue | None = None


class PortfolioCreate(BaseModel):
    name: Name100
    description: DescriptionText | None = None
    owner_id: PositiveId | None = None
    project_ids: list[PositiveId] = Field(default_factory=list, max_length=MAX_PORTFOLIO_PROJECTS)


class PortfolioPatch(BaseModel):
    name: Name100 | None = None
    description: DescriptionText | None = None
    owner_id: PositiveId | None = None
    version: VersionValue | None = None


class PortfolioRead(BaseModel):
    """A portfolio summary with its visibility-scoped health rollup."""

    id: int
    workspace_id: int
    name: str
    description: str | None
    owner_id: int
    owner_display_name: str | None
    health: PortfolioHealth
    project_count: int
    task_count: int
    completed_tasks: int
    open_tasks: int
    overdue_tasks: int
    completion_percent: int
    can_write: bool
    version: int
    created_at: datetime
    updated_at: datetime


class PortfolioDetailRead(PortfolioRead):
    """One portfolio with its caller-visible linked project rows."""

    projects: list[ProjectRollupRead] = Field(default_factory=list)


class StrategyMapRead(BaseModel):
    """Workspace strategy overview: goal summaries plus portfolio health."""

    workspace_id: int
    goals: list[GoalSummaryRead] = Field(default_factory=list)
    portfolios: list[PortfolioRead] = Field(default_factory=list)
    generated_at: datetime
