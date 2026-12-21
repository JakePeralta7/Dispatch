"""Custom-field tools: the workspace library and project enablement.

Definitions live in a workspace-scoped library; each project enables them
with its own required flag, default value and display order. Task values are
written through create_task/update_task (custom_field_values).

Every tool follows the Dispatch MCP surface conventions: honest annotations,
strict schemas and fenced output from runtime.tool, process-local idempotency
keys on creates, expected_updated_at on updates, and dry-run/plan-token gates
on destructive deletes.
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    all_rows,
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_all,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    CustomFieldId,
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

CustomFieldType = Literal["text", "number", "date", "single_select", "multi_select", "checkbox"]


class CustomFieldOption(TypedDict):
    """One selectable option of a single- or multi-select field."""

    id: str
    label: str
    color: NotRequired[str | None]


def _find_workspace_field(
    client: DispatchClient, workspace_id: int, field_id: int
) -> dict[str, Any]:
    fields = all_rows(
        client,
        "GET",
        f"/workspaces/{workspace_id}/custom-fields",
        params={"include_archived": True},
    )
    field = next((row for row in fields if row.get("id") == field_id), None)
    if field is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"custom field {field_id} not found in workspace {workspace_id}"
        )
    return field


def _find_project_field(client: DispatchClient, project_id: int, field_id: int) -> dict[str, Any]:
    rows = all_rows(client, "GET", f"/projects/{project_id}/custom-fields")
    entry = next(
        (
            row
            for row in rows
            if isinstance(row.get("field"), dict) and row["field"].get("id") == field_id
        ),
        None,
    )
    if entry is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"custom field {field_id} is not enabled in project {project_id}"
        )
    return entry


# --- reads ---------------------------------------------------------------


@runtime.dispatch_errors
def do_list_workspace_custom_fields(
    client: DispatchClient,
    workspace_id: int,
    include_archived: bool = False,
    page: int = 1,
    limit: int = 20,
) -> ListResult:
    # GET /workspaces/{id}/custom-fields is unpaginated server-side.
    params = {"include_archived": True} if include_archived else None
    return paged_all(
        client,
        "GET",
        f"/workspaces/{workspace_id}/custom-fields",
        params=params,
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_workspace_custom_field(
    client: DispatchClient, workspace_id: int, field_id: int
) -> dict[str, Any]:
    return one(client, "GET", f"/workspaces/{workspace_id}/custom-fields/{field_id}")


@runtime.dispatch_errors
def do_list_project_custom_fields(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    # GET /projects/{id}/custom-fields returns the enabled fields in display order.
    return paged_all(client, "GET", f"/projects/{project_id}/custom-fields", page=page, limit=limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_workspace_custom_fields(
    workspace_id: WorkspaceId,
    include_archived: bool = False,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List workspace custom field definitions. Not project fields; list_project_custom_fields."""
    return do_list_workspace_custom_fields(
        runtime.get_client(), workspace_id, include_archived, page, limit
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def get_workspace_custom_field(
    workspace_id: WorkspaceId,
    field_id: CustomFieldId,
    *,
    detail: Detail = "detailed",
) -> dict[str, Any]:
    """Get one workspace custom-field definition by id (definition object)."""
    return do_get_workspace_custom_field(runtime.get_client(), workspace_id, field_id)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_project_custom_fields(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List project-enabled custom fields. Not workspace library; list_workspace_custom_fields."""
    return do_list_project_custom_fields(runtime.get_client(), project_id, page, limit)


# --- writes --------------------------------------------------------------


@runtime.dispatch_errors
def do_create_workspace_custom_field(
    client: DispatchClient,
    workspace_id: int,
    name: str,
    field_type: CustomFieldType,
    description: str | None = None,
    options: list[CustomFieldOption] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"name": name, "field_type": field_type}
        if description is not None:
            body["description"] = description
        if options is not None:
            body["options"] = options
        return write(client, "POST", f"/workspaces/{workspace_id}/custom-fields", json=body)

    return idempotency.run(
        "create_workspace_custom_field",
        idempotency_key,
        {
            "workspace_id": workspace_id,
            "name": name,
            "field_type": field_type,
            "description": description,
            "options": options,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_workspace_custom_field(
    client: DispatchClient,
    workspace_id: int,
    field_id: int,
    name: str | None = None,
    description: str | None = None,
    clear_description: bool = False,
    options: list[CustomFieldOption] | None = None,
    is_archived: bool | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    if clear_description and description is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "Pass description or clear_description, not both."
        )
    require_mutable(
        "update_workspace_custom_field",
        name=name,
        description=description,
        clear_description=True if clear_description else None,
        options=options,
        is_archived=is_archived,
    )
    if expected_updated_at is not None:
        check_updated_at(
            _find_workspace_field(client, workspace_id, field_id),
            expected_updated_at,
            "custom field",
        )
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if clear_description:
        body["description"] = None
    elif description is not None:
        body["description"] = description
    if options is not None:
        body["options"] = options
    if is_archived is not None:
        body["is_archived"] = is_archived
    return write(client, "PATCH", f"/workspaces/{workspace_id}/custom-fields/{field_id}", json=body)


def _delete_workspace_field_plan(
    client: DispatchClient, workspace_id: int, field_id: int
) -> safety.Plan:
    field = _find_workspace_field(client, workspace_id, field_id)
    return safety.Plan(
        tool="delete_workspace_custom_field",
        action="delete workspace custom field",
        arguments={"workspace_id": workspace_id, "field_id": field_id},
        target={
            "workspace_id": workspace_id,
            **{
                key: field[key]
                for key in ("id", "name", "field_type", "is_archived", "updated_at")
                if field.get(key) is not None
            },
            "option_count": len(field.get("options") or []),
        },
        note=(
            "The API refuses while the field is still enabled in a project; disable it there first."
        ),
    )


@runtime.dispatch_errors
def do_delete_workspace_custom_field(
    client: DispatchClient,
    workspace_id: int,
    field_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_workspace_custom_field",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_workspace_field_plan(client, workspace_id, field_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}/custom-fields/{field_id}")


@runtime.dispatch_errors
def do_enable_project_custom_field(
    client: DispatchClient,
    project_id: int,
    field_id: int,
    is_required: bool = False,
    default_value: Any = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"field_id": field_id, "is_required": is_required}
        if default_value is not None:
            body["default_value"] = default_value
        return write(client, "POST", f"/projects/{project_id}/custom-fields", json=body)

    return idempotency.run(
        "enable_project_custom_field",
        idempotency_key,
        {
            "project_id": project_id,
            "field_id": field_id,
            "is_required": is_required,
            "default_value": default_value,
        },
        call,
    )


@runtime.dispatch_errors
def do_update_project_custom_field(
    client: DispatchClient,
    project_id: int,
    field_id: int,
    is_required: bool | None = None,
    default_value: Any = None,
    clear_default: bool = False,
    after_field_id: int | None = None,
    before_field_id: int | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    if clear_default and default_value is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "Pass default_value or clear_default, not both."
        )
    require_mutable(
        "update_project_custom_field",
        is_required=is_required,
        default_value=default_value,
        clear_default=True if clear_default else None,
        after_field_id=after_field_id,
        before_field_id=before_field_id,
    )
    if expected_updated_at is not None:
        check_updated_at(
            _find_project_field(client, project_id, field_id),
            expected_updated_at,
            "project custom field",
        )
    body: dict[str, Any] = {}
    if is_required is not None:
        body["is_required"] = is_required
    if clear_default:
        body["default_value"] = None
    elif default_value is not None:
        body["default_value"] = default_value
    if after_field_id is not None:
        body["after_field_id"] = after_field_id
    if before_field_id is not None:
        body["before_field_id"] = before_field_id
    return write(client, "PATCH", f"/projects/{project_id}/custom-fields/{field_id}", json=body)


def _disable_project_field_plan(
    client: DispatchClient, project_id: int, field_id: int
) -> safety.Plan:
    entry = _find_project_field(client, project_id, field_id)
    raw_field = entry.get("field")
    field: dict[str, Any] = raw_field if isinstance(raw_field, dict) else {}
    return safety.Plan(
        tool="disable_project_custom_field",
        action="disable project custom field",
        arguments={"project_id": project_id, "field_id": field_id},
        target={
            "project_id": project_id,
            "field_id": field_id,
            "name": field.get("name"),
            "field_type": field.get("field_type"),
            "is_required": entry.get("is_required"),
            "updated_at": entry.get("updated_at"),
        },
        note=(
            "The API refuses while live tasks in this project still carry values; clear them first."
        ),
    )


@runtime.dispatch_errors
def do_disable_project_custom_field(
    client: DispatchClient,
    project_id: int,
    field_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "disable_project_custom_field",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _disable_project_field_plan(client, project_id, field_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/custom-fields/{field_id}")


def _register_create_workspace_custom_field() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_workspace_custom_field(
        workspace_id: WorkspaceId,
        name: str,
        field_type: CustomFieldType,
        description: str | None = None,
        options: list[CustomFieldOption] | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a workspace custom-field definition (returns definition)."""
        return do_create_workspace_custom_field(
            runtime.get_client(),
            workspace_id,
            name,
            field_type,
            description,
            options,
            idempotency_key,
        )


def _register_update_workspace_custom_field() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_workspace_custom_field(
        workspace_id: WorkspaceId,
        field_id: CustomFieldId,
        name: str | None = None,
        description: str | None = None,
        clear_description: bool = False,
        options: list[CustomFieldOption] | None = None,
        is_archived: bool | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update a definition's name/description/options/archive flag; omitted unchanged."""
        return do_update_workspace_custom_field(
            runtime.get_client(),
            workspace_id,
            field_id,
            name,
            description,
            clear_description,
            options,
            is_archived,
            expected_updated_at,
        )


def _register_delete_workspace_custom_field() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_workspace_custom_field(
        workspace_id: WorkspaceId,
        field_id: CustomFieldId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a workspace custom-field definition; dry_run previews, confirm applies."""
        return do_delete_workspace_custom_field(
            runtime.get_client(), workspace_id, field_id, confirm, dry_run, plan_token
        )


def _register_enable_project_custom_field() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def enable_project_custom_field(
        project_id: ProjectId,
        field_id: CustomFieldId,
        is_required: bool = False,
        default_value: Any = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Enable a workspace field on a project (returns project field settings)."""
        return do_enable_project_custom_field(
            runtime.get_client(),
            project_id,
            field_id,
            is_required,
            default_value,
            idempotency_key,
        )


def _register_update_project_custom_field() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_project_custom_field(
        project_id: ProjectId,
        field_id: CustomFieldId,
        is_required: bool | None = None,
        default_value: Any = None,
        clear_default: bool = False,
        after_field_id: CustomFieldId | None = None,
        before_field_id: CustomFieldId | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Update/reorder a project field's settings (>=1 field); omitted unchanged."""
        return do_update_project_custom_field(
            runtime.get_client(),
            project_id,
            field_id,
            is_required,
            default_value,
            clear_default,
            after_field_id,
            before_field_id,
            expected_updated_at,
        )


def _register_disable_project_custom_field() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def disable_project_custom_field(
        project_id: ProjectId,
        field_id: CustomFieldId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Disable a field on a project; dry_run previews, confirm=true applies."""
        return do_disable_project_custom_field(
            runtime.get_client(), project_id, field_id, confirm, dry_run, plan_token
        )


_WRITE_REGISTRARS = (
    _register_create_workspace_custom_field,
    _register_update_workspace_custom_field,
    _register_delete_workspace_custom_field,
    _register_enable_project_custom_field,
    _register_update_project_custom_field,
    _register_disable_project_custom_field,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "CustomFieldOption",
    "CustomFieldType",
    "do_create_workspace_custom_field",
    "do_delete_workspace_custom_field",
    "do_disable_project_custom_field",
    "do_enable_project_custom_field",
    "do_get_workspace_custom_field",
    "do_list_project_custom_fields",
    "do_list_workspace_custom_fields",
    "do_update_project_custom_field",
    "do_update_workspace_custom_field",
    "get_workspace_custom_field",
    "list_project_custom_fields",
    "list_workspace_custom_fields",
    "register_writes",
]
