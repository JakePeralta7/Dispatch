"""Workspace and workspace-member read tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import one, paged_all
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import Limit, Page, WorkspaceId


@runtime.dispatch_errors
def do_list_workspaces(client: DispatchClient, page: int = 1, limit: int = 50) -> ListResult:
    # GET /workspaces takes no page/limit server-side; paged_all slices locally.
    return paged_all(client, "GET", "/workspaces", page=page, limit=limit)


@runtime.dispatch_errors
def do_get_workspace(client: DispatchClient, workspace_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}")


@runtime.dispatch_errors
def do_list_workspace_members(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    return paged_all(client, "GET", f"/workspaces/{workspace_id}/members", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_workspaces(page: Page = 1, limit: Limit = 50) -> ListResult:
    """List the caller's workspaces (paginated ListResult; sliced client-side)."""
    return do_list_workspaces(runtime.get_client(), page, limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_workspace(workspace_id: WorkspaceId) -> dict[str, Any]:
    """Get one workspace by id (workspace object)."""
    return do_get_workspace(runtime.get_client(), workspace_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_workspace_members(
    workspace_id: WorkspaceId, page: Page = 1, limit: Limit = 50
) -> ListResult:
    """List a workspace's members (paginated ListResult; sliced client-side)."""
    return do_list_workspace_members(runtime.get_client(), workspace_id, page, limit)


def register_writes() -> None:
    """Workspace writes land in Task 4; nothing registers here yet."""


__all__ = [
    "do_get_workspace",
    "do_list_workspace_members",
    "do_list_workspaces",
    "get_workspace",
    "list_workspace_members",
    "list_workspaces",
    "register_writes",
]
