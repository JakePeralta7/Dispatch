"""Dashboards resource."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult
from ..models import (
    DashboardCreate,
    DashboardPatch,
    DashboardWidgetCreate,
    DashboardWidgetPatch,
)

__all__ = ["DashboardsResource"]


class DashboardsResource:
    """Typed wrappers for the dashboards.* operations."""

    operation_ids: tuple[str, ...] = (
        "dashboards.list",
        "dashboards.create",
        "dashboards.get",
        "dashboards.update",
        "dashboards.delete",
        "dashboards.set_default",
        "dashboards.clear_default",
        "dashboards.data",
        "dashboards.project",
        "dashboards.widgets.create",
        "dashboards.widgets.update",
        "dashboards.widgets.delete",
        "dashboards.widgets.data",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list(self, workspace_id: int) -> OperationResult:
        """List readable dashboards of a workspace."""
        return self._execute("dashboards.list", path_params={"workspace_id": workspace_id})

    def create(self, workspace_id: int, body: DashboardCreate) -> OperationResult:
        """Create a dashboard (optionally with widgets)."""
        return self._execute(
            "dashboards.create", path_params={"workspace_id": workspace_id}, body=body
        )

    def get(self, dashboard_id: int) -> OperationResult:
        """Get one dashboard with its widgets."""
        return self._execute("dashboards.get", path_params={"dashboard_id": dashboard_id})

    def update(self, dashboard_id: int, body: DashboardPatch) -> OperationResult:
        """Update a dashboard; a stale version is a 409."""
        return self._execute(
            "dashboards.update", path_params={"dashboard_id": dashboard_id}, body=body
        )

    def delete(self, dashboard_id: int) -> OperationResult:
        """Delete a dashboard (204)."""
        return self._execute("dashboards.delete", path_params={"dashboard_id": dashboard_id})

    def set_default(self, dashboard_id: int) -> OperationResult:
        """Make a dashboard the caller's default for its workspace."""
        return self._execute("dashboards.set_default", path_params={"dashboard_id": dashboard_id})

    def clear_default(self, dashboard_id: int) -> OperationResult:
        """Clear the caller's default when it points at this dashboard (204)."""
        return self._execute("dashboards.clear_default", path_params={"dashboard_id": dashboard_id})

    def data(self, dashboard_id: int) -> OperationResult:
        """Evaluate every widget of a dashboard."""
        return self._execute("dashboards.data", path_params={"dashboard_id": dashboard_id})

    def project(self, project_id: int) -> OperationResult:
        """The built-in project dashboard report."""
        return self._execute("dashboards.project", path_params={"project_id": project_id})

    def create_widget(self, dashboard_id: int, body: DashboardWidgetCreate) -> OperationResult:
        """Add a widget to a dashboard."""
        return self._execute(
            "dashboards.widgets.create",
            path_params={"dashboard_id": dashboard_id},
            body=body,
        )

    def update_widget(
        self, dashboard_id: int, widget_id: int, body: DashboardWidgetPatch
    ) -> OperationResult:
        """Update a widget; a stale version is a 409."""
        return self._execute(
            "dashboards.widgets.update",
            path_params={"dashboard_id": dashboard_id, "widget_id": widget_id},
            body=body,
        )

    def delete_widget(self, dashboard_id: int, widget_id: int) -> OperationResult:
        """Delete a widget (204)."""
        return self._execute(
            "dashboards.widgets.delete",
            path_params={"dashboard_id": dashboard_id, "widget_id": widget_id},
        )

    def widget_data(self, dashboard_id: int, widget_id: int) -> OperationResult:
        """Evaluate one dashboard widget."""
        return self._execute(
            "dashboards.widgets.data",
            path_params={"dashboard_id": dashboard_id, "widget_id": widget_id},
        )
