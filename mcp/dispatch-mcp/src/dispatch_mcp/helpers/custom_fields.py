"""Custom-field tools: the workspace library and project enablement.

Definitions live in a workspace-scoped library; each project enables them
with its own required flag, default value and display order. Task values are
written through create_task/update_task (custom_field_values).
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import deleted, one, paged_all, write
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import Confirm, CustomFieldId, Limit, Page, ProjectId, WorkspaceId

CustomFieldType = Literal["text", "number", "date", "single_select", "multi_select", "checkbox"]


class CustomFieldOption(TypedDict):
    """One selectable option of a single- or multi-select field."""

    id: str
    label: str
    color: NotRequired[str | None]


# --- reads ---------------------------------------------------------------


@runtime.dispatch_errors
def do_list_workspace_custom_fields(
    client: DispatchClient,
    workspace_id: int,
    include_archived: bool = False,
    page: int = 1,
    limit: int = 50,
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
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /projects/{id}/custom-fields returns the enabled fields in display order.
    return paged_all(client, "GET", f"/projects/{project_id}/custom-fields", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_workspace_custom_fields(
    workspace_id: WorkspaceId,
    include_archived: bool = False,
    page: Page = 1,
    limit: Limit = 50,
) -> ListResult:
    """List a workspace's custom-field library (paginated ListResult)."""
    return do_list_workspace_custom_fields(
        runtime.get_client(), workspace_id, include_archived, page, limit
    )


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_workspace_custom_field(
    workspace_id: WorkspaceId, field_id: CustomFieldId
) -> dict[str, Any]:
    """Get one workspace custom-field definition by id (definition object)."""
    return do_get_workspace_custom_field(runtime.get_client(), workspace_id, field_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_project_custom_fields(
    project_id: ProjectId, page: Page = 1, limit: Limit = 50
) -> ListResult:
    """List a project's enabled custom fields in display order (paginated ListResult)."""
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
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "field_type": field_type}
    if description is not None:
        body["description"] = description
    if options is not None:
        body["options"] = options
    return write(client, "POST", f"/workspaces/{workspace_id}/custom-fields", json=body)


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
) -> dict[str, Any]:
    # None means omit; clear_description is the explicit-null path. The field
    # type itself is immutable on the backend.
    if clear_description and description is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "Pass description or clear_description, not both."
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


@runtime.dispatch_errors
def do_delete_workspace_custom_field(
    client: DispatchClient, workspace_id: int, field_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_workspace_custom_field")
    return deleted(client, "DELETE", f"/workspaces/{workspace_id}/custom-fields/{field_id}")


@runtime.dispatch_errors
def do_enable_project_custom_field(
    client: DispatchClient,
    project_id: int,
    field_id: int,
    is_required: bool = False,
    default_value: Any = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"field_id": field_id, "is_required": is_required}
    if default_value is not None:
        body["default_value"] = default_value
    return write(client, "POST", f"/projects/{project_id}/custom-fields", json=body)


@runtime.dispatch_errors
def do_update_project_custom_field(
    client: DispatchClient,
    project_id: int,
    field_id: int,
    is_required: bool | None = None,
    default_value: Any = None,
    clear_default: bool = False,
) -> dict[str, Any]:
    # None means omit; clear_default is the explicit-null path (the API
    # distinguishes an omitted default from a null that removes it).
    if clear_default and default_value is not None:
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "Pass default_value or clear_default, not both."
        )
    body: dict[str, Any] = {}
    if is_required is not None:
        body["is_required"] = is_required
    if clear_default:
        body["default_value"] = None
    elif default_value is not None:
        body["default_value"] = default_value
    return write(client, "PATCH", f"/projects/{project_id}/custom-fields/{field_id}", json=body)


@runtime.dispatch_errors
def do_disable_project_custom_field(
    client: DispatchClient, project_id: int, field_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "disable_project_custom_field")
    return deleted(client, "DELETE", f"/projects/{project_id}/custom-fields/{field_id}")


def _register_create_workspace_custom_field() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_workspace_custom_field(
        workspace_id: WorkspaceId,
        name: str,
        field_type: CustomFieldType,
        description: str | None = None,
        options: list[CustomFieldOption] | None = None,
    ) -> dict[str, Any]:
        """Create a workspace custom-field definition (returns definition)."""
        return do_create_workspace_custom_field(
            runtime.get_client(), workspace_id, name, field_type, description, options
        )


def _register_update_workspace_custom_field() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_workspace_custom_field(
        workspace_id: WorkspaceId,
        field_id: CustomFieldId,
        name: str | None = None,
        description: str | None = None,
        clear_description: bool = False,
        options: list[CustomFieldOption] | None = None,
        is_archived: bool | None = None,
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
        )


def _register_delete_workspace_custom_field() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_workspace_custom_field(
        workspace_id: WorkspaceId, field_id: CustomFieldId, confirm: Confirm = False
    ) -> DeletedResult:
        """Delete a workspace custom-field definition (requires confirm=true)."""
        return do_delete_workspace_custom_field(
            runtime.get_client(), workspace_id, field_id, confirm
        )


def _register_enable_project_custom_field() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def enable_project_custom_field(
        project_id: ProjectId,
        field_id: CustomFieldId,
        is_required: bool = False,
        default_value: Any = None,
    ) -> dict[str, Any]:
        """Enable a workspace field on a project (returns project field settings)."""
        return do_enable_project_custom_field(
            runtime.get_client(), project_id, field_id, is_required, default_value
        )


def _register_update_project_custom_field() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_project_custom_field(
        project_id: ProjectId,
        field_id: CustomFieldId,
        is_required: bool | None = None,
        default_value: Any = None,
        clear_default: bool = False,
    ) -> dict[str, Any]:
        """Update a project field's required flag/default; omitted fields unchanged."""
        return do_update_project_custom_field(
            runtime.get_client(),
            project_id,
            field_id,
            is_required,
            default_value,
            clear_default,
        )


def _register_disable_project_custom_field() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def disable_project_custom_field(
        project_id: ProjectId, field_id: CustomFieldId, confirm: Confirm = False
    ) -> DeletedResult:
        """Disable a field on a project (requires confirm=true)."""
        return do_disable_project_custom_field(runtime.get_client(), project_id, field_id, confirm)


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
