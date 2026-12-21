"""Dashboard models: filters, saved dashboards, widgets and report results.

Filters are stored as one validated object per dashboard; every widget runs
inside that scope. Widget ``config`` stays a JSON object on purpose: the
widget model is extensible (a new kind adds a literal, a config validator in
app.services.dashboards and a UI renderer), and the API documents each kind's
keys instead of freezing them into one union that every client must know.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.models import Dashboard, DashboardWidget
from app.schemas.common import Name100
from app.schemas.goals import GoalSummaryRead, PortfolioRead
from app.vocabularies import DashboardSharing, DashboardWidgetKind, TaskPriority

#: Most widgets one dashboard may carry.
MAX_WIDGETS = 20
#: Most projects one dashboard filter may pin (the empty list means "every
#: project in the workspace the caller can see").
MAX_FILTER_PROJECTS = 50
#: Longest dashboard description (chars, trimmed).
DescriptionText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class DashboardFilters(BaseModel):
    """One dashboard's reporting scope.

    ``project_ids`` empty means every project of the dashboard's workspace
    the caller can see; explicit ids are always intersected with visibility,
    and the date range bounds due dates (completion bounds completed_at
    instead). ``timezone`` is an IANA name driving completion buckets and
    "today" for overdue/upcoming.
    """

    project_ids: list[int] = Field(default_factory=list)
    status_ids: list[int] = Field(default_factory=list)
    assignee_ids: list[int] = Field(default_factory=list)
    priority: list[TaskPriority] = Field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None
    include_subtasks: bool = False
    timezone: str = "UTC"


class DashboardWidgetCreate(BaseModel):
    kind: DashboardWidgetKind
    title: Name100 | None = None
    config: dict[str, object] = Field(default_factory=dict)
    #: Zero-based insertion index; omitted appends.
    position: int | None = Field(default=None, ge=0)


class DashboardWidgetPatch(BaseModel):
    title: Name100 | None = None
    config: dict[str, object] | None = None
    position: int | None = Field(default=None, ge=0)
    #: When supplied, the stored widget version must match or it is a 409.
    version: int | None = Field(default=None, ge=1)


class DashboardWidgetRead(BaseModel):
    id: int
    dashboard_id: int
    kind: DashboardWidgetKind
    title: str
    config: dict[str, object]
    position_key: str
    version: int
    created_at: datetime
    updated_at: datetime


class DashboardCreate(BaseModel):
    name: Name100
    description: DescriptionText | None = None
    project_id: int | None = None
    sharing: DashboardSharing = "private"
    filters: DashboardFilters = Field(default_factory=DashboardFilters)
    #: Convenience: seed the dashboard with ordered widgets in one request.
    widgets: list[DashboardWidgetCreate] = Field(default_factory=list)


class DashboardPatch(BaseModel):
    name: Name100 | None = None
    description: DescriptionText | None = None
    project_id: int | None = None
    sharing: DashboardSharing | None = None
    filters: DashboardFilters | None = None
    #: When supplied, the stored version must match or it is a 409.
    version: int | None = Field(default=None, ge=1)


class DashboardRead(BaseModel):
    id: int
    workspace_id: int
    project_id: int | None
    name: str
    description: str | None
    sharing: DashboardSharing
    filters: DashboardFilters
    owner_id: int
    owner_display_name: str | None
    #: The caller's default for this dashboard's workspace (never stored).
    is_default: bool
    #: Whether the caller may edit it (owner or admin+ of the sharing scope).
    can_write: bool
    version: int
    widget_count: int
    created_at: datetime
    updated_at: datetime


class DashboardDetailRead(DashboardRead):
    widgets: list[DashboardWidgetRead]


# --- widget results ---------------------------------------------------------


class BreakdownBucket(BaseModel):
    """One count-by group; ``key`` is the raw group id (null = unassigned)."""

    key: str | None
    label: str
    count: int


class CompletionPoint(BaseModel):
    """Completed tasks in one interval bucket (bucket = its first day)."""

    bucket: date
    completed: int


class OverdueTask(BaseModel):
    id: int
    key: str
    title: str
    project_id: int
    project_name: str
    due_date: date
    status_name: str
    assignee_names: list[str]


class OverdueData(BaseModel):
    mode: Literal["overdue", "upcoming"]
    overdue_count: int
    upcoming_count: int
    tasks: list[OverdueTask]


class TimeRow(BaseModel):
    """Tracked time per group (user or project) over readable entries."""

    key: str | None
    label: str
    total_seconds: int
    entry_count: int


class WorkloadRow(BaseModel):
    """Per-person load over open tasks; null user_id is the unassigned row.

    Capacity fields (E20) mirror the workspace workload settings: the
    effective weekly capacity, the capacity projected over the widget's date
    range (null when no full range is pinned), and whether the estimate total
    exceeds it. Unassigned rows carry null capacity and never flag over.
    """

    user_id: int | None
    display_name: str
    open_tasks: int
    #: Sum of task estimates, or null when the widget disables estimates.
    estimate_total: int | None
    overdue_tasks: int
    next_due_date: date | None
    weekly_capacity: int | None = None
    capacity_total: int | None = None
    over_capacity: bool = False


class WidgetDataRead(BaseModel):
    """One widget's computed result.

    ``kind`` selects which section is populated: count -> ``buckets``,
    completion -> ``completion``, overdue -> ``overdue``, workload ->
    ``workload``, time -> ``time``. ``total`` is the widget's headline
    number (for count by assignee it is distinct tasks, not the bucket sum;
    for time it is tracked seconds).
    """

    widget_id: int | None
    kind: DashboardWidgetKind
    title: str
    total: int | None = None
    buckets: list[BreakdownBucket] = Field(default_factory=list)
    completion: list[CompletionPoint] = Field(default_factory=list)
    overdue: OverdueData | None = None
    workload: list[WorkloadRow] = Field(default_factory=list)
    #: kind=goal: the targeted goal summary (null when gone/invisible).
    goal: GoalSummaryRead | None = None
    #: kind=portfolio: the targeted portfolio summary (null when gone/invisible).
    portfolio: PortfolioRead | None = None
    time: list[TimeRow] = Field(default_factory=list)


class DashboardDataRead(BaseModel):
    """Every widget of a dashboard evaluated against one resolved scope."""

    dashboard_id: int | None
    name: str
    workspace_id: int | None
    #: The projects actually aggregated (visibility already applied).
    project_ids: list[int]
    filters: DashboardFilters
    widgets: list[WidgetDataRead]
    generated_at: datetime


def widget_read(widget: DashboardWidget) -> DashboardWidgetRead:
    return DashboardWidgetRead(
        id=widget.id,
        dashboard_id=widget.dashboard_id,
        kind=widget.kind,  # type: ignore[arg-type]  # CHECK-constrained
        title=widget.title,
        config=dict(widget.config or {}),
        position_key=widget.position_key,
        version=widget.version,
        created_at=widget.created_at,
        updated_at=widget.updated_at,
    )


def dashboard_read(
    row: Dashboard,
    *,
    owner_display_name: str | None = None,
    is_default: bool = False,
    can_write: bool = False,
    widget_count: int = 0,
) -> DashboardRead:
    return DashboardRead(
        id=row.id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        name=row.name,
        description=row.description,
        sharing=row.sharing,  # type: ignore[arg-type]  # CHECK-constrained
        filters=DashboardFilters.model_validate(row.filters or {}),
        owner_id=row.user_id,
        owner_display_name=owner_display_name,
        is_default=is_default,
        can_write=can_write,
        version=row.version,
        widget_count=widget_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def dashboard_detail_read(
    row: Dashboard,
    widgets: list[DashboardWidget],
    *,
    owner_display_name: str | None = None,
    is_default: bool = False,
    can_write: bool = False,
) -> DashboardDetailRead:
    base = dashboard_read(
        row,
        owner_display_name=owner_display_name,
        is_default=is_default,
        can_write=can_write,
        widget_count=len(widgets),
    )
    return DashboardDetailRead(
        **base.model_dump(),
        widgets=[widget_read(widget) for widget in widgets],
    )
