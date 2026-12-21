"""Cross-project task search tools."""

from __future__ import annotations

from typing import Any, Literal

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient, validate_page
from dispatch_mcp.helpers._shared import _rows
from dispatch_mcp.results import ListResult, list_result, pagination_hint
from dispatch_mcp.schema import Detail, Limit, Page, ProjectId, StatusId, UserId

SearchType = Literal["task", "subtask"]


@runtime.dispatch_errors
def do_search(
    client: DispatchClient,
    q: str,
    page: int = 1,
    limit: int = 20,
    *,
    project_id: list[int] | None = None,
    status_id: list[int] | None = None,
    assignee_id: int | None = None,
    assignee_me: bool = False,
    search_type: SearchType | None = None,
) -> ListResult:
    # GET /search is cursor-paginated (the body carries next_cursor), so
    # reaching page N walks the opaque cursor page by page, discarding
    # earlier pages exactly like the activity cursor helper.
    page, limit = validate_page(page, limit)
    # The API caps search pages at 50; clamp here so has_more stays honest.
    limit = min(limit, 50)
    if assignee_me and assignee_id is not None:
        raise ValueError("assignee_id and assignee_me are mutually exclusive")
    params: dict[str, Any] = {"q": q}
    if project_id:
        params["project_id"] = project_id
    if status_id:
        params["status_id"] = status_id
    if assignee_me:
        params["assignee_id"] = "me"
    elif assignee_id is not None:
        params["assignee_id"] = str(assignee_id)
    if search_type is not None:
        params["type"] = search_type
    query_id = runtime.current_query_id() or runtime.new_correlation_id()
    cursor: str | None = None

    def fetch(cursor_value: str | None, probe: int) -> Any:
        query = dict(params, limit=probe)
        if cursor_value is not None:
            query["cursor"] = cursor_value
        return client.request("GET", "/search", params=query)

    for _ in range(1, page):
        payload: Any = fetch(cursor, limit)
        rows = _rows(payload)
        next_cursor = payload.get("next_cursor") if isinstance(payload, dict) else None
        if len(rows) < limit or not isinstance(next_cursor, str):
            return list_result([], page=page, limit=limit, total_count=None, query_id=query_id)
        cursor = next_cursor
    payload = fetch(cursor, limit + 1)
    rows = _rows(payload)
    result = list_result(rows, page=page, limit=limit, total_count=None, query_id=query_id)
    # At the API's 50-row cap the probe is clamped away, but the server still
    # reports a next cursor: trust it so has_more/next_page stay honest.
    next_cursor = payload.get("next_cursor") if isinstance(payload, dict) else None
    if not result["has_more"] and isinstance(next_cursor, str) and len(rows) >= limit:
        result["has_more"] = True
        result["next_page"] = page + 1
        result["hint"] = pagination_hint(page, limit)
    return result


@runtime.tool(annotations=runtime.READ_ONLY)
def search(
    q: str,
    page: Page = 1,
    limit: Limit = 20,
    *,
    project_id: list[ProjectId] | None = None,
    status_id: list[StatusId] | None = None,
    assignee_id: UserId | None = None,
    assignee_me: bool = False,
    search_type: SearchType | None = None,
    detail: Detail = "detailed",
) -> ListResult:
    """Search visible tasks by keyword across projects. Not list_tasks or get_task."""
    return do_search(
        runtime.get_client(),
        q,
        page,
        limit,
        project_id=project_id,
        status_id=status_id,
        assignee_id=assignee_id,
        assignee_me=assignee_me,
        search_type=search_type,
    )


def register_writes() -> None:
    """Search has no write tools."""


__all__ = ["SearchType", "do_search", "register_writes", "search"]
