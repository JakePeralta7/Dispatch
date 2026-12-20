"""Workspace HTTP routes: request/response translation over the workspace service.

All SQL, authorization and membership logic lives in app.services.workspaces;
the handlers below only adapt FastAPI parameters to service calls and shape
204 responses. Route paths, response models and status codes are unchanged
from the pre-extraction router.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.workspaces import (
    WorkspaceCreate,
    WorkspaceMemberCreate,
    WorkspaceMemberPatch,
    WorkspaceMemberRead,
    WorkspacePatch,
    WorkspaceRead,
)
from app.services import workspaces as workspace_service

router = APIRouter(tags=["workspaces"])


@router.post("/workspaces", response_model=WorkspaceRead, status_code=201)
async def create_workspace(
    payload: WorkspaceCreate, db: DbSession, current: Caller
) -> WorkspaceRead:
    """Create a workspace; the creator becomes its owner."""
    return await workspace_service.create_workspace(db, current.user, payload)


@router.get("/workspaces", response_model=Items[WorkspaceRead])
async def list_workspaces(
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[WorkspaceRead]:
    """Workspaces the caller belongs to; instance admins see all of them.

    Optional ``limit``/``offset``; omitting ``limit`` returns the whole list.
    """
    return await workspace_service.list_workspaces(db, current.user, limit=limit, offset=offset)


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def get_workspace(workspace_id: int, db: DbSession, current: Caller) -> WorkspaceRead:
    """Read a workspace (any member, including viewers)."""
    return await workspace_service.get_workspace(db, current.user, workspace_id)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def update_workspace(
    workspace_id: int, payload: WorkspacePatch, db: DbSession, current: Caller
) -> WorkspaceRead:
    """Rename/describe a workspace (admin+)."""
    return await workspace_service.update_workspace(db, current.user, workspace_id, payload)


@router.delete("/workspaces/{workspace_id}", status_code=204)
async def delete_workspace(workspace_id: int, db: DbSession, current: Caller) -> Response:
    """Soft-delete a workspace (owner only); projects become invisible with it."""
    await workspace_service.delete_workspace(db, current.user, workspace_id)
    return Response(status_code=204)


@router.get("/workspaces/{workspace_id}/members", response_model=Items[WorkspaceMemberRead])
async def list_workspace_members(
    workspace_id: int,
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[WorkspaceMemberRead]:
    """List workspace members (any member, including viewers).

    Optional ``limit``/`offset``; omitting ``limit`` returns the whole list.
    """
    return await workspace_service.list_workspace_members(
        db, current.user, workspace_id, limit=limit, offset=offset
    )


@router.post(
    "/workspaces/{workspace_id}/members",
    response_model=WorkspaceMemberRead,
    status_code=201,
)
async def add_workspace_member(
    workspace_id: int,
    payload: WorkspaceMemberCreate,
    db: DbSession,
    current: Caller,
) -> WorkspaceMemberRead:
    """Add an existing user to the workspace (admin+; roles below own rank)."""
    return await workspace_service.add_workspace_member(db, current.user, workspace_id, payload)


@router.patch(
    "/workspaces/{workspace_id}/members/{user_id}",
    response_model=WorkspaceMemberRead,
)
async def update_workspace_member(
    workspace_id: int,
    user_id: int,
    payload: WorkspaceMemberPatch,
    db: DbSession,
    current: Caller,
) -> WorkspaceMemberRead:
    """Change a member's role (admin+; rank and last-owner rules apply)."""
    return await workspace_service.update_workspace_member(
        db, current.user, workspace_id, user_id, payload
    )


@router.delete("/workspaces/{workspace_id}/members/{user_id}", status_code=204)
async def remove_workspace_member(
    workspace_id: int, user_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove a workspace member (admin+; the last owner is protected)."""
    await workspace_service.remove_workspace_member(db, current.user, workspace_id, user_id)
    return Response(status_code=204)
