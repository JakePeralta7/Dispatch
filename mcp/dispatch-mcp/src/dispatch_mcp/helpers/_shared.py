"""Small helpers shared by the domain modules."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from dispatch_mcp import operations, runtime, safety
from dispatch_mcp.client import DispatchClient, ExecutionResult, validate_page
from dispatch_mcp.results import (
    DeletedResult,
    ListResult,
    SuccessResult,
    json_value,
    list_result,
)


def _execute_result(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> ExecutionResult:
    """Run one route through ``client.execute``.

    The route table maps every helper path to a declared operation id, so the
    domain helpers execute operations instead of building HTTP requests. The
    raw-path branch is a safety net for routes added after the table.
    """
    resolved = operations.resolve(method, path)
    if resolved is not None:
        return client.execute(
            resolved.operation_id,
            path_params=resolved.path_params,
            query=params,
            body=json,
            idempotency_key=idempotency_key,
        )
    resp = client.request_response(method, path, params=params, json=json)
    data = None if resp.status_code == 204 or not resp.content else resp.json()
    return ExecutionResult(
        operation_id=f"undeclared:{method.upper()} {path}",
        status=resp.status_code,
        data=data,
        headers=dict(resp.headers),
        request_id=resp.headers.get("x-request-id"),
    )


def _execute(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json: dict[str, Any] | None = None,
) -> Any:
    """Execute one route and return its plain JSON payload."""
    return json_value(_execute_result(client, method, path, params=params, json=json).data)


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
    payload = _execute(client, method, path, params=params)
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
    rows = _rows(_execute(client, method, path, params=query))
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
        return _rows(_execute(client, method, path, params=query))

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
    payload = _execute(client, method, path, params=params)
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
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Perform a mutation and normalize an empty body into a success envelope."""
    result = _execute_result(
        client, method, path, params=params, json=json, idempotency_key=idempotency_key
    )
    payload = json_value(result.data)
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, list):
        return {"items": payload}
    return {"success": True, "status": result.status}


def upload(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    body: bytes,
) -> dict[str, Any]:
    """Execute one raw-body (multipart) route and return its JSON object payload."""
    resolved = operations.resolve(method, path)
    if resolved is None:
        raise ValueError(f"undeclared route: {method.upper()} {path}")
    payload = json_value(
        client.execute(
            resolved.operation_id,
            path_params=resolved.path_params,
            body=body,
        ).data
    )
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object from the Dispatch API")
    return payload


def deleted(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> DeletedResult:
    """Perform a delete and return the standard deletion envelope."""
    result = _execute_result(client, method, path, params=params, json=json)
    return {"deleted": True, "status": result.status}


def success(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> SuccessResult:
    """Perform a write whose response body is not needed."""
    result = _execute_result(client, method, path, params=params, json=json)
    return {"success": True, "status": result.status}


def all_rows(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Fetch a full unpaginated list as rows (for lookups, not for tools)."""
    return _rows(_execute(client, method, path, params=params))


def require_mutable(tool: str, **fields: Any) -> None:
    """Reject an update call that changes nothing.

    None/omitted means "unchanged" for every update tool, so a call with only
    identifiers would silently issue a no-op PATCH; make it an explicit error
    instead.
    """
    if any(value is not None for value in fields.values()):
        return
    names = ", ".join(fields)
    raise runtime.DispatchMcpError(
        "INVALID_INPUT",
        f"{tool}: pass at least one mutable field ({names}); omitted/None fields are unchanged",
    )


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _same_timestamp(left: Any, right: Any) -> bool:
    parsed_left, parsed_right = _parse_timestamp(left), _parse_timestamp(right)
    if parsed_left is not None and parsed_right is not None:
        if (parsed_left.tzinfo is None) != (parsed_right.tzinfo is None):
            return False
        return parsed_left == parsed_right
    return str(left) == str(right)


def check_updated_at(current: Mapping[str, Any], expected: str | None, resource: str) -> None:
    """Enforce an optional optimistic-concurrency precondition.

    The check happens before the write; a concurrent change after the check
    can still slip through, so the API's own version check remains the
    authority where it exists (tasks).
    """
    if expected is None:
        return
    actual = current.get("updated_at")
    if not _same_timestamp(actual, expected):
        raise runtime.DispatchMcpError(
            "CONFLICT",
            f"{resource} changed since it was read: expected updated_at={expected!r}, "
            f"current updated_at={actual!r} (id={current.get('id')!r}); re-read it and retry",
        )


def destructive_gate(
    action: str,
    *,
    confirm: bool,
    dry_run: bool,
    plan_token: str | None,
    plan: Callable[[], safety.Plan],
) -> DeletedResult | None:
    """Apply the shared preview/confirm/token gates for a destructive tool.

    Returns the dry-run preview when `dry_run` is true; otherwise enforces
    `confirm=true` (always) and, when a token is supplied, that the target
    still matches the preview that issued it. A `None` return means the
    caller may perform the delete.
    """
    if dry_run:
        return plan().preview()
    runtime.require_confirm(confirm, action)
    if plan_token is not None:
        plan().verify(plan_token)
    return None


__all__ = [
    "all_rows",
    "check_updated_at",
    "deleted",
    "destructive_gate",
    "one",
    "paged",
    "paged_all",
    "paged_cursor",
    "paged_offset",
    "require_mutable",
    "success",
    "upload",
    "write",
]
