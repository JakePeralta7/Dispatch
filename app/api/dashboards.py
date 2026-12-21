"""Dashboard HTTP routes: project reports and workspace saved dashboards.

All validation, authorization and aggregation live in
app.services.dashboards; these handlers only adapt FastAPI parameters to
service calls and shape JSON/CSV responses.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.dashboards import (
    DashboardCreate,
    DashboardDataRead,
    DashboardDetailRead,
    DashboardPatch,
    DashboardRead,
    DashboardWidgetCreate,
    DashboardWidgetPatch,
    DashboardWidgetRead,
    WidgetDataRead,
)
from app.services import dashboards as dashboard_service

router = APIRouter(tags=["dashboards"])


def _csv_response(body: str, filename: str) -> Response:
    return Response(
        content="\ufeff" + body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _require_csv(format: str) -> None:
    if format != "csv":
        from app.errors import validation_error

        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "format",
            "Use format=csv.",
        )


# --- project dashboard ---------------------------------------------------------


@router.get("/projects/{project_id}/dashboard", response_model=DashboardDataRead)
async def project_dashboard(project_id: int, db: DbSession, current: Caller) -> DashboardDataRead:
    """The project's default report (seven widgets over that project)."""
    return await dashboard_service.project_dashboard(db, current.user, project_id)


@router.get("/projects/{project_id}/dashboard/export")
async def export_project_dashboard(
    project_id: int,
    db: DbSession,
    current: Caller,
    format: str = Query(default="csv"),
) -> Response:
    """Export the project's built-in report as sectioned CSV."""
    _require_csv(format)
    filename, body = await dashboard_service.project_dashboard_csv(db, current.user, project_id)
    return _csv_response(body, filename)


# --- saved dashboards ----------------------------------------------------------


@router.get("/workspaces/{workspace_id}/dashboards", response_model=Items[DashboardRead])
async def list_dashboards(
    workspace_id: int, db: DbSession, current: Caller
) -> Items[DashboardRead]:
    """Dashboards of one workspace the caller can read."""
    return await dashboard_service.list_dashboards(db, current.user, workspace_id)


@router.post(
    "/workspaces/{workspace_id}/dashboards", response_model=DashboardDetailRead, status_code=201
)
async def create_dashboard(
    workspace_id: int, payload: DashboardCreate, db: DbSession, current: Caller
) -> DashboardDetailRead:
    """Save a dashboard (optionally with its first widgets)."""
    return await dashboard_service.create_dashboard(db, current.user, workspace_id, payload)


@router.get("/dashboards/{dashboard_id}", response_model=DashboardDetailRead)
async def get_dashboard(dashboard_id: int, db: DbSession, current: Caller) -> DashboardDetailRead:
    """One dashboard (private ones of other users are 404)."""
    return await dashboard_service.get_dashboard(db, current.user, dashboard_id)


@router.patch("/dashboards/{dashboard_id}", response_model=DashboardDetailRead)
async def update_dashboard(
    dashboard_id: int, payload: DashboardPatch, db: DbSession, current: Caller
) -> DashboardDetailRead:
    """Patch a dashboard; a stale version is a 409."""
    return await dashboard_service.update_dashboard(db, current.user, dashboard_id, payload)


@router.delete("/dashboards/{dashboard_id}", status_code=204)
async def delete_dashboard(dashboard_id: int, db: DbSession, current: Caller) -> Response:
    """Delete a dashboard (owner or admin+ of its sharing scope)."""
    await dashboard_service.delete_dashboard(db, current.user, dashboard_id)
    return Response(status_code=204)


@router.put("/dashboards/{dashboard_id}/default", response_model=DashboardRead)
async def set_default_dashboard(dashboard_id: int, db: DbSession, current: Caller) -> DashboardRead:
    """Make a readable dashboard the caller's default for its workspace."""
    return await dashboard_service.set_default_dashboard(db, current.user, dashboard_id)


@router.delete("/dashboards/{dashboard_id}/default", status_code=204)
async def clear_default_dashboard(dashboard_id: int, db: DbSession, current: Caller) -> Response:
    """Clear the caller's default when it points at this dashboard."""
    await dashboard_service.clear_default_dashboard(db, current.user, dashboard_id)
    return Response(status_code=204)


# --- report data and exports ----------------------------------------------------


@router.get("/dashboards/{dashboard_id}/data", response_model=DashboardDataRead)
async def dashboard_data(dashboard_id: int, db: DbSession, current: Caller) -> DashboardDataRead:
    """Evaluate every widget in the caller-visible project scope."""
    return await dashboard_service.dashboard_data(db, current.user, dashboard_id)


@router.get("/dashboards/{dashboard_id}/export")
async def export_dashboard(
    dashboard_id: int,
    db: DbSession,
    current: Caller,
    format: str = Query(default="csv"),
) -> Response:
    """Export every widget result as one sectioned CSV."""
    _require_csv(format)
    filename, body = await dashboard_service.dashboard_csv(db, current.user, dashboard_id)
    return _csv_response(body, filename)


# --- widgets -------------------------------------------------------------------


@router.post(
    "/dashboards/{dashboard_id}/widgets",
    response_model=DashboardWidgetRead,
    status_code=201,
)
async def create_widget(
    dashboard_id: int,
    payload: DashboardWidgetCreate,
    db: DbSession,
    current: Caller,
) -> DashboardWidgetRead:
    """Add a widget at an optional index."""
    return await dashboard_service.create_widget(db, current.user, dashboard_id, payload)


@router.patch(
    "/dashboards/{dashboard_id}/widgets/{widget_id}",
    response_model=DashboardWidgetRead,
)
async def update_widget(
    dashboard_id: int,
    widget_id: int,
    payload: DashboardWidgetPatch,
    db: DbSession,
    current: Caller,
) -> DashboardWidgetRead:
    """Patch title/config/position; a stale version is a 409."""
    return await dashboard_service.update_widget(db, current.user, dashboard_id, widget_id, payload)


@router.delete("/dashboards/{dashboard_id}/widgets/{widget_id}", status_code=204)
async def delete_widget(
    dashboard_id: int, widget_id: int, db: DbSession, current: Caller
) -> Response:
    """Delete one widget."""
    await dashboard_service.delete_widget(db, current.user, dashboard_id, widget_id)
    return Response(status_code=204)


@router.get(
    "/dashboards/{dashboard_id}/widgets/{widget_id}/data",
    response_model=WidgetDataRead,
)
async def widget_data(
    dashboard_id: int, widget_id: int, db: DbSession, current: Caller
) -> WidgetDataRead:
    """Evaluate one widget."""
    return await dashboard_service.widget_data(db, current.user, dashboard_id, widget_id)


@router.get("/dashboards/{dashboard_id}/widgets/{widget_id}/export")
async def export_widget(
    dashboard_id: int,
    widget_id: int,
    db: DbSession,
    current: Caller,
    format: str = Query(default="csv"),
) -> Response:
    """Export one widget result as CSV."""
    _require_csv(format)
    filename, body = await dashboard_service.widget_csv(db, current.user, dashboard_id, widget_id)
    return _csv_response(body, filename)
