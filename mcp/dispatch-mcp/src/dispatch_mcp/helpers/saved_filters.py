"""Saved-filter read tools."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import deleted, one, paged_all, write
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import Confirm, Limit, Page, ProjectId

SavedFilterId = Annotated[
    int,
    Field(description="Saved filter id.", ge=1),
]


@runtime.dispatch_errors
def do_list_saved_filters(
    client: DispatchClient, project_id: int | None = None, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /saved-filters is unpaginated server-side (optional project filter).
    params = {"project_id": project_id} if project_id is not None else None
    return paged_all(client, "GET", "/saved-filters", params=params, page=page, limit=limit)


@runtime.dispatch_errors
def do_get_saved_filter(client: DispatchClient, filter_id: int) -> dict[str, object]:
    return one(client, "GET", f"/saved-filters/{filter_id}")


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_saved_filters(
    project_id: ProjectId | None = None, page: Page = 1, limit: Limit = 50
) -> ListResult:
    """List the caller's saved filters (paginated ListResult)."""
    return do_list_saved_filters(runtime.get_client(), project_id, page, limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_saved_filter(filter_id: SavedFilterId) -> dict[str, object]:
    """Get one of the caller's saved filters by id (saved-filter object)."""
    return do_get_saved_filter(runtime.get_client(), filter_id)


@runtime.dispatch_errors
def do_create_saved_filter(
    client: DispatchClient,
    name: str,
    criteria: dict[str, Any],
    project_id: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "criteria": criteria}
    if project_id is not None:
        body["project_id"] = project_id
    return write(client, "POST", "/saved-filters", json=body)


@runtime.dispatch_errors
def do_update_saved_filter(
    client: DispatchClient,
    filter_id: int,
    name: str | None = None,
    project_id: int | None = None,
    criteria: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # None means omit, so an explicit-null rescope cannot be expressed here.
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if project_id is not None:
        body["project_id"] = project_id
    if criteria is not None:
        body["criteria"] = criteria
    return write(client, "PATCH", f"/saved-filters/{filter_id}", json=body)


@runtime.dispatch_errors
def do_delete_saved_filter(
    client: DispatchClient, filter_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_saved_filter")
    return deleted(client, "DELETE", f"/saved-filters/{filter_id}")


def _register_create_saved_filter() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_saved_filter(
        name: str,
        criteria: dict[str, Any],
        project_id: ProjectId | None = None,
    ) -> dict[str, Any]:
        """Save a filter for the caller (returns saved filter)."""
        return do_create_saved_filter(runtime.get_client(), name, criteria, project_id)


def _register_update_saved_filter() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_saved_filter(
        filter_id: SavedFilterId,
        name: str | None = None,
        project_id: ProjectId | None = None,
        criteria: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Update a saved filter; omitted (None) fields unchanged."""
        return do_update_saved_filter(
            runtime.get_client(), filter_id, name=name, project_id=project_id, criteria=criteria
        )


def _register_delete_saved_filter() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_saved_filter(filter_id: SavedFilterId, confirm: Confirm = False) -> DeletedResult:
        """Delete a saved filter (requires confirm=true)."""
        return do_delete_saved_filter(runtime.get_client(), filter_id, confirm)


_WRITE_REGISTRARS = (
    _register_create_saved_filter,
    _register_update_saved_filter,
    _register_delete_saved_filter,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "SavedFilterId",
    "do_create_saved_filter",
    "do_delete_saved_filter",
    "do_get_saved_filter",
    "do_list_saved_filters",
    "do_update_saved_filter",
    "get_saved_filter",
    "list_saved_filters",
    "register_writes",
]
