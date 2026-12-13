"""Board read tools (projects have no single-board GET route)."""

from __future__ import annotations

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import paged_all
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import Limit, Page, ProjectId


@runtime.dispatch_errors
def do_list_boards(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /projects/{project_id}/boards is unpaginated server-side.
    return paged_all(client, "GET", f"/projects/{project_id}/boards", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_boards(project_id: ProjectId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a project's boards (paginated ListResult; sliced client-side)."""
    return do_list_boards(runtime.get_client(), project_id, page, limit)


def register_writes() -> None:
    """Board writes land in Task 4; nothing registers here yet."""


__all__ = ["do_list_boards", "list_boards", "register_writes"]
