"""Status read tools (projects have no single-status GET route)."""

from __future__ import annotations

from typing import Any, Literal

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    all_rows,
    check_updated_at,
    deleted,
    destructive_gate,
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
    ProjectId,
    StatusId,
)

StatusCategory = Literal["todo", "in_progress", "done"]


@runtime.dispatch_errors
def do_list_statuses(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    # GET /projects/{project_id}/statuses takes optional limit/offset.
    return paged_offset(client, "GET", f"/projects/{project_id}/statuses", page=page, limit=limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_statuses(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List project statuses in board order. Not tasks; use list_tasks."""
    return do_list_statuses(runtime.get_client(), project_id, page, limit)


@runtime.dispatch_errors
def do_create_status(
    client: DispatchClient,
    project_id: int,
    name: str,
    category: StatusCategory,
    color: str | None = None,
    wip_limit: int | None = None,
    is_default: bool | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"name": name, "category": category}
        if color is not None:
            body["color"] = color
        if wip_limit is not None:
            body["wip_limit"] = wip_limit
        if is_default is not None:
            body["is_default"] = is_default
        return write(client, "POST", f"/projects/{project_id}/statuses", json=body)

    return idempotency.run(
        "create_status",
        idempotency_key,
        {
            "project_id": project_id,
            "name": name,
            "category": category,
            "color": color,
            "wip_limit": wip_limit,
            "is_default": is_default,
        },
        call,
    )


def _find_status(client: DispatchClient, project_id: int, status_id: int) -> dict[str, Any]:
    statuses = all_rows(client, "GET", f"/projects/{project_id}/statuses")
    status = next((row for row in statuses if row.get("id") == status_id), None)
    if status is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"status {status_id} not found in project {project_id}"
        )
    return status


@runtime.dispatch_errors
def do_update_status(
    client: DispatchClient,
    project_id: int,
    status_id: int,
    name: str | None = None,
    category: StatusCategory | None = None,
    color: str | None = None,
    wip_limit: int | None = None,
    is_default: bool | None = None,
    after_status_id: int | None = None,
    before_status_id: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_status",
        name=name,
        category=category,
        color=color,
        wip_limit=wip_limit,
        is_default=is_default,
        after_status_id=after_status_id,
        before_status_id=before_status_id,
    )
    if expected_updated_at is not None:
        check_updated_at(_find_status(client, project_id, status_id), expected_updated_at, "status")
    # None means omit: an omitted anchor leaves position unchanged, so the
    # API explicit-null head/tail moves cannot be expressed through this tool.
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if category is not None:
        body["category"] = category
    if color is not None:
        body["color"] = color
    if wip_limit is not None:
        body["wip_limit"] = wip_limit
    if is_default is not None:
        body["is_default"] = is_default
    if after_status_id is not None:
        body["after_status_id"] = after_status_id
    if before_status_id is not None:
        body["before_status_id"] = before_status_id
    return write(client, "PATCH", f"/projects/{project_id}/statuses/{status_id}", json=body)


def _delete_status_plan(client: DispatchClient, project_id: int, status_id: int) -> safety.Plan:
    status = _find_status(client, project_id, status_id)
    probe = all_rows(
        client,
        "GET",
        f"/projects/{project_id}/tasks",
        params={"status_id": [status_id], "limit": 1},
    )
    target = {
        "project_id": project_id,
        **{
            key: status[key]
            for key in ("id", "name", "category", "is_default", "wip_limit", "updated_at")
            if status.get(key) is not None
        },
        "has_tasks": bool(probe),
    }
    return safety.Plan(
        tool="delete_status",
        action="delete status",
        arguments={"project_id": project_id, "status_id": status_id},
        target=target,
        note=(
            "The API refuses to delete the last status, the default status, or a status "
            "that still owns tasks (including soft-deleted ones)."
        ),
    )


@runtime.dispatch_errors
def do_delete_status(
    client: DispatchClient,
    project_id: int,
    status_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_status",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_status_plan(client, project_id, status_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/statuses/{status_id}")


def _register_create_status() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_status(
        project_id: ProjectId,
        name: str,
        category: StatusCategory,
        color: str | None = None,
        wip_limit: int | None = None,
        is_default: bool | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a status (board column) in a project (returns status)."""
        return do_create_status(
            runtime.get_client(),
            project_id,
            name,
            category,
            color=color,
            wip_limit=wip_limit,
            is_default=is_default,
            idempotency_key=idempotency_key,
        )


def _register_update_status() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_status(
        project_id: ProjectId,
        status_id: StatusId,
        name: str | None = None,
        category: StatusCategory | None = None,
        color: str | None = None,
        wip_limit: int | None = None,
        is_default: bool | None = None,
        after_status_id: StatusId | None = None,
        before_status_id: StatusId | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update or reorder a status (>=1 field); omitted fields unchanged."""
        return do_update_status(
            runtime.get_client(),
            project_id,
            status_id,
            name=name,
            category=category,
            color=color,
            wip_limit=wip_limit,
            is_default=is_default,
            after_status_id=after_status_id,
            before_status_id=before_status_id,
            expected_updated_at=expected_updated_at,
        )


def _register_delete_status() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_status(
        project_id: ProjectId,
        status_id: StatusId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a status; dry_run previews, confirm=true applies."""
        return do_delete_status(
            runtime.get_client(), project_id, status_id, confirm, dry_run, plan_token
        )


_WRITE_REGISTRARS = (
    _register_create_status,
    _register_update_status,
    _register_delete_status,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "StatusCategory",
    "do_create_status",
    "do_delete_status",
    "do_list_statuses",
    "do_update_status",
    "list_statuses",
    "register_writes",
]
