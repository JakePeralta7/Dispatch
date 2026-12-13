"""Typed result envelopes returned by the tool helpers.

Returning TypedDicts instead of dict[str, Any] lets the MCP SDK publish a
real outputSchema and validate structuredContent.
"""

from __future__ import annotations

from typing import Any, TypedDict


class ListResult(TypedDict):
    """Uniform envelope for paginated list tools."""

    items: list[dict[str, Any]]
    total_count: int | None
    returned_count: int
    has_more: bool
    next_page: int | None
    query_id: str


class DeletedResult(TypedDict):
    """Envelope for delete operations."""

    deleted: bool
    status: int


class SuccessResult(TypedDict):
    """Envelope for writes that return no JSON body."""

    success: bool
    status: int


def list_result(
    rows: list[dict[str, Any]],
    *,
    page: int,
    limit: int,
    total_count: int | None,
    query_id: str,
) -> ListResult:
    """Trim the probe row and build the standard pagination envelope."""
    has_more = len(rows) > limit
    items = rows[:limit]
    return {
        "items": items,
        "total_count": total_count,
        "returned_count": len(items),
        "has_more": has_more,
        "next_page": page + 1 if has_more else None,
        "query_id": query_id,
    }


__all__ = [
    "DeletedResult",
    "ListResult",
    "SuccessResult",
    "list_result",
]
