"""Status read tools (projects have no single-status GET route)."""

from __future__ import annotations

from typing import Any, Literal

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import deleted, paged_all, write
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import Confirm, Limit, Page, ProjectId, StatusId

StatusCategory = Literal["todo", "in_progress", "done"]


@runtime.dispatch_errors
def do_list_statuses(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /projects/{project_id}/statuses is unpaginated server-side.
    return paged_all(client, "GET", f"/projects/{project_id}/statuses", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_statuses(project_id: ProjectId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a project's statuses in board order (paginated ListResult)."""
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
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "category": category}
    if color is not None:
        body["color"] = color
    if wip_limit is not None:
        body["wip_limit"] = wip_limit
    if is_default is not None:
        body["is_default"] = is_default
    return write(client, "POST", f"/projects/{project_id}/statuses", json=body)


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
) -> dict[str, Any]:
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


@runtime.dispatch_errors
def do_delete_status(
    client: DispatchClient, project_id: int, status_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_status")
    return deleted(client, "DELETE", f"/projects/{project_id}/statuses/{status_id}")


def _register_create_status() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_status(
        project_id: ProjectId,
        name: str,
        category: StatusCategory,
        color: str | None = None,
        wip_limit: int | None = None,
        is_default: bool | None = None,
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
        )


def _register_update_status() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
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
    ) -> dict[str, Any]:
        """Update or reorder a status; omitted fields unchanged (None omits)."""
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
        )


def _register_delete_status() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_status(
        project_id: ProjectId, status_id: StatusId, confirm: Confirm = False
    ) -> DeletedResult:
        """Delete a status (requires confirm=true)."""
        return do_delete_status(runtime.get_client(), project_id, status_id, confirm)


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
