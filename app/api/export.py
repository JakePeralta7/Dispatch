"""Project export: full JSON snapshot or flat CSV task rows (Task 12).

Member+ only, after the usual visibility resolution (invisible projects
are 404). The export workflow -- queries, authorization, assembly and CSV
rendering -- lives in ``app.services.export``; this router only validates
the requested format and serializes the result as a JSON or CSV response.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.api.errors import validation_error
from app.services.export import assignee_names, project_export, render_csv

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
        names = await assignee_names(db, export.tasks)
        body = render_csv(export.tasks, names)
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
