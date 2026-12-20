"""Project status HTTP routes: translation over the status service.

All validation, authorization and persistence logic lives in
app.services.statuses; these handlers only adapt FastAPI parameters to
service calls and shape the 204 response.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.statuses import StatusCreate, StatusPatch, StatusRead
from app.services import statuses as status_service

router = APIRouter(tags=["statuses"])


@router.get("/projects/{project_id}/statuses", response_model=Items[StatusRead])
async def list_statuses(
    project_id: int,
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[StatusRead]:
    """List a project's statuses in board order (any member, including viewer).

    Optional ``limit``/`offset``; omitting ``limit`` returns the whole list.
    """
    return await status_service.list_statuses(
        db, current.user, project_id, limit=limit, offset=offset
    )


@router.post(
    "/projects/{project_id}/statuses",
    response_model=StatusRead,
    status_code=201,
)
async def create_status(
    project_id: int, payload: StatusCreate, db: DbSession, current: Caller
) -> StatusRead:
    """Append a status to the board (project admin+)."""
    return await status_service.create_status(db, current.user, project_id, payload)


@router.patch(
    "/projects/{project_id}/statuses/{status_id}",
    response_model=StatusRead,
)
async def update_status(
    project_id: int,
    status_id: int,
    payload: StatusPatch,
    db: DbSession,
    current: Caller,
) -> StatusRead:
    """Rename/recolour/recategorise or reorder a status (project admin+)."""
    return await status_service.update_status(db, current.user, project_id, status_id, payload)


@router.delete("/projects/{project_id}/statuses/{status_id}", status_code=204)
async def delete_status(
    project_id: int, status_id: int, db: DbSession, current: Caller
) -> Response:
    """Delete a status (project admin+); last/default/in-use invariants apply."""
    await status_service.delete_status(db, current.user, project_id, status_id)
    return Response(status_code=204)
