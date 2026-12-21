"""Workload & capacity planning tools (E20): reports, settings, capacities.

Read tools cover the workspace/project workload report, workspace settings
and the member capacity list. Write tools update the workspace setting, set a
per-user weekly capacity override and (destructively, with dry-run/confirm/
plan-token gates) clear an override. Every report is computed by the Dispatch
service under project-private visibility; task titles and filter values are
fenced by the shared trust wrapper.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from dispatch_mcp import runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_all,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    DateString,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    Limit,
    Page,
    PlanToken,
    ProjectId,
    UserId,
    WorkspaceId,
)

WorkloadGranularity = Annotated[
    Literal["week", "month"],
    Field(description="Calendar bucket width: week (Monday-Sunday) or month."),
]
WorkloadEstimateUnit = Annotated[
    Literal["points", "hours"],
    Field(description="Workspace estimate unit label: points or hours."),
]
WorkloadPriority = Literal["none", "low", "medium", "high", "urgent"]
WorkloadPriorityList = Annotated[
    list[WorkloadPriority] | None,
    Field(description="Task priority filter(s); omitted means every priority.", max_length=5),
]
WorkloadProjectIds = Annotated[
    list[ProjectId] | None,
    Field(description="Project ids to include (at most 50).", max_length=50),
]
WorkloadStatusIds = Annotated[
    list[int] | None,
    Field(description="Task status ids to include (at most 200).", max_length=200),
]
WorkloadAssigneeIds = Annotated[
    list[UserId] | None,
    Field(description="Assignee user ids to include (at most 200).", max_length=200),
]
WorkloadTimezone = Annotated[
    str,
    Field(
        description="IANA timezone name for bucket boundaries and 'today' (default UTC).",
        min_length=1,
        max_length=64,
    ),
]
WorkloadCapacity = Annotated[
    int,
    Field(
        description="Weekly capacity in the workspace's estimate unit (1-10000).", ge=1, le=10000
    ),
]
WorkloadVersion = Annotated[
    int | None,
    Field(description="Expected version; a stale value fails with CONFLICT.", ge=1),
]


def _workload_params(
    *,
    project_ids: list[int] | None,
    status_ids: list[int] | None,
    assignee_ids: list[int] | None,
    priority: list[str] | None,
    granularity: str,
    date_from: str | None,
    date_to: str | None,
    include_subtasks: bool,
    include_unassigned: bool,
    timezone: str,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "granularity": granularity,
        "timezone": timezone,
        "include_subtasks": include_subtasks,
        "include_unassigned": include_unassigned,
    }
    if project_ids:
        params["project_ids"] = list(project_ids)
    if status_ids:
        params["status_ids"] = list(status_ids)
    if assignee_ids:
        params["assignee_ids"] = list(assignee_ids)
    if priority:
        params["priority"] = list(priority)
    if date_from is not None:
        params["date_from"] = date_from
    if date_to is not None:
        params["date_to"] = date_to
    return params


@runtime.dispatch_errors
def do_get_workspace_workload(
    client: DispatchClient,
    workspace_id: int,
    *,
    project_ids: list[int] | None = None,
    status_ids: list[int] | None = None,
    assignee_ids: list[int] | None = None,
    priority: list[str] | None = None,
    granularity: str = "week",
    date_from: str | None = None,
    date_to: str | None = None,
    include_subtasks: bool = False,
    include_unassigned: bool = True,
    timezone: str = "UTC",
) -> dict[str, Any]:
    return one(
        client,
        "GET",
        f"/workspaces/{workspace_id}/workload",
        params=_workload_params(
            project_ids=project_ids,
            status_ids=status_ids,
            assignee_ids=assignee_ids,
            priority=priority,
            granularity=granularity,
            date_from=date_from,
            date_to=date_to,
            include_subtasks=include_subtasks,
            include_unassigned=include_unassigned,
            timezone=timezone,
        ),
    )


@runtime.dispatch_errors
def do_get_project_workload(
    client: DispatchClient,
    project_id: int,
    *,
    status_ids: list[int] | None = None,
    assignee_ids: list[int] | None = None,
    priority: list[str] | None = None,
    granularity: str = "week",
    date_from: str | None = None,
    date_to: str | None = None,
    include_subtasks: bool = False,
    include_unassigned: bool = True,
    timezone: str = "UTC",
) -> dict[str, Any]:
    return one(
        client,
        "GET",
        f"/projects/{project_id}/workload",
        params=_workload_params(
            project_ids=None,
            status_ids=status_ids,
            assignee_ids=assignee_ids,
            priority=priority,
            granularity=granularity,
            date_from=date_from,
            date_to=date_to,
            include_subtasks=include_subtasks,
            include_unassigned=include_unassigned,
            timezone=timezone,
        ),
    )


@runtime.dispatch_errors
def do_get_workload_settings(client: DispatchClient, workspace_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}/workload/settings")


@runtime.dispatch_errors
def do_list_workload_capacities(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET .../capacities is unpaginated server-side.
    return paged_all(
        client,
        "GET",
        f"/workspaces/{workspace_id}/workload/capacities",
        page=page,
        limit=limit,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_workspace_workload(
    workspace_id: WorkspaceId,
    project_ids: WorkloadProjectIds = None,
    status_ids: WorkloadStatusIds = None,
    assignee_ids: WorkloadAssigneeIds = None,
    priority: WorkloadPriorityList = None,
    granularity: WorkloadGranularity = "week",
    date_from: DateString | None = None,
    date_to: DateString | None = None,
    include_subtasks: bool = False,
    include_unassigned: bool = True,
    timezone: WorkloadTimezone = "UTC",
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Per-assignee workload across visible projects in a workspace."""
    return do_get_workspace_workload(
        runtime.get_client(),
        workspace_id,
        project_ids=project_ids,
        status_ids=status_ids,
        assignee_ids=assignee_ids,
        priority=priority,
        granularity=granularity,
        date_from=date_from,
        date_to=date_to,
        include_subtasks=include_subtasks,
        include_unassigned=include_unassigned,
        timezone=timezone,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_project_workload(
    project_id: ProjectId,
    status_ids: WorkloadStatusIds = None,
    assignee_ids: WorkloadAssigneeIds = None,
    priority: WorkloadPriorityList = None,
    granularity: WorkloadGranularity = "week",
    date_from: DateString | None = None,
    date_to: DateString | None = None,
    include_subtasks: bool = False,
    include_unassigned: bool = True,
    timezone: WorkloadTimezone = "UTC",
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Per-assignee workload for one project (project-private)."""
    return do_get_project_workload(
        runtime.get_client(),
        project_id,
        status_ids=status_ids,
        assignee_ids=assignee_ids,
        priority=priority,
        granularity=granularity,
        date_from=date_from,
        date_to=date_to,
        include_subtasks=include_subtasks,
        include_unassigned=include_unassigned,
        timezone=timezone,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_workload_settings(
    workspace_id: WorkspaceId, *, detail: Detail = "detailed"
) -> dict[str, Any]:
    """Read workspace workload unit and default weekly capacity."""
    return do_get_workload_settings(runtime.get_client(), workspace_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_workload_capacities(
    workspace_id: WorkspaceId,
    page: Page = 1,
    limit: Limit = 50,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace members' effective weekly capacities (paginated)."""
    return do_list_workload_capacities(runtime.get_client(), workspace_id, page, limit)


# --- writes -------------------------------------------------------------------


@runtime.dispatch_errors
def do_update_workload_settings(
    client: DispatchClient,
    workspace_id: int,
    estimate_unit: str | None = None,
    default_weekly_capacity: int | None = None,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_workload_settings",
        estimate_unit=estimate_unit,
        default_weekly_capacity=default_weekly_capacity,
    )
    if expected_updated_at is not None:
        check_updated_at(
            one(client, "GET", f"/workspaces/{workspace_id}/workload/settings"),
            expected_updated_at,
            "workload settings",
        )
    body = {
        key: value
        for key, value in (
            ("estimate_unit", estimate_unit),
            ("default_weekly_capacity", default_weekly_capacity),
            ("version", version),
        )
        if value is not None
    }
    return write(client, "PATCH", f"/workspaces/{workspace_id}/workload/settings", json=body)


@runtime.dispatch_errors
def do_set_workload_capacity(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    weekly_capacity: int,
    version: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"weekly_capacity": weekly_capacity}
    if version is not None:
        body["version"] = version
    return write(
        client,
        "PUT",
        f"/workspaces/{workspace_id}/workload/capacities/{user_id}",
        json=body,
    )


def _clear_capacity_plan(
    client: DispatchClient, workspace_id: int, user_id: int, version: int | None
) -> safety.Plan:
    payload = one(client, "GET", f"/workspaces/{workspace_id}/workload/capacities")
    items = payload.get("items")
    member = next(
        (
            item
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict) and item.get("user_id") == user_id
        ),
        None,
    )
    if member is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"user {user_id} is not a workspace member of {workspace_id}"
        )
    target = {
        key: member[key]
        for key in (
            "user_id",
            "display_name",
            "weekly_capacity",
            "override_weekly_capacity",
            "is_override",
            "version",
            "updated_at",
        )
        if member.get(key) is not None
    }
    return safety.Plan(
        tool="clear_workload_capacity",
        action="clear user weekly capacity override (back to workspace default)",
        arguments={
            "workspace_id": workspace_id,
            "user_id": user_id,
            "version": version,
        },
        target=target,
    )


@runtime.dispatch_errors
def do_clear_workload_capacity(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    version: int | None = None,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "clear_workload_capacity",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _clear_capacity_plan(client, workspace_id, user_id, version),
    )
    if gate is not None:
        return gate
    params = {} if version is None else {"version": version}
    return deleted(
        client,
        "DELETE",
        f"/workspaces/{workspace_id}/workload/capacities/{user_id}",
        params=params,
    )


def _register_update_workload_settings() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_workload_settings(
        workspace_id: WorkspaceId,
        estimate_unit: WorkloadEstimateUnit | None = None,
        default_weekly_capacity: WorkloadCapacity | None = None,
        version: WorkloadVersion = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update workload settings (unit/default capacity; >=1 field)."""
        return do_update_workload_settings(
            runtime.get_client(),
            workspace_id,
            estimate_unit,
            default_weekly_capacity,
            version,
            expected_updated_at,
        )


def _register_set_workload_capacity() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def set_workload_capacity(
        workspace_id: WorkspaceId,
        user_id: UserId,
        weekly_capacity: WorkloadCapacity,
        version: WorkloadVersion = None,
    ) -> dict[str, Any]:
        """Set one workspace member's weekly capacity override."""
        return do_set_workload_capacity(
            runtime.get_client(),
            workspace_id,
            user_id,
            weekly_capacity,
            version,
        )


def _register_clear_workload_capacity() -> None:
    # The DELETE is idempotent by contract (204 when no override exists) and
    # the client marks the operation retry-safe, so the hint is honest.
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE_IDEMPOTENT)
    def clear_workload_capacity(
        workspace_id: WorkspaceId,
        user_id: UserId,
        version: WorkloadVersion = None,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Clear a capacity override; dry_run previews, confirm=true applies."""
        return do_clear_workload_capacity(
            runtime.get_client(),
            workspace_id,
            user_id,
            version,
            confirm,
            dry_run,
            plan_token,
        )


_WRITE_REGISTRARS = (
    _register_update_workload_settings,
    _register_set_workload_capacity,
    _register_clear_workload_capacity,
)


def register_writes() -> None:
    """Register this domain's write tools."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_clear_workload_capacity",
    "do_get_project_workload",
    "do_get_workload_settings",
    "do_get_workspace_workload",
    "do_list_workload_capacities",
    "do_set_workload_capacity",
    "do_update_workload_settings",
    "get_project_workload",
    "get_workload_settings",
    "get_workspace_workload",
    "list_workload_capacities",
    "register_writes",
]
