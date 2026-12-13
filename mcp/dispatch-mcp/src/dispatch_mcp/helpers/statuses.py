"""Status read tools (projects have no single-status GET route)."""

from __future__ import annotations

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import paged_all
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import Limit, Page, ProjectId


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


def register_writes() -> None:
    """Status writes land in Task 4; nothing registers here yet."""


__all__ = ["do_list_statuses", "list_statuses", "register_writes"]
