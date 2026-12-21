"""Saved-filter read tools."""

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
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
)

SavedFilterId = Annotated[
    int,
    Field(description="Saved filter id.", ge=1),
]
ViewLayout = Literal["list", "board", "calendar", "timeline"]
ViewSharing = Literal["private", "project"]
ViewSort = Annotated[
    str,
    Field(
        description='Sort: "<field>:<asc|desc>" or a custom field "field:<id>:<asc|desc>".',
        max_length=120,
    ),
]
ViewGroupBy = Annotated[
    str,
    Field(
        description='Grouping: "status", "assignee", "priority", "due_date" or "field:<id>".',
        max_length=120,
    ),
]
ViewColumns = Annotated[
    list[str],
    Field(
        description=(
            "List columns to show (key, title, status, flags, priority, assignee, "
            "due_date, start_date, created_at, updated_at, estimate or field:<id>); "
            "empty means the default set."
        ),
        max_length=50,
    ),
]
ViewVersion = Annotated[
    int,
    Field(description="Expected view version; a stale value fails with CONFLICT.", ge=1),
]


@runtime.dispatch_errors
def do_list_saved_filters(
    client: DispatchClient, project_id: int | None = None, page: int = 1, limit: int = 20
) -> ListResult:
    # GET /saved-filters is unpaginated server-side (optional project filter).
    params = {"project_id": project_id} if project_id is not None else None
    return paged_all(client, "GET", "/saved-filters", params=params, page=page, limit=limit)


@runtime.dispatch_errors
def do_get_saved_filter(client: DispatchClient, filter_id: int) -> dict[str, object]:
    return one(client, "GET", f"/saved-filters/{filter_id}")


@runtime.tool(annotations=runtime.READ_ONLY)
def list_saved_filters(
    project_id: ProjectId | None = None,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List your saved views/filters. Not tasks; use list_tasks or get_saved_filter."""
    return do_list_saved_filters(runtime.get_client(), project_id, page, limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_saved_filter(
    filter_id: SavedFilterId,
    *,
    detail: Detail = "detailed",
) -> dict[str, object]:
    """Get one saved view/filter with criteria/layout. Not list; use list_saved_filters."""
    return do_get_saved_filter(runtime.get_client(), filter_id)


@runtime.dispatch_errors
def do_create_saved_filter(
    client: DispatchClient,
    name: str,
    criteria: dict[str, Any],
    project_id: int | None = None,
    layout: ViewLayout = "list",
    sort: str | None = None,
    group_by: str | None = None,
    visible_columns: list[str] | None = None,
    sharing: ViewSharing = "private",
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {
            "name": name,
            "criteria": criteria,
            "layout": layout,
            "sharing": sharing,
        }
        if project_id is not None:
            body["project_id"] = project_id
        if sort is not None:
            body["sort"] = sort
        if group_by is not None:
            body["group_by"] = group_by
        if visible_columns is not None:
            body["visible_columns"] = visible_columns
        return write(client, "POST", "/saved-filters", json=body)

    return idempotency.run(
        "create_saved_filter",
        idempotency_key,
        {
            "name": name,
            "criteria": criteria,
            "project_id": project_id,
            "layout": layout,
            "sort": sort,
            "group_by": group_by,
            "visible_columns": visible_columns,
            "sharing": sharing,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_saved_filter(
    client: DispatchClient,
    filter_id: int,
    name: str | None = None,
    project_id: int | None = None,
    criteria: dict[str, Any] | None = None,
    layout: ViewLayout | None = None,
    sort: str | None = None,
    group_by: str | None = None,
    visible_columns: list[str] | None = None,
    sharing: ViewSharing | None = None,
    version: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_saved_filter",
        name=name,
        project_id=project_id,
        criteria=criteria,
        layout=layout,
        sort=sort,
        group_by=group_by,
        visible_columns=visible_columns,
        sharing=sharing,
    )
    if expected_updated_at is not None:
        check_updated_at(
            one(client, "GET", f"/saved-filters/{filter_id}"),
            expected_updated_at,
            "saved filter",
        )
    # None means omit, so an explicit-null rescope cannot be expressed here.
    body: dict[str, Any] = {}
    for key, value in (
        ("name", name),
        ("project_id", project_id),
        ("criteria", criteria),
        ("layout", layout),
        ("sort", sort),
        ("group_by", group_by),
        ("visible_columns", visible_columns),
        ("sharing", sharing),
        ("version", version),
    ):
        if value is not None:
            body[key] = value
    return write(client, "PATCH", f"/saved-filters/{filter_id}", json=body)


def _delete_saved_filter_plan(client: DispatchClient, filter_id: int) -> safety.Plan:
    saved = one(client, "GET", f"/saved-filters/{filter_id}")
    target = {
        key: saved[key]
        for key in ("id", "name", "project_id", "updated_at")
        if saved.get(key) is not None
    }
    return safety.Plan(
        tool="delete_saved_filter",
        action="delete saved filter",
        arguments={"filter_id": filter_id},
        target=target,
    )


@runtime.dispatch_errors
def do_delete_saved_filter(
    client: DispatchClient,
    filter_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_saved_filter",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_saved_filter_plan(client, filter_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/saved-filters/{filter_id}")


@runtime.dispatch_errors
def do_set_default_saved_filter(client: DispatchClient, filter_id: int) -> dict[str, Any]:
    return write(client, "PUT", f"/saved-filters/{filter_id}/default")


@runtime.dispatch_errors
def do_clear_default_saved_filter(client: DispatchClient, filter_id: int) -> SuccessResult:
    return success(client, "DELETE", f"/saved-filters/{filter_id}/default")


def _register_set_default_saved_filter() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def set_default_saved_filter(filter_id: SavedFilterId) -> dict[str, Any]:
        """Make a project-scoped view the caller's default for that project."""
        return do_set_default_saved_filter(runtime.get_client(), filter_id)


def _register_clear_default_saved_filter() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def clear_default_saved_filter(filter_id: SavedFilterId) -> SuccessResult:
        """Clear the caller's default when it points at this view."""
        return do_clear_default_saved_filter(runtime.get_client(), filter_id)


def _register_create_saved_filter() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_saved_filter(
        name: str,
        criteria: dict[str, Any],
        project_id: ProjectId | None = None,
        layout: ViewLayout = "list",
        sort: ViewSort | None = None,
        group_by: ViewGroupBy | None = None,
        visible_columns: ViewColumns | None = None,
        sharing: ViewSharing = "private",
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Save a view (filters + layout/sort/grouping/columns/sharing) for the caller."""
        return do_create_saved_filter(
            runtime.get_client(),
            name,
            criteria,
            project_id,
            layout=layout,
            sort=sort,
            group_by=group_by,
            visible_columns=visible_columns,
            sharing=sharing,
            idempotency_key=idempotency_key,
        )


def _register_update_saved_filter() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_saved_filter(
        filter_id: SavedFilterId,
        name: str | None = None,
        project_id: ProjectId | None = None,
        criteria: dict[str, Any] | None = None,
        layout: ViewLayout | None = None,
        sort: ViewSort | None = None,
        group_by: ViewGroupBy | None = None,
        visible_columns: ViewColumns | None = None,
        sharing: ViewSharing | None = None,
        version: ViewVersion | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a view (>=1 field); omitted (None) fields unchanged."""
        return do_update_saved_filter(
            runtime.get_client(),
            filter_id,
            name=name,
            project_id=project_id,
            criteria=criteria,
            layout=layout,
            sort=sort,
            group_by=group_by,
            visible_columns=visible_columns,
            sharing=sharing,
            version=version,
            expected_updated_at=expected_updated_at,
        )


def _register_delete_saved_filter() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_saved_filter(
        filter_id: SavedFilterId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a saved filter; dry_run previews, confirm=true applies."""
        return do_delete_saved_filter(runtime.get_client(), filter_id, confirm, dry_run, plan_token)


_WRITE_REGISTRARS = (
    _register_create_saved_filter,
    _register_update_saved_filter,
    _register_delete_saved_filter,
    _register_set_default_saved_filter,
    _register_clear_default_saved_filter,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "SavedFilterId",
    "do_create_saved_filter",
    "do_delete_saved_filter",
    "do_get_saved_filter",
    "do_clear_default_saved_filter",
    "do_list_saved_filters",
    "do_set_default_saved_filter",
    "do_update_saved_filter",
    "get_saved_filter",
    "list_saved_filters",
    "register_writes",
]
