"""Task comment read tools."""

from __future__ import annotations

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import paged_all
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import Limit, Page, TaskId


@runtime.dispatch_errors
def do_list_task_comments(
    client: DispatchClient, task_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /tasks/{id}/comments is unpaginated server-side, oldest first.
    return paged_all(client, "GET", f"/tasks/{task_id}/comments", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_task_comments(task_id: TaskId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a task's comments, oldest first (paginated ListResult)."""
    return do_list_task_comments(runtime.get_client(), task_id, page, limit)


def register_writes() -> None:
    """Comment writes land in Task 4; nothing registers here yet."""


__all__ = ["do_list_task_comments", "list_task_comments", "register_writes"]
