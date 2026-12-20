"""Typed result envelopes returned by the tool helpers.

Returning TypedDicts instead of dict[str, Any] lets the MCP SDK publish a
real outputSchema and validate structuredContent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NotRequired, TypedDict

from pydantic import BaseModel


class ListResult(TypedDict):
    """Uniform envelope for paginated list tools."""

    items: list[dict[str, Any]]
    total_count: int | None
    returned_count: int
    has_more: bool
    next_page: int | None
    query_id: str


class DeletedResult(TypedDict):
    """Envelope for delete operations, including their dry-run previews.

    A real delete returns `deleted`/`status`. A dry run returns
    `deleted: false`, `status: 0`, `dry_run: true` and a `plan` holding the
    affected target and its `plan_token`; nothing was deleted.
    """

    deleted: bool
    status: int
    dry_run: NotRequired[bool]
    plan: NotRequired[dict[str, Any]]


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


def json_value(data: Any) -> Any:
    """Convert a dispatch-client result payload to plain JSON data.

    Pydantic wire models (including ``RootModel`` wrappers) are dumped with
    ``model_dump(mode="json")``; mappings are copied as plain dicts; anything
    else (lists, scalars, ``None``) passes through.
    """
    if isinstance(data, BaseModel):
        return data.model_dump(mode="json")
    if isinstance(data, Mapping):
        return dict(data)
    if isinstance(data, (list, tuple)):
        return [json_value(item) for item in data]
    return data


def object_value(data: Any) -> dict[str, Any]:
    """Return a JSON object payload or fail with the legacy message."""
    value = json_value(data)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object from the Dispatch API")
    return value


__all__ = [
    "DeletedResult",
    "ListResult",
    "SuccessResult",
    "json_value",
    "list_result",
    "object_value",
]
