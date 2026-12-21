"""Guest workspace-member routes (E19): invite, list, grant, revoke.

Thin adapters over app.services.guests. Every route is workspace-admin only
(guests themselves rank below viewer and are refused by the service's
require_workspace_role), and guests remain ordinary WorkspaceMember rows so
the existing invite/accept/remove plumbing keeps applying.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response

from app.api.deps import Caller, DbSession
from app.config import Settings
from app.schemas.common import Items
from app.schemas.workspaces import (
    GuestAccess,
    GuestCreate,
    GuestPatch,
    GuestRead,
)
from app.services import guests as guest_service

router = APIRouter(tags=["guests"])


def _settings(request: Request) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


@router.get("/workspaces/{workspace_id}/guests", response_model=Items[GuestRead])
async def list_guests(
    workspace_id: int,
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[GuestRead]:
    """Guests of the workspace with their project grants (workspace admin+)."""
    return await guest_service.list_guests(
        db, current.user, workspace_id, limit=limit, offset=offset
    )


@router.post("/workspaces/{workspace_id}/guests", response_model=GuestRead, status_code=201)
async def invite_guest(
    workspace_id: int,
    payload: GuestCreate,
    request: Request,
    db: DbSession,
    current: Caller,
) -> GuestRead:
    """Invite an existing user as a guest with explicit project grants (admin+).

    ``send_invitation`` queues the existing invitation email when the user has
    no password yet; the membership itself is the workspace-member row.
    """
    return await guest_service.invite_guest(
        db, current.user, workspace_id, payload, settings=_settings(request)
    )


@router.get("/workspaces/{workspace_id}/guests/{user_id}", response_model=GuestRead)
async def get_guest(workspace_id: int, user_id: int, db: DbSession, current: Caller) -> GuestRead:
    """One guest with grants (workspace admin+)."""
    return await guest_service.get_guest(db, current.user, workspace_id, user_id)


@router.patch("/workspaces/{workspace_id}/guests/{user_id}", response_model=GuestRead)
async def update_guest(
    workspace_id: int,
    user_id: int,
    payload: GuestPatch,
    db: DbSession,
    current: Caller,
) -> GuestRead:
    """Replace a guest's project grants (workspace admin+)."""
    return await guest_service.update_guest(db, current.user, workspace_id, user_id, payload)


@router.delete("/workspaces/{workspace_id}/guests/{user_id}", status_code=204)
async def revoke_guest(workspace_id: int, user_id: int, db: DbSession, current: Caller) -> Response:
    """Remove a guest from the workspace and delete every grant (admin+)."""
    await guest_service.revoke_guest(db, current.user, workspace_id, user_id)
    return Response(status_code=204)


@router.put(
    "/workspaces/{workspace_id}/guests/{user_id}/projects/{project_id}",
    response_model=GuestRead,
)
async def grant_guest_project(
    workspace_id: int,
    user_id: int,
    project_id: int,
    access: GuestAccess,
    db: DbSession,
    current: Caller,
) -> GuestRead:
    """Grant one project to a guest as read or comment (workspace admin+)."""
    return await guest_service.grant_project(
        db, current.user, workspace_id, user_id, project_id, access
    )


@router.delete("/workspaces/{workspace_id}/guests/{user_id}/projects/{project_id}", status_code=204)
async def revoke_guest_project(
    workspace_id: int, user_id: int, project_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove one project grant from a guest (workspace admin+, idempotent)."""
    await guest_service.revoke_project(db, current.user, workspace_id, user_id, project_id)
    return Response(status_code=204)


__all__ = ["router"]
