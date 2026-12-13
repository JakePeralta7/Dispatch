"""Task read tools (list/get/by-key/activity), tags and attachment lists."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import quote

from pydantic import Field

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import one, paged_all, paged_cursor, paged_offset
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import (
    Limit,
    Page,
    ProjectId,
    StatusId,
    TagId,
    TaskId,
    TaskKey,
    UserId,
    WorkspaceId,
)

StatusCategory = Literal["todo", "in_progress", "done"]
DueFilter = Literal["overdue", "today", "week", "none"]
AfterId = Annotated[
    int,
    Field(
        description="Activity cursor: return only entries with an id greater than this.",
        ge=0,
    ),
]


@runtime.dispatch_errors
def do_list_tasks(
    client: DispatchClient,
    project_id: int,
    page: int = 1,
    limit: int = 50,
    *,
    status_id: list[int] | None = None,
    status_category: StatusCategory | None = None,
    assignee_id: int | None = None,
    assignee_me: bool = False,
    parent_task_id: int | None = None,
    top_level_only: bool = False,
    due: DueFilter | None = None,
    tag_id: list[int] | None = None,
    q: str | None = None,
) -> ListResult:
    # GET /projects/{id}/tasks paginates server-side with limit/offset
    # (no page param), so paged_offset maps page -> offset=(page-1)*limit.
    if assignee_me and assignee_id is not None:
        raise ValueError("assignee_id and assignee_me are mutually exclusive")
    if top_level_only and parent_task_id is not None:
        raise ValueError("parent_task_id and top_level_only are mutually exclusive")
    params: dict[str, Any] = {}
    if status_id:
        params["status_id"] = status_id
    if status_category is not None:
        params["status_category"] = status_category
    if assignee_me:
        params["assignee_id"] = "me"
    elif assignee_id is not None:
        params["assignee_id"] = str(assignee_id)
    if top_level_only:
        params["parent_task_id"] = "none"
    elif parent_task_id is not None:
        params["parent_task_id"] = str(parent_task_id)
    if due is not None:
        params["due"] = due
    if tag_id:
        params["tag_id"] = tag_id
    if q:
        params["q"] = q
    return paged_offset(
        client,
        "GET",
        f"/projects/{project_id}/tasks",
        params=params or None,
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_task(client: DispatchClient, task_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/tasks/{task_id}")


@runtime.dispatch_errors
def do_get_task_by_key(client: DispatchClient, project_id: int, key: str) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}/tasks/key/{quote(key, safe='')}")


@runtime.dispatch_errors
def do_list_task_activity(
    client: DispatchClient, task_id: int, page: int = 1, limit: int = 50, after_id: int = 0
) -> ListResult:
    # Activity paginates with an after_id cursor (id ascending), not
    # offset; paged_cursor walks the cursor up to the requested page.
    return paged_cursor(
        client,
        "GET",
        f"/tasks/{task_id}/activity",
        page=page,
        limit=limit,
        cursor_param="after_id",
        cursor_start=after_id,
        descending=False,
    )


@runtime.dispatch_errors
def do_list_project_activity(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50, after_id: int = 0
) -> ListResult:
    return paged_cursor(
        client,
        "GET",
        f"/projects/{project_id}/activity",
        page=page,
        limit=limit,
        cursor_param="after_id",
        cursor_start=after_id,
        descending=False,
    )


@runtime.dispatch_errors
def do_list_tags(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /workspaces/{id}/tags is unpaginated server-side.
    return paged_all(client, "GET", f"/workspaces/{workspace_id}/tags", page=page, limit=limit)


@runtime.dispatch_errors
def do_list_task_attachments(
    client: DispatchClient, task_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # Attachment metadata only (no download); unpaginated server-side.
    return paged_all(client, "GET", f"/tasks/{task_id}/attachments", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_tasks(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 50,
    *,
    status_id: list[StatusId] | None = None,
    status_category: StatusCategory | None = None,
    assignee_id: UserId | None = None,
    assignee_me: bool = False,
    parent_task_id: TaskId | None = None,
    top_level_only: bool = False,
    due: DueFilter | None = None,
    tag_id: list[TagId] | None = None,
    q: str | None = None,
) -> ListResult:
    """List a project's tasks with API filters (paginated ListResult)."""
    return do_list_tasks(
        runtime.get_client(),
        project_id,
        page,
        limit,
        status_id=status_id,
        status_category=status_category,
        assignee_id=assignee_id,
        assignee_me=assignee_me,
        parent_task_id=parent_task_id,
        top_level_only=top_level_only,
        due=due,
        tag_id=tag_id,
        q=q,
    )


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_task(task_id: TaskId) -> dict[str, Any]:
    """Get one task by id, with subtasks/watchers/tags/relations (TaskDetail)."""
    return do_get_task(runtime.get_client(), task_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_task_by_key(project_id: ProjectId, key: TaskKey) -> dict[str, Any]:
    """Get a lite task summary by project id and key (e.g. DSP-123)."""
    return do_get_task_by_key(runtime.get_client(), project_id, key)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_task_activity(
    task_id: TaskId, page: Page = 1, limit: Limit = 50, after_id: AfterId = 0
) -> ListResult:
    """List one task's activity, oldest first (paginated ListResult)."""
    return do_list_task_activity(runtime.get_client(), task_id, page, limit, after_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_project_activity(
    project_id: ProjectId, page: Page = 1, limit: Limit = 50, after_id: AfterId = 0
) -> ListResult:
    """List a project's activity, oldest first (paginated ListResult)."""
    return do_list_project_activity(runtime.get_client(), project_id, page, limit, after_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_tags(workspace_id: WorkspaceId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a workspace's tags (paginated ListResult; sliced client-side)."""
    return do_list_tags(runtime.get_client(), workspace_id, page, limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_task_attachments(task_id: TaskId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a task's attachment metadata (paginated ListResult; no download)."""
    return do_list_task_attachments(runtime.get_client(), task_id, page, limit)


def register_writes() -> None:
    """Task writes land in Task 4; nothing registers here yet."""


__all__ = [
    "do_get_task",
    "do_get_task_by_key",
    "do_list_project_activity",
    "do_list_tags",
    "do_list_task_activity",
    "do_list_task_attachments",
    "do_list_tasks",
    "get_task",
    "get_task_by_key",
    "list_project_activity",
    "list_tags",
    "list_task_activity",
    "list_task_attachments",
    "list_tasks",
    "register_writes",
]
