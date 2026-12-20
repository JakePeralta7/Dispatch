"""Project export: full JSON snapshot or flat CSV task rows (Task 12).

Member+ only, after the usual visibility resolution (invisible projects
are 404). The export workflow -- queries, authorization, assembly and CSV
rendering -- lives in ``app.services.export``; this router only validates
the requested format and serializes the result as a JSON or CSV response.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response
from fastapi.responses import StreamingResponse

from app.api.deps import Caller, DbSession, InstanceAdminCaller
from app.api.errors import validation_error
from app.services.authz import require_workspace_role
from app.services.export import (
    assignee_identities,
    iter_instance_export,
    iter_workspace_export,
    project_export,
    render_csv,
)

router = APIRouter(tags=["export"])


@router.get("/projects/{project_id}/export")
async def export_project(
    project_id: int,
    db: DbSession,
    current: Caller,
    format: str = Query(default="json"),
) -> Response:
    """Export one visible project (member+) as JSON or flat CSV."""
    if format not in ("json", "csv"):
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "format",
            "Use format=json or format=csv.",
        )
    project, _role, export = await project_export(db, current.user, project_id)
    if format == "csv":
        identities = await assignee_identities(db, export.tasks)
        body = render_csv(export.tasks, identities)
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="dispatch-{project.slug}-export.csv"'
            },
        )
    return Response(
        content=export.model_dump_json(),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="dispatch-{project.slug}-export.json"'
        },
    )


@router.get(
    "/workspaces/{workspace_id}/export",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/x-ndjson": {}}}},
)
async def export_workspace(workspace_id: int, db: DbSession, current: Caller) -> StreamingResponse:
    """Stream a whole workspace as NDJSON (workspace admin+).

    One JSON record per line: a header, the workspace metadata with members
    and tags, one project archive per project (the same envelope
    ``POST /projects/import`` accepts), every activity event, then a footer
    with counts. The visibility rule is the usual one: invisible workspaces
    are 404, visible ones with a role below admin are 403.
    """
    workspace, _role = await require_workspace_role(db, current.user, workspace_id, "admin")
    return StreamingResponse(
        iter_workspace_export(db, workspace),
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": (
                f'attachment; filename="dispatch-{workspace.slug}-workspace-export.ndjson"'
            ),
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/export",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/x-ndjson": {}}}},
)
async def export_instance(db: DbSession, current: InstanceAdminCaller) -> StreamingResponse:
    """Stream every workspace on the instance as NDJSON (instance admin only).

    Same record stream as the workspace export, repeated per workspace; see
    ``docs/import-export.md`` for the record schema.
    """
    return StreamingResponse(
        iter_instance_export(db),
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": 'attachment; filename="dispatch-instance-export.ndjson"',
            "Cache-Control": "no-store",
        },
    )
