"""Small helpers shared by the domain modules."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient, validate_page
from dispatch_mcp.results import DeletedResult, ListResult, SuccessResult, list_result


def paged(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    page: int = 1,
    limit: int = 50,
    items_key: str | None = None,
) -> ListResult:
    """Fetch one page and return the standard pagination envelope."""
    return client.list_page(
        method,
        path,
        params=params,
        page=page,
        limit=limit,
        items_key=items_key,
    )


def _rows(payload: Any) -> list[dict[str, Any]]:
    """Extract rows from an Items[...] envelope or a bare array."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("items", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
    raise ValueError("expected an Items[...] envelope or a bare array from the Dispatch API")


def paged_all(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    page: int = 1,
    limit: int = 50,
) -> ListResult:
    """Fetch a whole unpaginated list and slice one page out of it locally.

    Some Dispatch endpoints (workspaces, projects, members, boards,
    statuses) accept no page/limit at all and return everything, so the
    page/limit+1 probe in paged() would re-return the first page forever.
    Fetch the full list instead, then slice: total_count is the real row
    count and has_more/next_page are honest about the local window.
    """
    page, limit = validate_page(page, limit)
    payload = client.request(method, path, params=params)
    rows = _rows(payload)
    start = (page - 1) * limit
    window = rows[start : start + limit + 1]
    return list_result(
        window,
        page=page,
        limit=limit,
        total_count=len(rows),
        query_id=runtime.current_query_id() or runtime.new_correlation_id(),
    )


def paged_offset(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    page: int = 1,
    limit: int = 50,
) -> ListResult:
    """Fetch one offset/limit page and return the standard envelope.

    For endpoints that paginate server-side with limit/offset (project
    task lists): page maps to offset=(page-1)*limit, and one extra probe
    row (limit+1) makes has_more reliable. The server sends no total, so
    total_count is None.
    """
    page, limit = validate_page(page, limit)
    query = dict(params or {})
    query["offset"] = (page - 1) * limit
    query["limit"] = limit + 1
    rows = _rows(client.request(method, path, params=query))
    return list_result(
        rows,
        page=page,
        limit=limit,
        total_count=None,
        query_id=runtime.current_query_id() or runtime.new_correlation_id(),
    )


def paged_cursor(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    page: int = 1,
    limit: int = 50,
    cursor_param: str,
    cursor_start: int | None = None,
    descending: bool = False,
) -> ListResult:
    """Fetch one page from an id-cursor endpoint (activity, inbox).

    Ascending cursors (after_id) return rows with id > cursor; descending
    cursors (before_id) return rows with id < cursor, newest first. The
    server has no page/offset concept, so reaching page N walks the cursor
    forward page by page (limit+1 probe rows each hop), discarding earlier
    pages. cursor_start seeds the first hop (0 for ascending, None meaning
    "from the newest" for descending).
    """
    page, limit = validate_page(page, limit)
    query_id = runtime.current_query_id() or runtime.new_correlation_id()
    cursor = cursor_start

    def fetch(cursor_value: int | None) -> list[dict[str, Any]]:
        query = dict(params or {})
        if descending:
            if cursor_value is not None:
                query[cursor_param] = cursor_value
        else:
            query[cursor_param] = cursor_value if cursor_value is not None else 0
        query["limit"] = limit + 1
        return _rows(client.request(method, path, params=query))

    for _ in range(1, page):
        rows = fetch(cursor)
        if len(rows) <= limit:
            return list_result([], page=page, limit=limit, total_count=None, query_id=query_id)
        last_id = rows[limit - 1].get("id")
        if not isinstance(last_id, int) or isinstance(last_id, bool):
            raise ValueError("expected integer 'id' cursor field from the Dispatch API")
        cursor = last_id
    return list_result(fetch(cursor), page=page, limit=limit, total_count=None, query_id=query_id)


def one(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fetch a single JSON object."""
    payload = client.request(method, path, params=params)
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object from the Dispatch API")
    return payload


def write(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Perform a mutation and normalize an empty body into a success envelope."""
    payload = client.request(method, path, params=params, json=json)
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, list):
        return {"items": payload}
    return {"success": True}


def deleted(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> DeletedResult:
    """Perform a delete and return the standard deletion envelope."""
    resp = client.request_response(method, path, params=params, json=json)
    return {"deleted": True, "status": resp.status_code}


def success(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> SuccessResult:
    """Perform a write whose response body is not needed."""
    resp = client.request_response(method, path, params=params, json=json)
    return {"success": True, "status": resp.status_code}


__all__ = [
    "deleted",
    "one",
    "paged",
    "paged_all",
    "paged_cursor",
    "paged_offset",
    "success",
    "write",
]
