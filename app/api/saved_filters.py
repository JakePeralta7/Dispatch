"""Saved filter HTTP routes: translation over the saved-filters service.

All validation and persistence logic lives in
app.services.saved_filters; these handlers only adapt FastAPI
parameters to service calls and shape the 204 response.
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.api.deps import Caller, DbSession
from app.api.schemas.common import Items
from app.api.schemas.saved_filters import (
    SavedFilterCreate,
    SavedFilterPatch,
    SavedFilterRead,
)
from app.services import saved_filters as saved_filter_service

router = APIRouter(tags=["saved-filters"])


@router.get("/saved-filters", response_model=Items[SavedFilterRead])
async def list_saved_filters(
    db: DbSession, current: Caller, project_id: int | None = None
) -> Items[SavedFilterRead]:
    """The caller's saved filters (optionally only those scoped to a project)."""
    return await saved_filter_service.list_saved_filters(db, current.user, project_id=project_id)


@router.post("/saved-filters", response_model=SavedFilterRead, status_code=201)
async def create_saved_filter(
    payload: SavedFilterCreate, db: DbSession, current: Caller
) -> SavedFilterRead:
    """Store a new saved filter for the caller."""
    return await saved_filter_service.create_saved_filter(db, current.user, payload=payload)


@router.get("/saved-filters/{filter_id}", response_model=SavedFilterRead)
async def get_saved_filter(filter_id: int, db: DbSession, current: Caller) -> SavedFilterRead:
    """One of the caller's saved filters (others' filters are 404)."""
    return await saved_filter_service.get_saved_filter(db, current.user, filter_id=filter_id)


@router.patch("/saved-filters/{filter_id}", response_model=SavedFilterRead)
async def update_saved_filter(
    filter_id: int, payload: SavedFilterPatch, db: DbSession, current: Caller
) -> SavedFilterRead:
    """Rename, rescope, or replace criteria (explicit null clears the scope)."""
    return await saved_filter_service.update_saved_filter(
        db, current.user, filter_id=filter_id, payload=payload
    )


@router.delete("/saved-filters/{filter_id}", status_code=204)
async def delete_saved_filter(filter_id: int, db: DbSession, current: Caller) -> Response:
    """Delete one of the caller's saved filters (others' filters are 404)."""
    await saved_filter_service.delete_saved_filter(db, current.user, filter_id=filter_id)
    return Response(status_code=204)
