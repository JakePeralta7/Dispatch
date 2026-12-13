"""Cross-project task search tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient, validate_page
from dispatch_mcp.helpers._shared import _rows
from dispatch_mcp.results import ListResult, list_result
from dispatch_mcp.schema import Limit, Page


@runtime.dispatch_errors
def do_search(client: DispatchClient, q: str, page: int = 1, limit: int = 50) -> ListResult:
    # GET /search accepts only q + limit (server-capped top hits, no
    # offset/cursor/total), so fetch page*limit+1 hits and slice locally.
    page, limit = validate_page(page, limit)
    payload: Any = client.request("GET", "/search", params={"q": q, "limit": page * limit + 1})
    rows = _rows(payload)
    start = (page - 1) * limit
    return list_result(
        rows[start : start + limit + 1],
        page=page,
        limit=limit,
        total_count=None,
        query_id=runtime.current_query_id() or runtime.new_correlation_id(),
    )


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def search(q: str, page: Page = 1, limit: Limit = 50) -> ListResult:
    """Search visible tasks by key/title/description/comments (paginated)."""
    return do_search(runtime.get_client(), q, page, limit)


def register_writes() -> None:
    """Search has no write tools (writes land in Task 4)."""


__all__ = ["do_search", "register_writes", "search"]
