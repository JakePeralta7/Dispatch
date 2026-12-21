"""Tool discovery meta-tools (`search_tools`, `get_tool_details`).

They always stay exposed (even in read-only mode or with a narrowed
DISPATCH_TOOLSETS/DISPATCH_TOOLS scope) and only see tools that are actually
registered and exposed in this process, so they never advertise hidden or
write-only tools to a read-only client.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import Field

from dispatch_mcp import runtime, toolsets
from dispatch_mcp.results import SearchToolsResult, ToolDetailsResult, ToolSummary

SearchQuery = Annotated[
    str,
    Field(
        description=(
            "Keywords describing the action or resource (for example 'delete task' "
            "or 'custom field')."
        ),
        min_length=1,
        max_length=200,
    ),
]

SearchLimit = Annotated[
    int,
    Field(description="Maximum tool summaries to return (default 10, max 50).", ge=1, le=50),
]

ToolName = Annotated[
    str,
    Field(
        description="Exact tool name from search_tools or tools/list.", min_length=1, max_length=128
    ),
]

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "by",
        "do",
        "does",
        "for",
        "from",
        "in",
        "is",
        "it",
        "its",
        "no",
        "not",
        "of",
        "on",
        "or",
        "the",
        "this",
        "to",
        "use",
        "used",
        "uses",
        "using",
        "with",
    }
)


def _tokens(value: str, *, drop_stopwords: bool = False) -> set[str]:
    tokens = set(_TOKEN.findall(value.lower()))
    if drop_stopwords:
        reduced = {token for token in tokens if token not in _STOPWORDS}
        return reduced or tokens
    return tokens


def _annotation_flags(tool: Any) -> tuple[bool, bool, bool]:
    annotations = getattr(tool, "annotations", None)
    if annotations is None:
        return False, False, False
    return (
        bool(getattr(annotations, "read_only_hint", False)),
        bool(getattr(annotations, "destructive_hint", False)),
        bool(getattr(annotations, "idempotent_hint", False)),
    )


def _search_tools(query: str, toolset: str | None, limit: int) -> SearchToolsResult:
    text = query.strip()
    if not text:
        raise runtime.DispatchMcpError("INVALID_INPUT", "query must not be blank")
    if toolset is not None:
        toolset = toolset.strip().lower()
        if toolset not in toolsets.KNOWN_TOOLSETS:
            valid = ", ".join(sorted(toolsets.KNOWN_TOOLSETS))
            raise runtime.DispatchMcpError(
                "INVALID_INPUT", f"unknown toolset {toolset!r}; valid toolsets: {valid}"
            )
    query_lower = text.lower()
    query_tokens = _tokens(text, drop_stopwords=True)
    scored: list[tuple[int, str, ToolSummary]] = []
    for tool in runtime.list_exposed_tools():
        if tool.name in toolsets.META_TOOLS:
            continue
        owner = toolsets.toolset_for(tool.name)
        if toolset is not None and owner != toolset:
            continue
        name = tool.name.lower()
        title = tool.title or tool.name
        description = tool.description or ""
        name_tokens = _tokens(name)
        title_tokens = _tokens(title)
        desc_tokens = _tokens(description)
        score = 0
        if query_lower == name:
            score += 1000
        elif query_lower in name:
            score += 200
        if name.startswith(query_lower):
            score += 100
        if query_lower == owner:
            score += 80
        for token in query_tokens:
            if token in name_tokens:
                score += 30
            if token in title_tokens:
                score += 15
            if token == owner:
                score += 20
            if token in desc_tokens:
                score += 5
        if score <= 0:
            continue
        read_only, destructive, idempotent = _annotation_flags(tool)
        scored.append(
            (
                score,
                tool.name,
                {
                    "name": tool.name,
                    "title": title,
                    "toolset": owner,
                    "description": description,
                    "read_only": read_only,
                    "destructive": destructive,
                    "idempotent": idempotent,
                },
            )
        )
    scored.sort(key=lambda item: (-item[0], item[1]))
    total = len(scored)
    window = scored[:limit]
    result: SearchToolsResult = {
        "query": text,
        "tools": [item[2] for item in window],
        "total_count": total,
        "returned_count": len(window),
        "has_more": total > len(window),
    }
    if total > len(window):
        result["hint"] = (
            f"Showing {len(window)} of {total} matching tools; raise limit (max 50) "
            "or add keywords/toolset to narrow."
        )
    elif total == 0:
        result["hint"] = (
            "No available tool matched. Try broader keywords (for example 'task', "
            "'comment', 'dashboard'), pass toolset, or call get_tool_details on a "
            "known name."
        )
    return result


def _get_tool_details(name: str) -> ToolDetailsResult:
    if not runtime.tool_is_exposed(name):
        raise runtime.DispatchMcpError(
            "NOT_FOUND",
            f"tool {name!r} is not available; call search_tools to list available tools",
        )
    tool = runtime.get_exposed_tool(name)
    if tool is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND",
            f"tool {name!r} is not available; call search_tools to list available tools",
        )
    annotations = getattr(tool, "annotations", None)
    flags: dict[str, bool] = {}
    if annotations is not None:
        flags = {
            "read_only_hint": bool(getattr(annotations, "read_only_hint", False)),
            "destructive_hint": bool(getattr(annotations, "destructive_hint", False)),
            "idempotent_hint": bool(getattr(annotations, "idempotent_hint", False)),
            "open_world_hint": bool(getattr(annotations, "open_world_hint", False)),
        }
    return {
        "name": tool.name,
        "title": tool.title or tool.name,
        "description": tool.description or "",
        "toolset": toolsets.toolset_for(tool.name),
        "annotations": flags,
        "input_schema": tool.parameters or {},
        "output_schema": tool.output_schema,
    }


@runtime.tool(annotations=runtime.READ_ONLY, untrusted=False)
def search_tools(
    query: SearchQuery,
    toolset: str | None = None,
    limit: SearchLimit = 10,
) -> SearchToolsResult:
    """Find available tools by keyword or toolset (returns names/titles/safety hints)."""
    return _search_tools(query, toolset, limit)


@runtime.tool(annotations=runtime.READ_ONLY, untrusted=False)
def get_tool_details(name: ToolName) -> ToolDetailsResult:
    """Get one available tool's full description, annotations, input schema and output schema."""
    return _get_tool_details(name)


def register_writes() -> None:
    """Discovery tools are read-only; no writes to register."""


__all__ = [
    "SearchLimit",
    "SearchQuery",
    "ToolName",
    "get_tool_details",
    "register_writes",
    "search_tools",
]
