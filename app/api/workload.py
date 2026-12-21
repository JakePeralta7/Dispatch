"""Workload & capacity planning HTTP routes (E20).

Query parsing lives here; validation, authorization, aggregation and capacity
storage live in app.services.workload. Repeated query parameters (project_ids,
status_ids, assignee_ids, priority) are bounded and deduplicated by the
service (422 on any violation).
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.workload import (
    WorkloadCapacityPut,
    WorkloadCapacityRead,
    WorkloadFilters,
    WorkloadRead,
    WorkloadSettingPatch,
    WorkloadSettingRead,
)
from app.services import workload as workload_service
from app.vocabularies import TaskPriority, WorkloadGranularity

router = APIRouter(tags=["workload"])


def _filters(
    *,
    project_ids: list[int] | None,
    status_ids: list[int] | None,
    assignee_ids: list[int] | None,
    priority: list[TaskPriority] | None,
    include_subtasks: bool,
    include_unassigned: bool,
    timezone: str,
) -> WorkloadFilters:
    return WorkloadFilters(
        project_ids=list(project_ids or []),
        status_ids=list(status_ids or []),
        assignee_ids=list(assignee_ids or []),
        priority=list(priority or []),
        include_subtasks=include_subtasks,
        include_unassigned=include_unassigned,
        timezone=timezone,
    )


@router.get("/workspaces/{workspace_id}/workload", response_model=WorkloadRead)
async def workspace_workload(
    workspace_id: int,
    db: DbSession,
    current: Caller,
    project_ids: list[int] | None = Query(default=None),
    status_ids: list[int] | None = Query(default=None),
    assignee_ids: list[int] | None = Query(default=None),
    priority: list[TaskPriority] | None = Query(default=None),
    granularity: WorkloadGranularity = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    include_subtasks: bool = Query(default=False),
    include_unassigned: bool = Query(default=True),
    timezone: str = Query(default="UTC"),
) -> WorkloadRead:
    """Per-assignee workload over week/month buckets for a workspace."""
    filters = _filters(
        project_ids=project_ids,
        status_ids=status_ids,
        assignee_ids=assignee_ids,
        priority=priority,
        include_subtasks=include_subtasks,
        include_unassigned=include_unassigned,
        timezone=timezone,
    )
    return await workload_service.workspace_workload(
        db, current.user, workspace_id, filters, granularity, date_from, date_to
    )


@router.get("/projects/{project_id}/workload", response_model=WorkloadRead)
async def project_workload(
    project_id: int,
    db: DbSession,
    current: Caller,
    status_ids: list[int] | None = Query(default=None),
    assignee_ids: list[int] | None = Query(default=None),
    priority: list[TaskPriority] | None = Query(default=None),
    granularity: WorkloadGranularity = Query(default="week"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    include_subtasks: bool = Query(default=False),
    include_unassigned: bool = Query(default=True),
    timezone: str = Query(default="UTC"),
) -> WorkloadRead:
    """Per-assignee workload for one project (project-private visibility)."""
    filters = _filters(
        project_ids=None,
        status_ids=status_ids,
        assignee_ids=assignee_ids,
        priority=priority,
        include_subtasks=include_subtasks,
        include_unassigned=include_unassigned,
        timezone=timezone,
    )
    return await workload_service.project_workload(
        db, current.user, project_id, filters, granularity, date_from, date_to
    )


@router.get("/workspaces/{workspace_id}/workload/settings", response_model=WorkloadSettingRead)
async def get_workload_settings(
    workspace_id: int, db: DbSession, current: Caller
) -> WorkloadSettingRead:
    """Workspace workload settings (estimate unit + default weekly capacity)."""
    return await workload_service.get_workload_settings(db, current.user, workspace_id)


@router.patch("/workspaces/{workspace_id}/workload/settings", response_model=WorkloadSettingRead)
async def update_workload_settings(
    workspace_id: int,
    payload: WorkloadSettingPatch,
    db: DbSession,
    current: Caller,
) -> WorkloadSettingRead:
    """Update workload settings (workspace admin+; stale version is a 409)."""
    return await workload_service.update_workload_settings(db, current.user, workspace_id, payload)


@router.get(
    "/workspaces/{workspace_id}/workload/capacities",
    response_model=Items[WorkloadCapacityRead],
)
async def list_workload_capacities(
    workspace_id: int, db: DbSession, current: Caller
) -> Items[WorkloadCapacityRead]:
    """Every active workspace member's effective weekly capacity."""
    return await workload_service.list_workload_capacities(db, current.user, workspace_id)


@router.put(
    "/workspaces/{workspace_id}/workload/capacities/{user_id}",
    response_model=WorkloadCapacityRead,
)
async def set_workload_capacity(
    workspace_id: int,
    user_id: int,
    payload: WorkloadCapacityPut,
    db: DbSession,
    current: Caller,
) -> WorkloadCapacityRead:
    """Set one user's weekly capacity override (workspace admin+)."""
    return await workload_service.set_workload_capacity(
        db, current.user, workspace_id, user_id, payload
    )


@router.delete("/workspaces/{workspace_id}/workload/capacities/{user_id}", status_code=204)
async def clear_workload_capacity(
    workspace_id: int,
    user_id: int,
    db: DbSession,
    current: Caller,
    version: int | None = Query(default=None, ge=1),
) -> Response:
    """Remove a capacity override (back to the workspace default)."""
    await workload_service.clear_workload_capacity(db, current.user, workspace_id, user_id, version)
    return Response(status_code=204)
