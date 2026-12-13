"""Small helpers shared by the domain modules."""

from __future__ import annotations

from typing import Any

from dispatch_mcp.client import DispatchClient
from dispatch_mcp.results import DeletedResult, ListResult, SuccessResult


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


__all__ = ["deleted", "one", "paged", "success", "write"]
