"""Project and project-member read tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import one, paged_all
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import Limit, Page, ProjectId, WorkspaceId


@runtime.dispatch_errors
def do_list_projects(
    client: DispatchClient,
    workspace_id: int | None = None,
    page: int = 1,
    limit: int = 50,
) -> ListResult:
    # GET /projects has no workspace filter; the scoped route below does.
    # Neither route accepts page/limit server-side, so paged_all slices locally.
    path = f"/workspaces/{workspace_id}/projects" if workspace_id is not None else "/projects"
    return paged_all(client, "GET", path, page=page, limit=limit)


@runtime.dispatch_errors
def do_get_project(client: DispatchClient, project_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}")


@runtime.dispatch_errors
def do_list_project_members(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    return paged_all(client, "GET", f"/projects/{project_id}/members", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_projects(
    workspace_id: WorkspaceId | None = None, page: Page = 1, limit: Limit = 50
) -> ListResult:
    """List visible projects, optionally in one workspace (paginated ListResult)."""
    return do_list_projects(runtime.get_client(), workspace_id, page, limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_project(project_id: ProjectId) -> dict[str, Any]:
    """Get one project by id (project object)."""
    return do_get_project(runtime.get_client(), project_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_project_members(project_id: ProjectId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a project's members (paginated ListResult; sliced client-side)."""
    return do_list_project_members(runtime.get_client(), project_id, page, limit)


def register_writes() -> None:
    """Project writes land in Task 4; nothing registers here yet."""


__all__ = [
    "do_get_project",
    "do_list_project_members",
    "do_list_projects",
    "get_project",
    "list_project_members",
    "list_projects",
    "register_writes",
]
