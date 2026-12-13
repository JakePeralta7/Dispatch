"""Workspace and workspace-member read tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import deleted, one, paged_all, write
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import Confirm, Limit, Page, Role, UserId, WorkspaceId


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


@runtime.dispatch_errors
def do_create_workspace(
    client: DispatchClient,
    name: str,
    slug: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name}
    if slug is not None:
        body["slug"] = slug
    if description is not None:
        body["description"] = description
    return write(client, "POST", "/workspaces", json=body)


@runtime.dispatch_errors
def do_update_workspace(
    client: DispatchClient,
    workspace_id: int,
    name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if description is not None:
        body["description"] = description
    return write(client, "PATCH", f"/workspaces/{workspace_id}", json=body)


@runtime.dispatch_errors
def do_delete_workspace(
    client: DispatchClient, workspace_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_workspace")
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}")


@runtime.dispatch_errors
def do_add_workspace_member(
    client: DispatchClient, workspace_id: int, user_id: int, role: str
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/workspaces/{workspace_id}/members",
        json={"user_id": user_id, "role": role},
    )


@runtime.dispatch_errors
def do_update_workspace_member(
    client: DispatchClient, workspace_id: int, user_id: int, role: str
) -> dict[str, Any]:
    return write(
        client,
        "PATCH",
        f"/workspaces/{workspace_id}/members/{user_id}",
        json={"role": role},
    )


@runtime.dispatch_errors
def do_remove_workspace_member(
    client: DispatchClient, workspace_id: int, user_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "remove_workspace_member")
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}/members/{user_id}")


def _register_create_workspace() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_workspace(
        name: str, slug: str | None = None, description: str | None = None
    ) -> dict[str, Any]:
        """Create a workspace; the creator becomes its owner (returns workspace)."""
        return do_create_workspace(runtime.get_client(), name, slug, description)


def _register_update_workspace() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_workspace(
        workspace_id: WorkspaceId,
        name: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Update a workspace name/description; omitted fields are unchanged."""
        return do_update_workspace(runtime.get_client(), workspace_id, name, description)


def _register_delete_workspace() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_workspace(workspace_id: WorkspaceId, confirm: Confirm = False) -> DeletedResult:
        """Soft-delete a workspace (requires confirm=true)."""
        return do_delete_workspace(runtime.get_client(), workspace_id, confirm)


def _register_add_workspace_member() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def add_workspace_member(
        workspace_id: WorkspaceId, user_id: UserId, role: Role
    ) -> dict[str, Any]:
        """Add an existing user to a workspace with a role (returns member)."""
        return do_add_workspace_member(runtime.get_client(), workspace_id, user_id, role)


def _register_update_workspace_member() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_workspace_member(
        workspace_id: WorkspaceId, user_id: UserId, role: Role
    ) -> dict[str, Any]:
        """Change a workspace member's role (returns member)."""
        return do_update_workspace_member(runtime.get_client(), workspace_id, user_id, role)


def _register_remove_workspace_member() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def remove_workspace_member(
        workspace_id: WorkspaceId, user_id: UserId, confirm: Confirm = False
    ) -> DeletedResult:
        """Remove a workspace member (requires confirm=true)."""
        return do_remove_workspace_member(runtime.get_client(), workspace_id, user_id, confirm)


_WRITE_REGISTRARS = (
    _register_create_workspace,
    _register_update_workspace,
    _register_delete_workspace,
    _register_add_workspace_member,
    _register_update_workspace_member,
    _register_remove_workspace_member,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_add_workspace_member",
    "do_create_workspace",
    "do_delete_workspace",
    "do_get_workspace",
    "do_list_workspace_members",
    "do_list_workspaces",
    "do_remove_workspace_member",
    "do_update_workspace",
    "do_update_workspace_member",
    "get_workspace",
    "list_workspace_members",
    "list_workspaces",
    "register_writes",
]
