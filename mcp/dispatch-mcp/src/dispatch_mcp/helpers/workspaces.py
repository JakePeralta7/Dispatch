"""Workspace and workspace-member read tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    all_rows,
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_offset,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    Role,
    UserId,
    WorkspaceId,
)


@runtime.dispatch_errors
def do_list_workspaces(client: DispatchClient, page: int = 1, limit: int = 20) -> ListResult:
    # GET /workspaces takes optional limit/offset.
    return paged_offset(client, "GET", "/workspaces", page=page, limit=limit)


@runtime.dispatch_errors
def do_get_workspace(client: DispatchClient, workspace_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}")


@runtime.dispatch_errors
def do_list_workspace_members(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    return paged_offset(
        client, "GET", f"/workspaces/{workspace_id}/members", page=page, limit=limit
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def list_workspaces(
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List your workspaces (paginated). Not projects; use list_projects."""
    return do_list_workspaces(runtime.get_client(), page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_workspace(
    workspace_id: WorkspaceId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one workspace with your role. Not members/projects; use list_workspace_members."""
    return do_get_workspace(runtime.get_client(), workspace_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_workspace_members(
    workspace_id: WorkspaceId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace members (paginated). Not project members; use list_project_members."""
    return do_list_workspace_members(runtime.get_client(), workspace_id, page, limit)


@runtime.dispatch_errors
def do_create_workspace(
    client: DispatchClient,
    name: str,
    slug: str | None = None,
    description: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"name": name}
        if slug is not None:
            body["slug"] = slug
        if description is not None:
            body["description"] = description
        return write(client, "POST", "/workspaces", json=body)

    return idempotency.run(
        "create_workspace",
        idempotency_key,
        {"name": name, "slug": slug, "description": description},
        call,
    )


@runtime.dispatch_errors
def do_update_workspace(
    client: DispatchClient,
    workspace_id: int,
    name: str | None = None,
    description: str | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable("update_workspace", name=name, description=description)
    if expected_updated_at is not None:
        check_updated_at(
            one(client, "GET", f"/workspaces/{workspace_id}"), expected_updated_at, "workspace"
        )
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if description is not None:
        body["description"] = description
    return write(client, "PATCH", f"/workspaces/{workspace_id}", json=body)


def _delete_workspace_plan(client: DispatchClient, workspace_id: int) -> safety.Plan:
    workspace = one(client, "GET", f"/workspaces/{workspace_id}")
    projects = all_rows(client, "GET", f"/workspaces/{workspace_id}/projects")
    members = all_rows(client, "GET", f"/workspaces/{workspace_id}/members")
    target = {
        **{
            key: workspace[key]
            for key in ("id", "name", "slug", "role", "updated_at")
            if workspace.get(key) is not None
        },
        "project_count": len(projects),
        "member_count": len(members),
    }
    return safety.Plan(
        tool="delete_workspace",
        action="soft-delete workspace",
        arguments={"workspace_id": workspace_id},
        target=target,
        # The workspace row plus every project made invisible with it.
        affected_count=1 + len(projects),
        note=(
            "Soft delete: every project in the workspace becomes invisible with it; rows are kept."
        ),
    )


@runtime.dispatch_errors
def do_delete_workspace(
    client: DispatchClient,
    workspace_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_workspace",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_workspace_plan(client, workspace_id),
    )
    if gate is not None:
        return gate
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


def _remove_workspace_member_plan(
    client: DispatchClient, workspace_id: int, user_id: int
) -> safety.Plan:
    members = all_rows(client, "GET", f"/workspaces/{workspace_id}/members")
    member = next((row for row in members if row.get("user_id") == user_id), None)
    if member is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"user {user_id} is not a member of workspace {workspace_id}"
        )
    target = {
        "workspace_id": workspace_id,
        "member": {
            key: member[key]
            for key in ("user_id", "username", "display_name", "role")
            if member.get(key) is not None
        },
    }
    return safety.Plan(
        tool="remove_workspace_member",
        action="remove workspace member",
        arguments={"workspace_id": workspace_id, "user_id": user_id},
        target=target,
    )


@runtime.dispatch_errors
def do_remove_workspace_member(
    client: DispatchClient,
    workspace_id: int,
    user_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "remove_workspace_member",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _remove_workspace_member_plan(client, workspace_id, user_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}/members/{user_id}")


def _register_create_workspace() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_workspace(
        name: str,
        slug: str | None = None,
        description: str | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a workspace; the creator becomes its owner (returns workspace)."""
        return do_create_workspace(runtime.get_client(), name, slug, description, idempotency_key)


def _register_update_workspace() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_workspace(
        workspace_id: WorkspaceId,
        name: str | None = None,
        description: str | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a workspace (>=1 field); omitted fields are unchanged."""
        return do_update_workspace(
            runtime.get_client(), workspace_id, name, description, expected_updated_at
        )


def _register_delete_workspace() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_workspace(
        workspace_id: WorkspaceId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Soft-delete a workspace; dry_run previews, confirm=true applies."""
        return do_delete_workspace(runtime.get_client(), workspace_id, confirm, dry_run, plan_token)


def _register_add_workspace_member() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def add_workspace_member(
        workspace_id: WorkspaceId, user_id: UserId, role: Role
    ) -> dict[str, Any]:
        """Add an existing user to a workspace with a role (returns member)."""
        return do_add_workspace_member(runtime.get_client(), workspace_id, user_id, role)


def _register_update_workspace_member() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_workspace_member(
        workspace_id: WorkspaceId, user_id: UserId, role: Role
    ) -> dict[str, Any]:
        """Change a workspace member's role (returns member)."""
        return do_update_workspace_member(runtime.get_client(), workspace_id, user_id, role)


def _register_remove_workspace_member() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def remove_workspace_member(
        workspace_id: WorkspaceId,
        user_id: UserId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Remove a member; dry_run previews, confirm=true applies."""
        return do_remove_workspace_member(
            runtime.get_client(), workspace_id, user_id, confirm, dry_run, plan_token
        )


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
