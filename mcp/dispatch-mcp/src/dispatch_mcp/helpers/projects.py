"""Project and project-member read tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import deleted, paged_all, write
from dispatch_mcp.operations import Operations
from dispatch_mcp.results import DeletedResult, ListResult, object_value
from dispatch_mcp.schema import Confirm, Limit, Page, ProjectId, Role, UserId, WorkspaceId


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
    return object_value(
        client.execute(Operations.PROJECTS_GET, path_params={"project_id": project_id}).data
    )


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


@runtime.dispatch_errors
def do_create_project(
    client: DispatchClient,
    workspace_id: int,
    name: str,
    key_prefix: str,
    slug: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "key_prefix": key_prefix}
    if slug is not None:
        body["slug"] = slug
    if description is not None:
        body["description"] = description
    return write(client, "POST", f"/workspaces/{workspace_id}/projects", json=body)


@runtime.dispatch_errors
def do_update_project(
    client: DispatchClient,
    project_id: int,
    name: str | None = None,
    description: str | None = None,
    is_archived: bool | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if description is not None:
        body["description"] = description
    if is_archived is not None:
        body["is_archived"] = is_archived
    return write(client, "PATCH", f"/projects/{project_id}", json=body)


@runtime.dispatch_errors
def do_archive_project(client: DispatchClient, project_id: int) -> dict[str, Any]:
    return write(client, "POST", f"/projects/{project_id}/archive")


@runtime.dispatch_errors
def do_delete_project(
    client: DispatchClient, project_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_project")
    return deleted(client, "DELETE", f"/projects/{project_id}")


@runtime.dispatch_errors
def do_add_project_member(
    client: DispatchClient, project_id: int, user_id: int, role: str
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/projects/{project_id}/members",
        json={"user_id": user_id, "role": role},
    )


@runtime.dispatch_errors
def do_update_project_member(
    client: DispatchClient, project_id: int, user_id: int, role: str
) -> dict[str, Any]:
    return write(
        client,
        "PATCH",
        f"/projects/{project_id}/members/{user_id}",
        json={"role": role},
    )


@runtime.dispatch_errors
def do_remove_project_member(
    client: DispatchClient, project_id: int, user_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "remove_project_member")
    return deleted(client, "DELETE", f"/projects/{project_id}/members/{user_id}")


def _register_create_project() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_project(
        workspace_id: WorkspaceId,
        name: str,
        key_prefix: str,
        slug: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Create a project in a workspace with default board/statuses (returns project)."""
        return do_create_project(
            runtime.get_client(), workspace_id, name, key_prefix, slug, description
        )


def _register_update_project() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_project(
        project_id: ProjectId,
        name: str | None = None,
        description: str | None = None,
        is_archived: bool | None = None,
    ) -> dict[str, Any]:
        """Update a project name/description/archive flag; omitted fields unchanged."""
        return do_update_project(runtime.get_client(), project_id, name, description, is_archived)


def _register_archive_project() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def archive_project(project_id: ProjectId) -> dict[str, Any]:
        """Archive a project (returns project; unarchive via update_project)."""
        return do_archive_project(runtime.get_client(), project_id)


def _register_delete_project() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_project(project_id: ProjectId, confirm: Confirm = False) -> DeletedResult:
        """Soft-delete a project (requires confirm=true)."""
        return do_delete_project(runtime.get_client(), project_id, confirm)


def _register_add_project_member() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def add_project_member(project_id: ProjectId, user_id: UserId, role: Role) -> dict[str, Any]:
        """Add a workspace member to a project with a role (returns member)."""
        return do_add_project_member(runtime.get_client(), project_id, user_id, role)


def _register_update_project_member() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_project_member(project_id: ProjectId, user_id: UserId, role: Role) -> dict[str, Any]:
        """Change a project member's role (returns member)."""
        return do_update_project_member(runtime.get_client(), project_id, user_id, role)


def _register_remove_project_member() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def remove_project_member(
        project_id: ProjectId, user_id: UserId, confirm: Confirm = False
    ) -> DeletedResult:
        """Remove a project member (requires confirm=true)."""
        return do_remove_project_member(runtime.get_client(), project_id, user_id, confirm)


_WRITE_REGISTRARS = (
    _register_create_project,
    _register_update_project,
    _register_archive_project,
    _register_delete_project,
    _register_add_project_member,
    _register_update_project_member,
    _register_remove_project_member,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_add_project_member",
    "do_archive_project",
    "do_create_project",
    "do_delete_project",
    "do_get_project",
    "do_list_project_members",
    "do_list_projects",
    "do_remove_project_member",
    "do_update_project",
    "do_update_project_member",
    "get_project",
    "list_project_members",
    "list_projects",
    "register_writes",
]
