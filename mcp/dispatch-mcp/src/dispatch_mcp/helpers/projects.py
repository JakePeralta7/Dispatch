"""Project and project-member read tools."""

from __future__ import annotations

from typing import Any, Literal

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    all_rows,
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_all,
    paged_offset,
    require_mutable,
    write,
)
from dispatch_mcp.operations import Operations
from dispatch_mcp.results import DeletedResult, ListResult, object_value
from dispatch_mcp.schema import (
    Confirm,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
    Role,
    UserId,
    WorkspaceId,
)

#: Mirrors app.vocabularies.DependencyPolicy.
DependencyPolicy = Literal["off", "warn", "block"]


@runtime.dispatch_errors
def do_list_projects(
    client: DispatchClient,
    workspace_id: int | None = None,
    page: int = 1,
    limit: int = 20,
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
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    return paged_offset(client, "GET", f"/projects/{project_id}/members", page=page, limit=limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_projects(
    workspace_id: WorkspaceId | None = None,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List visible projects, optionally by workspace_id. Not one project; use get_project."""
    return do_list_projects(runtime.get_client(), workspace_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_project(
    project_id: ProjectId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one project by id with your role. Not tasks/statuses; use list_tasks/list_statuses."""
    return do_get_project(runtime.get_client(), project_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_project_members(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List project members (paginated). Not workspace members; use list_workspace_members."""
    return do_list_project_members(runtime.get_client(), project_id, page, limit)


@runtime.dispatch_errors
def do_create_project(
    client: DispatchClient,
    workspace_id: int,
    name: str,
    key_prefix: str,
    slug: str | None = None,
    description: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"name": name, "key_prefix": key_prefix}
        if slug is not None:
            body["slug"] = slug
        if description is not None:
            body["description"] = description
        return write(client, "POST", f"/workspaces/{workspace_id}/projects", json=body)

    return idempotency.run(
        "create_project",
        idempotency_key,
        {
            "workspace_id": workspace_id,
            "name": name,
            "key_prefix": key_prefix,
            "slug": slug,
            "description": description,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_project(
    client: DispatchClient,
    project_id: int,
    name: str | None = None,
    description: str | None = None,
    is_archived: bool | None = None,
    dependency_enforcement: DependencyPolicy | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_project",
        name=name,
        description=description,
        is_archived=is_archived,
        dependency_enforcement=dependency_enforcement,
    )
    if expected_updated_at is not None:
        check_updated_at(
            one(client, "GET", f"/projects/{project_id}"), expected_updated_at, "project"
        )
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if description is not None:
        body["description"] = description
    if is_archived is not None:
        body["is_archived"] = is_archived
    if dependency_enforcement is not None:
        body["dependency_enforcement"] = dependency_enforcement
    return write(client, "PATCH", f"/projects/{project_id}", json=body)


@runtime.dispatch_errors
def do_archive_project(client: DispatchClient, project_id: int) -> dict[str, Any]:
    return write(client, "POST", f"/projects/{project_id}/archive")


def _delete_project_plan(client: DispatchClient, project_id: int) -> safety.Plan:
    project = one(client, "GET", f"/projects/{project_id}")
    target = {
        key: project[key]
        for key in ("id", "name", "slug", "key_prefix", "is_archived", "updated_at")
        if project.get(key) is not None
    }
    # Cheap impact counts; the task list has no total, so only presence is
    # determinable without walking every page.
    target["board_count"] = len(all_rows(client, "GET", f"/projects/{project_id}/boards"))
    target["status_count"] = len(all_rows(client, "GET", f"/projects/{project_id}/statuses"))
    target["member_count"] = len(all_rows(client, "GET", f"/projects/{project_id}/members"))
    target["has_tasks"] = bool(
        all_rows(client, "GET", f"/projects/{project_id}/tasks", params={"limit": 1})
    )
    return safety.Plan(
        tool="delete_project",
        action="soft-delete project",
        arguments={"project_id": project_id},
        target=target,
        note=(
            "Soft delete: the project and its boards, statuses, tasks and comments "
            "become inaccessible; rows are kept."
        ),
    )


@runtime.dispatch_errors
def do_delete_project(
    client: DispatchClient,
    project_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_project",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_project_plan(client, project_id),
    )
    if gate is not None:
        return gate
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


def _remove_project_member_plan(
    client: DispatchClient, project_id: int, user_id: int
) -> safety.Plan:
    members = all_rows(client, "GET", f"/projects/{project_id}/members")
    member = next((row for row in members if row.get("user_id") == user_id), None)
    if member is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"user {user_id} is not a member of project {project_id}"
        )
    target = {
        "project_id": project_id,
        "member": {
            key: member[key]
            for key in ("user_id", "username", "display_name", "role")
            if member.get(key) is not None
        },
    }
    return safety.Plan(
        tool="remove_project_member",
        action="remove project member",
        arguments={"project_id": project_id, "user_id": user_id},
        target=target,
    )


@runtime.dispatch_errors
def do_remove_project_member(
    client: DispatchClient,
    project_id: int,
    user_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "remove_project_member",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _remove_project_member_plan(client, project_id, user_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/members/{user_id}")


def _register_create_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_project(
        workspace_id: WorkspaceId,
        name: str,
        key_prefix: str,
        slug: str | None = None,
        description: str | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a project in a workspace with default board/statuses (returns project)."""
        return do_create_project(
            runtime.get_client(),
            workspace_id,
            name,
            key_prefix,
            slug,
            description,
            idempotency_key,
        )


def _register_update_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_project(
        project_id: ProjectId,
        name: str | None = None,
        description: str | None = None,
        is_archived: bool | None = None,
        dependency_enforcement: DependencyPolicy | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a project (>=1 field); omitted fields are unchanged."""
        return do_update_project(
            runtime.get_client(),
            project_id,
            name,
            description,
            is_archived,
            dependency_enforcement,
            expected_updated_at,
        )


def _register_archive_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def archive_project(project_id: ProjectId) -> dict[str, Any]:
        """Archive a project (returns project; unarchive via update_project)."""
        return do_archive_project(runtime.get_client(), project_id)


def _register_delete_project() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_project(
        project_id: ProjectId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Soft-delete a project; dry_run previews, confirm=true applies."""
        return do_delete_project(runtime.get_client(), project_id, confirm, dry_run, plan_token)


def _register_add_project_member() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def add_project_member(project_id: ProjectId, user_id: UserId, role: Role) -> dict[str, Any]:
        """Add a workspace member to a project with a role (returns member)."""
        return do_add_project_member(runtime.get_client(), project_id, user_id, role)


def _register_update_project_member() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_project_member(project_id: ProjectId, user_id: UserId, role: Role) -> dict[str, Any]:
        """Change a project member's role (returns member)."""
        return do_update_project_member(runtime.get_client(), project_id, user_id, role)


def _register_remove_project_member() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def remove_project_member(
        project_id: ProjectId,
        user_id: UserId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Remove a member; dry_run previews, confirm=true applies."""
        return do_remove_project_member(
            runtime.get_client(), project_id, user_id, confirm, dry_run, plan_token
        )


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
