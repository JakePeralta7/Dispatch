"""Custom-field HTTP routes: thin adapters over app.services.custom_fields.

The workspace library is workspace-scoped (reads for members, mutations for
admins); project enablement is project-scoped (reads for viewers, mutations
for project admins). Task values travel through the task create/patch bodies.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.custom_fields import (
    CustomFieldCreate,
    CustomFieldPatch,
    CustomFieldRead,
    ProjectCustomFieldCreate,
    ProjectCustomFieldPatch,
    ProjectCustomFieldRead,
)
from app.services import custom_fields as custom_field_service
from app.services.custom_fields import DEFAULT_CUSTOM_FIELD_LIMIT

router = APIRouter(tags=["custom-fields"])


def _project_field_limit(request: Request) -> int:
    """The runtime-configurable per-project cap (code default 100)."""
    settings = getattr(request.app.state, "settings", None)
    return int(getattr(settings, "custom_fields_per_project_limit", DEFAULT_CUSTOM_FIELD_LIMIT))


@router.get(
    "/workspaces/{workspace_id}/custom-fields",
    response_model=Items[CustomFieldRead],
)
async def list_workspace_custom_fields(
    workspace_id: int,
    db: DbSession,
    current: Caller,
    include_archived: Annotated[
        bool,
        Query(description="Include archived definitions in the library listing."),
    ] = False,
) -> Items[CustomFieldRead]:
    """List the workspace custom-field library (workspace member, viewer+)."""
    return await custom_field_service.list_workspace_fields(
        db, current.user, workspace_id, include_archived=include_archived
    )


@router.get(
    "/workspaces/{workspace_id}/custom-fields/{field_id}",
    response_model=CustomFieldRead,
)
async def get_workspace_custom_field(
    workspace_id: int, field_id: int, db: DbSession, current: Caller
) -> CustomFieldRead:
    """Read one library definition (workspace member, viewer+)."""
    return await custom_field_service.get_workspace_field(db, current.user, workspace_id, field_id)


@router.post(
    "/workspaces/{workspace_id}/custom-fields",
    response_model=CustomFieldRead,
    status_code=201,
)
async def create_workspace_custom_field(
    workspace_id: int,
    payload: CustomFieldCreate,
    db: DbSession,
    current: Caller,
) -> CustomFieldRead:
    """Create a library definition (workspace admin+)."""
    return await custom_field_service.create_workspace_field(
        db, current.user, workspace_id, payload
    )


@router.patch(
    "/workspaces/{workspace_id}/custom-fields/{field_id}",
    response_model=CustomFieldRead,
)
async def update_workspace_custom_field(
    workspace_id: int,
    field_id: int,
    payload: CustomFieldPatch,
    db: DbSession,
    current: Caller,
) -> CustomFieldRead:
    """Rename, relabel options or archive a definition (workspace admin+)."""
    return await custom_field_service.update_workspace_field(
        db, current.user, workspace_id, field_id, payload
    )


@router.delete("/workspaces/{workspace_id}/custom-fields/{field_id}", status_code=204)
async def delete_workspace_custom_field(
    workspace_id: int, field_id: int, db: DbSession, current: Caller
) -> Response:
    """Delete a definition (workspace admin+); 409 while a project uses it."""
    await custom_field_service.delete_workspace_field(db, current.user, workspace_id, field_id)
    return Response(status_code=204)


@router.get(
    "/projects/{project_id}/custom-fields",
    response_model=Items[ProjectCustomFieldRead],
)
async def list_project_custom_fields(
    project_id: int, db: DbSession, current: Caller
) -> Items[ProjectCustomFieldRead]:
    """List a project's enabled fields in display order (project viewer+)."""
    return await custom_field_service.list_project_fields(db, current.user, project_id)


@router.post(
    "/projects/{project_id}/custom-fields",
    response_model=ProjectCustomFieldRead,
    status_code=201,
)
async def enable_project_custom_field(
    project_id: int,
    payload: ProjectCustomFieldCreate,
    db: DbSession,
    current: Caller,
    request: Request,
) -> ProjectCustomFieldRead:
    """Enable a workspace field on a project (project admin+)."""
    return await custom_field_service.enable_project_field(
        db,
        current.user,
        project_id,
        payload,
        limit=_project_field_limit(request),
    )


@router.patch(
    "/projects/{project_id}/custom-fields/{field_id}",
    response_model=ProjectCustomFieldRead,
)
async def update_project_custom_field(
    project_id: int,
    field_id: int,
    payload: ProjectCustomFieldPatch,
    db: DbSession,
    current: Caller,
) -> ProjectCustomFieldRead:
    """Update required/default settings for one enabled field (project admin+)."""
    return await custom_field_service.update_project_field(
        db, current.user, project_id, field_id, payload
    )


@router.delete("/projects/{project_id}/custom-fields/{field_id}", status_code=204)
async def disable_project_custom_field(
    project_id: int, field_id: int, db: DbSession, current: Caller
) -> Response:
    """Disable a field on a project (project admin+); 409 while values exist."""
    await custom_field_service.disable_project_field(db, current.user, project_id, field_id)
    return Response(status_code=204)
