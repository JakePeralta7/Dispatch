"""The only place dispatch-mcp talks HTTP.

Provides a small, pagination-aware wrapper around an httpx.Client so domain
helpers never touch httpx directly. All paths are joined onto
{DISPATCH_URL}/api/v1.
"""

from __future__ import annotations

from typing import Any

import httpx

from dispatch_mcp import runtime
from dispatch_mcp._version import __version__
from dispatch_mcp.results import ListResult, list_result

MAX_PAGE_LIMIT = runtime.DEFAULT_MAX_ROWS

_DEFAULT_LIMITS = httpx.Limits(
    max_connections=20,
    max_keepalive_connections=5,
    keepalive_expiry=30.0,
)


def create_transport(
    *, verify: bool = True, limits: httpx.Limits | None = None
) -> httpx.BaseTransport:
    """Create an HTTP transport with pooling and the requested TLS policy."""
    return httpx.HTTPTransport(verify=verify, limits=limits or _DEFAULT_LIMITS)


def json_body(resp: httpx.Response) -> dict[str, Any]:
    """Return a JSON object, or a small success envelope for empty bodies."""
    if resp.status_code == 204 or not resp.content:
        return {"success": True, "status": resp.status_code}
    try:
        payload = resp.json()
    except ValueError:
        return {"success": True, "status": resp.status_code}
    if isinstance(payload, dict):
        return payload
    return {"items": payload, "status": resp.status_code}


def validate_page(page: int, limit: int, max_rows: int | None = None) -> tuple[int, int]:
    """Validate and clamp the page/limit pair used by paginated list tools."""
    if not isinstance(page, int) or isinstance(page, bool) or page < 1:
        raise ValueError(f"page: must be >= 1 (got {page!r})")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError(f"limit: must be >= 1 (got {limit!r})")
    cap = runtime.get_max_rows() if max_rows is None else max_rows
    return page, min(limit, cap)


def pagination_params(page: int | None = None, limit: int | None = None) -> dict[str, Any]:
    """Build page/limit query params, clamping limit to the cap."""
    params: dict[str, Any] = {}
    if page is not None:
        if page < 1:
            raise ValueError(f"page: must be >= 1 (got {page})")
        params["page"] = page
    if limit is not None:
        if limit < 1:
            raise ValueError(f"limit: must be >= 1 (got {limit})")
        params["limit"] = min(limit, runtime.get_max_rows())
    return params


def _header_total(resp: httpx.Response) -> int | None:
    raw = resp.headers.get("x-total-count")
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except TypeError, ValueError:
        return None


def _body_total(body: Any) -> int | None:
    if not isinstance(body, dict):
        return None
    value = body.get("total_count")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _extract_rows(
    body: Any, items_key: str | None = None
) -> tuple[list[dict[str, Any]], int | None]:
    """Normalize Dispatch Items envelopes and bare arrays."""
    if isinstance(body, list):
        return body, None
    if not isinstance(body, dict):
        return [], None

    keys: list[str] = []
    if items_key:
        keys.append(items_key)
    keys.extend(("items", "data", "workflow_runs", "workflows", "jobs"))
    for key in keys:
        value = body.get(key)
        if isinstance(value, list):
            return value, _body_total(body)
    return [], _body_total(body)


def list_page(
    client: DispatchClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    page: int = 1,
    limit: int = 50,
    items_key: str | None = None,
) -> ListResult:
    """Fetch one page plus a probe row and return the standard envelope.

    Requesting limit + 1 rows makes has_more reliable even when the server
    omits a total count. total_count prefers the x-total-count header and
    falls back to a body total_count, else None. Dispatch list endpoints
    return an Items envelope ({"items": [...]}) with no total, so
    total_count is usually None there.
    """
    page, limit = validate_page(page, limit)
    query = dict(params or {})
    query["page"] = page
    query["limit"] = limit + 1
    resp = client.request_response(method, path, params=query)
    body: Any = resp.json() if resp.content else []
    rows, body_total = _extract_rows(body, items_key)
    total = _header_total(resp)
    if total is None:
        total = body_total
    return list_result(
        rows,
        page=page,
        limit=limit,
        total_count=total,
        query_id=runtime.current_query_id() or runtime.new_correlation_id(),
    )


class DispatchClient:
    """HTTP client for the Dispatch REST API (base URL includes /api/v1)."""

    def __init__(
        self,
        base_url: str,
        *,
        api_token: str = "",
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        verify: bool = True,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        if not normalized:
            raise ValueError("base_url: must not be empty")
        if not normalized.endswith("/api/v1"):
            normalized = f"{normalized}/api/v1"
        self.base_url = normalized
        self.timeout = timeout
        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": f"dispatch-mcp/{__version__}",
        }
        if api_token:
            headers["Authorization"] = f"Bearer {api_token}"
        client_kwargs: dict[str, Any] = {
            "base_url": normalized,
            "headers": headers,
            "timeout": timeout,
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        else:
            client_kwargs["verify"] = verify
        self._client = httpx.Client(**client_kwargs)

    def request_response(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Send a request and return the response, raising on non-2xx.

        Non-GET methods are refused in read-only mode. HTTP errors are
        translated from Dispatch {code, message, fields} bodies into a
        coded DispatchMcpError; transport errors propagate for the
        dispatch_errors decorator to map.
        """
        if method.upper() != "GET":
            runtime.ensure_writes_allowed()
        url = path if path.startswith("/") else f"/{path}"
        resp = self._client.request(method, url, params=params, json=json)
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise runtime.dispatch_error_from_http(exc) from exc
        return resp

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        """Send a request and return the parsed JSON body.

        Empty bodies (for example 204 deletes) return a small success
        envelope {"success": True, "status": <code>}.
        """
        resp = self.request_response(method, path, params=params, json=json)
        if resp.status_code == 204 or not resp.content:
            return {"success": True, "status": resp.status_code}
        try:
            return resp.json()
        except ValueError:
            return {"success": True, "status": resp.status_code}

    def list_page(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        page: int = 1,
        limit: int = 50,
        items_key: str | None = None,
    ) -> ListResult:
        """Fetch one page and return the standard ListResult envelope."""
        return list_page(
            self,
            method,
            path,
            params=params,
            page=page,
            limit=limit,
            items_key=items_key,
        )

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()


__all__ = [
    "MAX_PAGE_LIMIT",
    "DispatchClient",
    "create_transport",
    "json_body",
    "list_page",
    "pagination_params",
    "validate_page",
]
