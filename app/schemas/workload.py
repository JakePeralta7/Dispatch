"""Workload & capacity planning models (E20).

A workload report is a per-assignee, per-bucket projection of open tasks with
due dates inside a bounded date range. Estimates are summed as raw integers
inside the workspace's configured unit (points or hours); capacities are
weekly values prorated to each calendar bucket. The dashboard workload widget
uses the same capacity fields (additive) for its date-ranged view.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.vocabularies import TaskPriority, WorkloadEstimateUnit, WorkloadGranularity

#: Hard bounds on a workload report (validated in app.services.workload).
MAX_WORKLOAD_RANGE_DAYS = 366
MAX_WORKLOAD_BUCKETS = 60
MAX_WORKLOAD_TASKS_PER_BUCKET = 100
#: Returned task entries across the whole report (payload bound; totals stay exact).
MAX_WORKLOAD_TASKS = 2000
MAX_WORKLOAD_ASSIGNEES = 200
MAX_WORKLOAD_FILTER_PROJECTS = 50
MAX_WORKLOAD_FILTER_IDS = 200
MAX_WEEKLY_CAPACITY = 10000
DEFAULT_WEEKLY_CAPACITY = 40


class WorkloadFilters(BaseModel):
    """Normalized workload filter scope (query parameters)."""

    project_ids: list[int] = Field(default_factory=list)
    status_ids: list[int] = Field(default_factory=list)
    assignee_ids: list[int] = Field(default_factory=list)
    priority: list[TaskPriority] = Field(default_factory=list)
    include_subtasks: bool = False
    include_unassigned: bool = True
    timezone: str = "UTC"


class WorkloadSettingRead(BaseModel):
    workspace_id: int
    estimate_unit: WorkloadEstimateUnit
    default_weekly_capacity: int
    version: int
    #: Null when the workspace still runs on virtual defaults (never saved).
    updated_at: datetime | None


class WorkloadSettingPatch(BaseModel):
    estimate_unit: WorkloadEstimateUnit | None = None
    default_weekly_capacity: int | None = Field(default=None, ge=1, le=MAX_WEEKLY_CAPACITY)
    #: When supplied, must match the current setting version (or 1 when the
    #: workspace still runs on defaults) or the write is a 409.
    version: int | None = Field(default=None, ge=1)


class WorkloadCapacityRead(BaseModel):
    workspace_id: int
    user_id: int
    username: str
    display_name: str
    #: Effective capacity used in reports (override or workspace default).
    weekly_capacity: int
    #: The stored override, or null when the row inherits the default.
    override_weekly_capacity: int | None
    is_override: bool
    #: Row version, or null when no override row exists (virtual default).
    version: int | None
    updated_at: datetime | None


class WorkloadCapacityPut(BaseModel):
    weekly_capacity: int = Field(ge=1, le=MAX_WEEKLY_CAPACITY)
    #: Required to match when updating an existing override; omit on create.
    version: int | None = Field(default=None, ge=1)


class WorkloadTaskRead(BaseModel):
    id: int
    key: str
    title: str
    project_id: int
    project_name: str
    status_id: int
    status_name: str
    priority: TaskPriority
    due_date: date
    estimate: int | None
    version: int
    assignee_ids: list[int]


class WorkloadBucketRead(BaseModel):
    start: date
    end: date
    #: Capacity prorated to the days covered by this bucket (minimum 1).
    capacity: int
    estimate_total: int
    open_tasks: int
    overdue_tasks: int
    over_capacity: bool
    tasks: list[WorkloadTaskRead] = Field(default_factory=list)
    tasks_total: int
    tasks_truncated: bool


class WorkloadRowRead(BaseModel):
    #: Null is the unassigned row.
    user_id: int | None
    display_name: str
    #: Effective weekly capacity (null for unassigned).
    weekly_capacity: int | None
    #: Sum of bucket capacities across the report range.
    capacity_total: int
    estimate_total: int
    open_tasks: int
    overdue_tasks: int
    over_capacity: bool
    is_override: bool
    buckets: list[WorkloadBucketRead]


class WorkloadRead(BaseModel):
    scope: Literal["project", "workspace"]
    workspace_id: int
    project_id: int | None
    granularity: WorkloadGranularity
    date_from: date
    date_to: date
    estimate_unit: WorkloadEstimateUnit
    default_weekly_capacity: int
    can_manage: bool
    filters: WorkloadFilters
    rows: list[WorkloadRowRead]
    rows_truncated: bool
    #: Totals across every row before the MAX_WORKLOAD_ASSIGNEES cap, with
    #: multi-assignee tasks credited once per person (same as the rows).
    estimate_total: int
    open_tasks: int
    generated_at: datetime
