"""Project export read tool (JSON document; list fields capped)."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import one
from dispatch_mcp.schema import ProjectId


@runtime.dispatch_errors
def do_export_project(client: DispatchClient, project_id: int) -> dict[str, Any]:
    # GET /projects/{id}/export returns one JSON document (ProjectExportRead:
    # project/statuses/boards/tasks/comments), not an Items envelope, so it
    # is returned as-is -- except the potentially large tasks/comments lists,
    # capped at MAX_ROWS with an explicit truncated=true flag when capped.
    payload = dict(one(client, "GET", f"/projects/{project_id}/export", params={"format": "json"}))
    cap = runtime.get_max_rows()
    truncated = False
    for field in ("tasks", "comments"):
        value = payload.get(field)
        if isinstance(value, list) and len(value) > cap:
            payload[field] = value[:cap]
            truncated = True
    if truncated:
        payload["truncated"] = True
    return payload


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def export_project(project_id: ProjectId) -> dict[str, Any]:
    """Export one project as JSON (tasks/comments capped, truncated flag)."""
    return do_export_project(runtime.get_client(), project_id)


def register_writes() -> None:
    """Export is read-only; there are no write tools in this domain."""


__all__ = ["do_export_project", "export_project", "register_writes"]
