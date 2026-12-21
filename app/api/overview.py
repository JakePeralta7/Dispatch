"""Project overview and status-update HTTP routes.

Thin adapters over app.services.overview: parse FastAPI parameters, call the
service and shape 204 responses. Authorization, validation, activity and
notification fan-out all live in the service.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.comments import CommentCreate, CommentPatch, CommentRead
from app.schemas.common import Items
from app.schemas.overview import (
    ProjectOverviewPatch,
    ProjectOverviewRead,
    ProjectResourceCreate,
    ProjectResourceOrder,
    ProjectResourcePatch,
    ProjectResourceRead,
    StatusUpdateCreate,
    StatusUpdatePatch,
    StatusUpdateRead,
)
from app.services import overview as overview_service

router = APIRouter(tags=["overview"])


@router.get("/projects/{project_id}/overview", response_model=ProjectOverviewRead)
async def get_project_overview(
    project_id: int, db: DbSession, current: Caller
) -> ProjectOverviewRead:
    """Overview content, resource links and latest health (viewer+)."""
    return await overview_service.get_overview(db, current.user, project_id)


@router.patch("/projects/{project_id}/overview", response_model=ProjectOverviewRead)
async def update_project_overview(
    project_id: int, payload: ProjectOverviewPatch, db: DbSession, current: Caller
) -> ProjectOverviewRead:
    """Edit the brief and key facts (member+); the version precondition is required."""
    return await overview_service.update_overview(db, current.user, project_id, payload)


@router.put(
    "/projects/{project_id}/overview/resources/order",
    response_model=Items[ProjectResourceRead],
)
async def reorder_project_resources(
    project_id: int, payload: ProjectResourceOrder, db: DbSession, current: Caller
) -> Items[ProjectResourceRead]:
    """Rewrite the resource order from a complete permutation (member+)."""
    return await overview_service.reorder_resources(db, current.user, project_id, payload)


@router.post(
    "/projects/{project_id}/overview/resources",
    response_model=ProjectResourceRead,
    status_code=201,
)
async def add_project_resource(
    project_id: int, payload: ProjectResourceCreate, db: DbSession, current: Caller
) -> ProjectResourceRead:
    """Add a resource link; only absolute http(s) URLs are accepted (member+)."""
    return await overview_service.add_resource(db, current.user, project_id, payload)


@router.patch(
    "/projects/{project_id}/overview/resources/{resource_id}",
    response_model=ProjectResourceRead,
)
async def update_project_resource(
    project_id: int,
    resource_id: int,
    payload: ProjectResourcePatch,
    db: DbSession,
    current: Caller,
) -> ProjectResourceRead:
    """Rename or re-target one resource link (member+)."""
    return await overview_service.update_resource(
        db, current.user, project_id, resource_id, payload
    )


@router.delete("/projects/{project_id}/overview/resources/{resource_id}", status_code=204)
async def delete_project_resource(
    project_id: int, resource_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove one resource link (member+)."""
    await overview_service.delete_resource(db, current.user, project_id, resource_id)
    return Response(status_code=204)


@router.get("/projects/{project_id}/status-updates", response_model=Items[StatusUpdateRead])
async def list_project_status_updates(
    project_id: int,
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[StatusUpdateRead]:
    """Status-update history, newest first (viewer+), optionally paged."""
    return await overview_service.list_status_updates(
        db, current.user, project_id, limit=limit, offset=offset
    )


@router.post(
    "/projects/{project_id}/status-updates",
    response_model=StatusUpdateRead,
    status_code=201,
)
async def create_project_status_update(
    project_id: int, payload: StatusUpdateCreate, db: DbSession, current: Caller
) -> StatusUpdateRead:
    """Post a status update (member+); project members are notified."""
    return await overview_service.create_status_update(db, current.user, project_id, payload)


@router.get(
    "/projects/{project_id}/status-updates/{update_id}",
    response_model=StatusUpdateRead,
)
async def get_project_status_update(
    project_id: int, update_id: int, db: DbSession, current: Caller
) -> StatusUpdateRead:
    """One status update with its author and comment count (viewer+)."""
    return await overview_service.get_status_update(db, current.user, project_id, update_id)


@router.patch(
    "/projects/{project_id}/status-updates/{update_id}",
    response_model=StatusUpdateRead,
)
async def update_project_status_update(
    project_id: int,
    update_id: int,
    payload: StatusUpdatePatch,
    db: DbSession,
    current: Caller,
) -> StatusUpdateRead:
    """Edit a status update (author or project admin+), version-checked."""
    return await overview_service.update_status_update(
        db, current.user, project_id, update_id, payload
    )


@router.delete("/projects/{project_id}/status-updates/{update_id}", status_code=204)
async def delete_project_status_update(
    project_id: int, update_id: int, db: DbSession, current: Caller
) -> Response:
    """Delete a status update and its discussion (author or project admin+)."""
    await overview_service.delete_status_update(db, current.user, project_id, update_id)
    return Response(status_code=204)


@router.get(
    "/projects/{project_id}/status-updates/{update_id}/comments",
    response_model=Items[CommentRead],
)
async def list_status_update_comments(
    project_id: int,
    update_id: int,
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[CommentRead]:
    """Discussion on one status update, oldest first (viewer+)."""
    return await overview_service.list_status_update_comments(
        db, current.user, project_id, update_id, limit=limit, offset=offset
    )


@router.post(
    "/projects/{project_id}/status-updates/{update_id}/comments",
    response_model=CommentRead,
    status_code=201,
)
async def add_status_update_comment(
    project_id: int,
    update_id: int,
    payload: CommentCreate,
    db: DbSession,
    current: Caller,
) -> CommentRead:
    """Comment on a status update (member+); @mentions notify the users."""
    return await overview_service.add_status_update_comment(
        db, current.user, project_id, update_id, payload
    )


@router.patch(
    "/projects/{project_id}/status-updates/{update_id}/comments/{comment_id}",
    response_model=CommentRead,
)
async def update_status_update_comment(
    project_id: int,
    update_id: int,
    comment_id: int,
    payload: CommentPatch,
    db: DbSession,
    current: Caller,
) -> CommentRead:
    """Edit one's own status-update comment (author-only, member+)."""
    return await overview_service.update_status_update_comment(
        db, current.user, project_id, update_id, comment_id, payload
    )


@router.delete(
    "/projects/{project_id}/status-updates/{update_id}/comments/{comment_id}",
    status_code=204,
)
async def delete_status_update_comment(
    project_id: int, update_id: int, comment_id: int, db: DbSession, current: Caller
) -> Response:
    """Soft-delete one's own status-update comment (author-only, member+)."""
    await overview_service.delete_status_update_comment(
        db, current.user, project_id, update_id, comment_id
    )
    return Response(status_code=204)
