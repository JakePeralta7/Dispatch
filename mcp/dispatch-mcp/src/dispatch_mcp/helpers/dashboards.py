"""Dashboard tools: saved reports, widget config, aggregate data and CSV.

Reads are always available; writes register only when not read-only. Every
aggregate is computed by the Dispatch service under project-private
visibility, so a cross-project dashboard can only return projects the token's
user may see. Dashboard names/descriptions are user-authored and fenced by the
tool wrapper like every other Dispatch text field; filter and widget config
values are fenced too (trust._CONTAINER_KEYS).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_all,
    require_mutable,
    success,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult, SuccessResult
from dispatch_mcp.schema import (
    Confirm,
    DashboardId,
    DashboardWidgetId,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
    WorkspaceId,
)

DashboardSharing = Literal["private", "project", "workspace"]
WidgetKind = Literal["count", "completion", "overdue", "workload", "time"]

FiltersArg = Annotated[
    dict[str, Any] | None,
    Field(
        description=(
            "Dashboard filters: project_ids[], status_ids[], assignee_ids[], "
            "priority[], date_from/date_to (YYYY-MM-DD), include_subtasks, "
            "timezone (IANA name). Omitted keys keep their defaults; explicit "
            "null clears via update."
        )
    ),
]

WidgetConfigArg = Annotated[
    dict[str, Any] | None,
    Field(
        description=(
            "Widget config per kind. count: group_by (status|assignee|priority|"
            "custom_field), field_id. completion: interval (day|week|month), "
            "window_days. overdue: mode (overdue|upcoming), horizon_days, limit. "
            "workload: include_estimate. time: group_by (user|project)."
        )
    ),
]

WidgetPosition = Annotated[
    int | None,
    Field(description="Zero-based widget index; omitted appends.", ge=0),
]

DashboardVersion = Annotated[
    int | None,
    Field(description="Expected version; a stale value fails with CONFLICT.", ge=1),
]


# --- read helpers ---------------------------------------------------------------


@runtime.dispatch_errors
def do_list_dashboards(
    client: DispatchClient, workspace_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    # GET /workspaces/{id}/dashboards is unpaginated server-side.
    return paged_all(
        client,
        "GET",
        f"/workspaces/{workspace_id}/dashboards",
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_dashboard(client: DispatchClient, dashboard_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/dashboards/{dashboard_id}")


@runtime.dispatch_errors
def do_get_dashboard_data(client: DispatchClient, dashboard_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/dashboards/{dashboard_id}/data")


@runtime.dispatch_errors
def do_get_project_dashboard(client: DispatchClient, project_id: int) -> dict[str, Any]:
    return one(client, "GET", f"/projects/{project_id}/dashboard")


@runtime.dispatch_errors
def do_export_dashboard_csv(client: DispatchClient, dashboard_id: int) -> dict[str, Any]:
    # CSV is not a JSON body, so it bypasses operation response validation.
    response = client.request_response(
        "GET", f"/dashboards/{dashboard_id}/export", params={"format": "csv"}
    )
    return {
        "dashboard_id": dashboard_id,
        "format": "csv",
        "csv": response.text,
    }


@runtime.tool(annotations=runtime.READ_ONLY)
def list_dashboards(
    workspace_id: WorkspaceId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace dashboards (paginated). Not evaluated data; use get_dashboard_data."""
    return do_list_dashboards(runtime.get_client(), workspace_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_dashboard(
    dashboard_id: DashboardId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one dashboard with widget config. Not results; use get_dashboard_data."""
    return do_get_dashboard(runtime.get_client(), dashboard_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_dashboard_data(
    dashboard_id: DashboardId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Evaluate dashboard widgets. Not config (get_dashboard) or project report."""
    return do_get_dashboard_data(runtime.get_client(), dashboard_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_project_dashboard(
    project_id: ProjectId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Built-in project report (seven widgets). Not saved dashboards; use list_dashboards."""
    return do_get_project_dashboard(runtime.get_client(), project_id)


# untrusted=False: a verbatim data export (like export_project) must
# round-trip; the CSV is still untrusted user-authored content.
@runtime.tool(annotations=runtime.READ_ONLY, untrusted=False)
def export_dashboard_csv(dashboard_id: DashboardId) -> dict[str, Any]:
    """Export dashboard widget results as raw CSV. Not JSON data; use get_dashboard_data."""
    return do_export_dashboard_csv(runtime.get_client(), dashboard_id)


# --- dashboard writes -----------------------------------------------------------


@runtime.dispatch_errors
def do_create_dashboard(
    client: DispatchClient,
    workspace_id: int,
    name: str,
    sharing: str = "private",
    project_id: int | None = None,
    description: str | None = None,
    filters: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"name": name, "sharing": sharing}
        if project_id is not None:
            body["project_id"] = project_id
        if description is not None:
            body["description"] = description
        if filters is not None:
            body["filters"] = filters
        return write(client, "POST", f"/workspaces/{workspace_id}/dashboards", json=body)

    return idempotency.run(
        "create_dashboard",
        idempotency_key,
        {
            "workspace_id": workspace_id,
            "name": name,
            "sharing": sharing,
            "project_id": project_id,
            "description": description,
            "filters": filters,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_dashboard(
    client: DispatchClient,
    dashboard_id: int,
    name: str | None = None,
    description: str | None = None,
    sharing: str | None = None,
    project_id: int | None = None,
    filters: dict[str, Any] | None = None,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_dashboard",
        name=name,
        description=description,
        sharing=sharing,
        project_id=project_id,
        filters=filters,
    )
    if expected_updated_at is not None:
        check_updated_at(
            one(client, "GET", f"/dashboards/{dashboard_id}"),
            expected_updated_at,
            "dashboard",
        )
    # None means omit: an explicit-null clear is not expressible here.
    body = {
        key: value
        for key, value in (
            ("name", name),
            ("description", description),
            ("sharing", sharing),
            ("project_id", project_id),
            ("filters", filters),
            ("version", version),
        )
        if value is not None
    }
    return write(client, "PATCH", f"/dashboards/{dashboard_id}", json=body)


def _delete_dashboard_plan(client: DispatchClient, dashboard_id: int) -> safety.Plan:
    saved = one(client, "GET", f"/dashboards/{dashboard_id}")
    target = {
        key: saved[key]
        for key in ("id", "name", "sharing", "project_id", "version", "updated_at")
        if saved.get(key) is not None
    }
    return safety.Plan(
        tool="delete_dashboard",
        action="delete dashboard and its widgets",
        arguments={"dashboard_id": dashboard_id},
        target=target,
    )


@runtime.dispatch_errors
def do_delete_dashboard(
    client: DispatchClient,
    dashboard_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_dashboard",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_dashboard_plan(client, dashboard_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/dashboards/{dashboard_id}")


@runtime.dispatch_errors
def do_set_default_dashboard(client: DispatchClient, dashboard_id: int) -> dict[str, Any]:
    return write(client, "PUT", f"/dashboards/{dashboard_id}/default")


@runtime.dispatch_errors
def do_clear_default_dashboard(client: DispatchClient, dashboard_id: int) -> SuccessResult:
    return success(client, "DELETE", f"/dashboards/{dashboard_id}/default")


# --- widget writes --------------------------------------------------------------


@runtime.dispatch_errors
def do_create_dashboard_widget(
    client: DispatchClient,
    dashboard_id: int,
    kind: str,
    title: str | None = None,
    config: dict[str, Any] | None = None,
    position: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"kind": kind}
        if title is not None:
            body["title"] = title
        if config is not None:
            body["config"] = config
        if position is not None:
            body["position"] = position
        return write(client, "POST", f"/dashboards/{dashboard_id}/widgets", json=body)

    return idempotency.run(
        "create_dashboard_widget",
        idempotency_key,
        {
            "dashboard_id": dashboard_id,
            "kind": kind,
            "title": title,
            "config": config,
            "position": position,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_dashboard_widget(
    client: DispatchClient,
    dashboard_id: int,
    widget_id: int,
    title: str | None = None,
    config: dict[str, Any] | None = None,
    position: int | None = None,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_dashboard_widget",
        title=title,
        config=config,
        position=position,
    )
    if expected_updated_at is not None:
        detail = one(client, "GET", f"/dashboards/{dashboard_id}")
        widgets = detail.get("widgets")
        current = next(
            (
                widget
                for widget in (widgets if isinstance(widgets, list) else [])
                if isinstance(widget, dict) and widget.get("id") == widget_id
            ),
            None,
        )
        if current is None:
            raise runtime.DispatchMcpError(
                "NOT_FOUND", f"dashboard widget {widget_id} is not on dashboard {dashboard_id}"
            )
        check_updated_at(current, expected_updated_at, "dashboard widget")
    body = {
        key: value
        for key, value in (
            ("title", title),
            ("config", config),
            ("position", position),
            ("version", version),
        )
        if value is not None
    }
    return write(client, "PATCH", f"/dashboards/{dashboard_id}/widgets/{widget_id}", json=body)


def _delete_widget_plan(client: DispatchClient, dashboard_id: int, widget_id: int) -> safety.Plan:
    widget = one(client, "GET", f"/dashboards/{dashboard_id}/widgets/{widget_id}/data")
    target = {
        "dashboard_id": dashboard_id,
        "widget_id": widget_id,
        "kind": widget.get("kind"),
        "title": widget.get("title"),
    }
    return safety.Plan(
        tool="delete_dashboard_widget",
        action="delete dashboard widget",
        arguments={"dashboard_id": dashboard_id, "widget_id": widget_id},
        target=target,
    )


@runtime.dispatch_errors
def do_delete_dashboard_widget(
    client: DispatchClient,
    dashboard_id: int,
    widget_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_dashboard_widget",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_widget_plan(client, dashboard_id, widget_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/dashboards/{dashboard_id}/widgets/{widget_id}")


# --- write registration ---------------------------------------------------------


def _register_create_dashboard() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_dashboard(
        workspace_id: WorkspaceId,
        name: str,
        sharing: DashboardSharing = "private",
        project_id: ProjectId | None = None,
        description: str | None = None,
        filters: FiltersArg = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Save a dashboard (private, project-shared or workspace-shared)."""
        return do_create_dashboard(
            runtime.get_client(),
            workspace_id,
            name,
            sharing,
            project_id,
            description,
            filters,
            idempotency_key,
        )


def _register_update_dashboard() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_dashboard(
        dashboard_id: DashboardId,
        name: str | None = None,
        description: str | None = None,
        sharing: DashboardSharing | None = None,
        project_id: ProjectId | None = None,
        filters: FiltersArg = None,
        version: DashboardVersion = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a dashboard (>=1 field); omitted (None) fields are unchanged."""
        return do_update_dashboard(
            runtime.get_client(),
            dashboard_id,
            name,
            description,
            sharing,
            project_id,
            filters,
            version,
            expected_updated_at,
        )


def _register_delete_dashboard() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_dashboard(
        dashboard_id: DashboardId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a dashboard; dry_run previews, confirm=true applies."""
        return do_delete_dashboard(runtime.get_client(), dashboard_id, confirm, dry_run, plan_token)


def _register_create_dashboard_widget() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_dashboard_widget(
        dashboard_id: DashboardId,
        kind: WidgetKind,
        title: str | None = None,
        config: WidgetConfigArg = None,
        position: WidgetPosition = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Add a widget (count, completion, overdue, workload or time) to a dashboard."""
        return do_create_dashboard_widget(
            runtime.get_client(),
            dashboard_id,
            kind,
            title,
            config,
            position,
            idempotency_key,
        )


def _register_update_dashboard_widget() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_dashboard_widget(
        dashboard_id: DashboardId,
        widget_id: DashboardWidgetId,
        title: str | None = None,
        config: WidgetConfigArg = None,
        position: WidgetPosition = None,
        version: DashboardVersion = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a widget (>=1 field); a stale version fails with CONFLICT."""
        return do_update_dashboard_widget(
            runtime.get_client(),
            dashboard_id,
            widget_id,
            title,
            config,
            position,
            version,
            expected_updated_at,
        )


def _register_delete_dashboard_widget() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_dashboard_widget(
        dashboard_id: DashboardId,
        widget_id: DashboardWidgetId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a widget; dry_run previews, confirm=true applies."""
        return do_delete_dashboard_widget(
            runtime.get_client(), dashboard_id, widget_id, confirm, dry_run, plan_token
        )


def _register_set_default_dashboard() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def set_default_dashboard(dashboard_id: DashboardId) -> dict[str, Any]:
        """Make a dashboard the caller's default for its workspace."""
        return do_set_default_dashboard(runtime.get_client(), dashboard_id)


def _register_clear_default_dashboard() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def clear_default_dashboard(dashboard_id: DashboardId) -> SuccessResult:
        """Clear the caller's default when it points at this dashboard."""
        return do_clear_default_dashboard(runtime.get_client(), dashboard_id)


_WRITE_REGISTRARS = (
    _register_create_dashboard,
    _register_update_dashboard,
    _register_delete_dashboard,
    _register_create_dashboard_widget,
    _register_update_dashboard_widget,
    _register_delete_dashboard_widget,
    _register_set_default_dashboard,
    _register_clear_default_dashboard,
)


def register_writes() -> None:
    """Register this domain's write tools."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_clear_default_dashboard",
    "do_create_dashboard",
    "do_create_dashboard_widget",
    "do_delete_dashboard",
    "do_delete_dashboard_widget",
    "do_export_dashboard_csv",
    "do_get_dashboard",
    "do_get_dashboard_data",
    "do_get_project_dashboard",
    "do_list_dashboards",
    "do_set_default_dashboard",
    "do_update_dashboard",
    "do_update_dashboard_widget",
    "export_dashboard_csv",
    "get_dashboard",
    "get_dashboard_data",
    "get_project_dashboard",
    "list_dashboards",
    "register_writes",
]
