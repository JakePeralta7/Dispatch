"""Typed result envelopes returned by the tool helpers.

Returning TypedDicts instead of dict[str, Any] lets the MCP SDK publish a
real outputSchema and validate structuredContent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NotRequired, TypedDict

from pydantic import BaseModel

# Keys omitted from concise list/get responses: rich-text duplicates,
# free-form payloads and nested collections that dominate token cost while
# their ids remain available. Concise mode keeps identifiers, keys, titles,
# status, dates, counts and timestamps.
CONCISE_DROP_KEYS = frozenset(
    {
        "description_json",
        "description_text",
        "body_json",
        "body_text",
        "custom_fields",
        "custom_field_values",
        "snapshot",
        "payload",
        "config",
        "changes",
        "reactions",
        "widgets",
        "subtasks",
        "relations",
        "tags",
        "watchers",
        "assignees",
        "creator",
        "actor",
        "author",
        "assignee",
        "criteria",
        "filters",
        "actions",
        "conditions",
        "trigger_config",
        "approvers",
        "history",
        "visible_columns",
        "sort",
        "group_by",
    }
)


# Concise output normally drops bulky collections; dashboard result tools keep
# their widgets (the actual report) and filter context because otherwise the
# concise answer would carry no report data.
CONCISE_KEEP_BY_TOOL: dict[str, frozenset[str]] = {
    "get_dashboard": frozenset({"widgets", "filters"}),
    "get_dashboard_data": frozenset({"widgets", "filters"}),
    "get_project_dashboard": frozenset({"widgets", "filters"}),
}


class ListResult(TypedDict):
    """Uniform envelope for paginated list tools."""

    items: list[dict[str, Any]]
    total_count: int | None
    returned_count: int
    has_more: bool
    next_page: int | None
    query_id: str
    hint: NotRequired[str]


class PlanResult(TypedDict):
    """Dry-run preview returned by a destructive tool."""

    tool: str
    action: str
    affected_count: int
    target: dict[str, Any]
    plan_token: str
    plan_token_expires_at: str
    note: NotRequired[str]


class DeletedResult(TypedDict):
    """Envelope for delete operations, including their dry-run previews.

    A real delete returns `deleted`/`status`. A dry run returns
    `deleted: false`, `status: 0`, `dry_run: true` and a `plan` holding the
    affected target and its `plan_token`; nothing was deleted.
    """

    deleted: bool
    status: int
    dry_run: NotRequired[bool]
    plan: NotRequired[PlanResult]


class SuccessResult(TypedDict):
    """Envelope for writes that return no JSON body."""

    success: bool
    status: int


class ExportProjectResult(TypedDict, total=False):
    """Verbatim project export JSON document (server-defined archive)."""

    format_version: str
    source_project_key: str
    project: dict[str, Any]
    statuses: list[dict[str, Any]]
    boards: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    comments: list[dict[str, Any]]
    truncated: bool


class ExportWorkspaceResult(TypedDict):
    """Composed workspace export: one capped project archive per project."""

    workspace_id: int
    projects: list[ExportProjectResult]
    skipped: list[dict[str, Any]]
    truncated: bool
    query_id: str


class DashboardCsvResult(TypedDict):
    """Raw CSV export of a dashboard's widget results."""

    dashboard_id: int
    format: str
    csv: str


class TimeCsvResult(TypedDict):
    """Raw CSV export of a timesheet or a project's time entries."""

    format: str
    csv: str
    workspace_id: NotRequired[int]
    user_id: NotRequired[int]
    project_id: NotRequired[int]


class ToolSummary(TypedDict):
    """One tool summary returned by `search_tools`."""

    name: str
    title: str
    toolset: str
    description: str
    read_only: bool
    destructive: bool
    idempotent: bool


class SearchToolsResult(TypedDict):
    """Envelope returned by `search_tools`."""

    query: str
    tools: list[ToolSummary]
    total_count: int
    returned_count: int
    has_more: bool
    hint: NotRequired[str]


class ToolDetailsResult(TypedDict):
    """Full definition returned by `get_tool_details`."""

    name: str
    title: str
    description: str
    toolset: str
    annotations: dict[str, bool]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None


def pagination_hint(page: int, limit: int) -> str:
    """Build the next-page hint, preserving the caller's active limit."""
    from dispatch_mcp import runtime

    return (
        f"More rows available: call again with page={page + 1} and limit={limit} "
        f"(limit defaults to {runtime.DEFAULT_LIST_LIMIT} and is capped at "
        f"{runtime.get_max_rows()}), or narrow the filters. Use detail='concise' "
        "for compact rows."
    )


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
    result: ListResult = {
        "items": items,
        "total_count": total_count,
        "returned_count": len(items),
        "has_more": has_more,
        "next_page": page + 1 if has_more else None,
        "query_id": query_id,
    }
    if has_more:
        result["hint"] = pagination_hint(page, limit)
    return result


def compact_item(item: Mapping[str, Any], *, keep: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Drop heavy or empty fields from one object for concise output."""
    compacted: dict[str, Any] = {}
    for key, value in item.items():
        if key in CONCISE_DROP_KEYS and key not in keep:
            continue
        if value is None or value == "" or value == [] or value == {}:
            continue
        compacted[key] = value
    return compacted


def compact_result(result: Any, *, tool_name: str | None = None) -> Any:
    """Apply concise projection to a list envelope or single object."""
    if isinstance(result, dict):
        items = result.get("items")
        if isinstance(items, list) and "returned_count" in result and "has_more" in result:
            envelope = dict(result)
            envelope["items"] = [
                compact_item(item) if isinstance(item, dict) else item for item in items
            ]
            return envelope
        keep = CONCISE_KEEP_BY_TOOL.get(tool_name or "", frozenset())
        return compact_item(result, keep=keep)
    return result


def json_value(data: Any) -> Any:
    """Convert a dispatch-client result payload to plain JSON data.

    Pydantic wire models (including `RootModel` wrappers) are dumped with
    `model_dump(mode="json")`; mappings are copied as plain dicts; anything
    else (lists, scalars, `None`) passes through.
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
    "CONCISE_DROP_KEYS",
    "CONCISE_KEEP_BY_TOOL",
    "DashboardCsvResult",
    "DeletedResult",
    "ExportProjectResult",
    "ExportWorkspaceResult",
    "ListResult",
    "PlanResult",
    "SearchToolsResult",
    "SuccessResult",
    "ToolDetailsResult",
    "ToolSummary",
    "compact_item",
    "compact_result",
    "json_value",
    "list_result",
    "object_value",
    "pagination_hint",
]
