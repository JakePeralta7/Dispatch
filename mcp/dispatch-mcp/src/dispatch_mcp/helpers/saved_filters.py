"""Saved-filter read tools."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import one, paged_all
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import Limit, Page, ProjectId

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


def register_writes() -> None:
    """Saved-filter writes land in Task 4; nothing registers here yet."""


__all__ = [
    "do_get_saved_filter",
    "do_list_saved_filters",
    "get_saved_filter",
    "list_saved_filters",
    "register_writes",
]
