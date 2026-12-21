"""Template HTTP routes: project/task template libraries and instantiation.

Thin adapters over app.services.templates, following the repo's 404/403
visibility rules: the library is workspace-scoped (reads viewer+, library
mutations member+/admin+ as documented per route), while task-template
instantiation is project-scoped (member+).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.templates import (
    ProjectTemplateCreate,
    ProjectTemplateDetailRead,
    ProjectTemplateInstantiate,
    ProjectTemplateInstantiateRead,
    ProjectTemplatePatch,
    ProjectTemplateRead,
    TaskTemplateCreate,
    TaskTemplateInstantiate,
    TaskTemplateInstantiateRead,
    TaskTemplatePatch,
    TaskTemplateRead,
)
from app.services import templates as template_service

router = APIRouter(tags=["templates"])

_IdempotencyKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description=(
            "Optional client-generated key (1-255 characters) making this instantiate "
            "replayable: a retry with the same key and body returns the original result "
            "instead of creating a second project or task. Scoped per caller and "
            "endpoint; retained for 7 days."
        ),
    ),
]


# --- project templates -------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/project-templates",
    response_model=Items[ProjectTemplateRead],
)
async def list_project_templates(
    workspace_id: int,
    db: DbSession,
    current: Caller,
    include_archived: Annotated[
        bool, Query(description="Include archived templates in the listing.")
    ] = False,
    limit: Annotated[int | None, Query(ge=1, description="Optional page size.")] = None,
    offset: Annotated[int, Query(ge=0, description="Rows to skip.")] = 0,
) -> Items[ProjectTemplateRead]:
    """List templates from visible projects (workspace viewer+), paged optionally."""
    return await template_service.list_project_templates(
        db,
        current.user,
        workspace_id,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/workspaces/{workspace_id}/project-templates",
    response_model=ProjectTemplateRead,
    status_code=201,
)
async def create_project_template(
    workspace_id: int,
    payload: ProjectTemplateCreate,
    db: DbSession,
    current: Caller,
) -> ProjectTemplateRead:
    """Save a visible project as a template (project member+)."""
    return await template_service.create_project_template(db, current.user, workspace_id, payload)


@router.get(
    "/workspaces/{workspace_id}/project-templates/{template_id}",
    response_model=ProjectTemplateDetailRead,
)
async def get_project_template(
    workspace_id: int, template_id: int, db: DbSession, current: Caller
) -> ProjectTemplateDetailRead:
    """Read one project template with its snapshot (workspace viewer+)."""
    return await template_service.get_project_template(db, current.user, workspace_id, template_id)


@router.patch(
    "/workspaces/{workspace_id}/project-templates/{template_id}",
    response_model=ProjectTemplateRead,
)
async def update_project_template(
    workspace_id: int,
    template_id: int,
    payload: ProjectTemplatePatch,
    db: DbSession,
    current: Caller,
) -> ProjectTemplateRead:
    """Rename/describe/archive a project template (workspace admin+)."""
    return await template_service.update_project_template(
        db, current.user, workspace_id, template_id, payload
    )


@router.delete("/workspaces/{workspace_id}/project-templates/{template_id}", status_code=204)
async def delete_project_template(
    workspace_id: int, template_id: int, db: DbSession, current: Caller
) -> Response:
    """Delete a project template (workspace admin+)."""
    await template_service.delete_project_template(db, current.user, workspace_id, template_id)
    return Response(status_code=204)


@router.post(
    "/workspaces/{workspace_id}/project-templates/{template_id}/instantiate",
    response_model=ProjectTemplateInstantiateRead,
    status_code=201,
    responses={
        201: {
            "description": (
                "The project was created, or -- when Idempotency-Key was supplied "
                "and already completed -- the stored response is replayed."
            ),
            "headers": {
                "Idempotency-Replayed": {
                    "description": "`true` when this response replays a stored result.",
                    "schema": {"type": "string", "enum": ["true"]},
                }
            },
        },
        400: {"description": "The Idempotency-Key is malformed (idempotency_key_invalid)."},
        409: {
            "description": (
                "The template is archived, or a request with this Idempotency-Key "
                "is still in progress."
            )
        },
        422: {
            "description": (
                "Validation failed (invalid owner/key prefix), or the Idempotency-Key "
                "was already used with a different body (idempotency_key_reused)."
            )
        },
    },
)
async def instantiate_project_template(
    workspace_id: int,
    template_id: int,
    payload: ProjectTemplateInstantiate,
    db: DbSession,
    current: Caller,
    response: Response,
    idempotency_key: _IdempotencyKey = None,
) -> ProjectTemplateInstantiateRead:
    """Create a project from a template (workspace member+ and project member+).

    Dates shift from ``start_date`` (today when omitted); ``skip_weekends``
    counts business days; assignees follow ``assignee_policy``.
    """
    result = await template_service.instantiate_project_template(
        db,
        current.user,
        workspace_id,
        template_id,
        payload,
        idempotency_key=idempotency_key,
    )
    if result.replayed:
        response.headers["Idempotency-Replayed"] = "true"
    return result


# --- task templates ----------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/task-templates",
    response_model=Items[TaskTemplateRead],
)
async def list_task_templates(
    workspace_id: int,
    db: DbSession,
    current: Caller,
    include_archived: Annotated[
        bool, Query(description="Include archived templates in the listing.")
    ] = False,
    limit: Annotated[int | None, Query(ge=1, description="Optional page size.")] = None,
    offset: Annotated[int, Query(ge=0, description="Rows to skip.")] = 0,
) -> Items[TaskTemplateRead]:
    """List the workspace task-template library (workspace viewer+), paged optionally."""
    return await template_service.list_task_templates(
        db,
        current.user,
        workspace_id,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/workspaces/{workspace_id}/task-templates",
    response_model=TaskTemplateRead,
    status_code=201,
)
async def create_task_template(
    workspace_id: int,
    payload: TaskTemplateCreate,
    db: DbSession,
    current: Caller,
) -> TaskTemplateRead:
    """Create a reusable task definition (workspace member+)."""
    return await template_service.create_task_template(db, current.user, workspace_id, payload)


@router.get(
    "/workspaces/{workspace_id}/task-templates/{template_id}",
    response_model=TaskTemplateRead,
)
async def get_task_template(
    workspace_id: int, template_id: int, db: DbSession, current: Caller
) -> TaskTemplateRead:
    """Read one task template (workspace viewer+)."""
    return await template_service.get_task_template(db, current.user, workspace_id, template_id)


@router.patch(
    "/workspaces/{workspace_id}/task-templates/{template_id}",
    response_model=TaskTemplateRead,
)
async def update_task_template(
    workspace_id: int,
    template_id: int,
    payload: TaskTemplatePatch,
    db: DbSession,
    current: Caller,
) -> TaskTemplateRead:
    """Edit a task template (workspace admin+); explicit null clears."""
    return await template_service.update_task_template(
        db, current.user, workspace_id, template_id, payload
    )


@router.delete("/workspaces/{workspace_id}/task-templates/{template_id}", status_code=204)
async def delete_task_template(
    workspace_id: int, template_id: int, db: DbSession, current: Caller
) -> Response:
    """Delete a task template (workspace admin+)."""
    await template_service.delete_task_template(db, current.user, workspace_id, template_id)
    return Response(status_code=204)


@router.post(
    "/projects/{project_id}/task-templates/{template_id}/instantiate",
    response_model=TaskTemplateInstantiateRead,
    status_code=201,
    responses={
        201: {
            "description": (
                "The task and its subtasks were created, or -- when Idempotency-Key "
                "was supplied and already completed -- the stored response is replayed."
            ),
            "headers": {
                "Idempotency-Replayed": {
                    "description": "`true` when this response replays a stored result.",
                    "schema": {"type": "string", "enum": ["true"]},
                }
            },
        },
        400: {"description": "The Idempotency-Key is malformed (idempotency_key_invalid)."},
        409: {
            "description": (
                "The template is archived, or a request with this Idempotency-Key "
                "is still in progress."
            )
        },
        422: {
            "description": (
                "Validation failed, or the Idempotency-Key was already used with a "
                "different body (idempotency_key_reused)."
            )
        },
    },
)
async def instantiate_task_template(
    project_id: int,
    template_id: int,
    payload: TaskTemplateInstantiate,
    db: DbSession,
    current: Caller,
    response: Response,
    idempotency_key: _IdempotencyKey = None,
) -> TaskTemplateInstantiateRead:
    """Create a task (and its subtasks) from a task template (project member+)."""
    result = await template_service.instantiate_task_template(
        db,
        current.user,
        project_id,
        template_id,
        payload,
        idempotency_key=idempotency_key,
    )
    if result.replayed:
        response.headers["Idempotency-Replayed"] = "true"
    return result
