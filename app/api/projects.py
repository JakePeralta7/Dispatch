"""Project HTTP routes: request/response translation over the project service.

All SQL, authorization, seeding and membership logic lives in
app.services.projects; the handlers below only adapt FastAPI parameters to
service calls and shape 204 responses. Route paths, response models and
status codes are unchanged from the pre-extraction router.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.projects import (
    ProjectCreate,
    ProjectMemberCreate,
    ProjectMemberPatch,
    ProjectMemberRead,
    ProjectPatch,
    ProjectRead,
)
from app.services import projects as project_service

router = APIRouter(tags=["projects"])


@router.post(
    "/workspaces/{workspace_id}/projects",
    response_model=ProjectRead,
    status_code=201,
)
async def create_project(
    workspace_id: int,
    payload: ProjectCreate,
    db: DbSession,
    current: Caller,
) -> ProjectRead:
    """Create a project with its board/status seeds; the creator is owner."""
    return await project_service.create_project(db, current.user, workspace_id, payload)


@router.get(
    "/workspaces/{workspace_id}/projects",
    response_model=Items[ProjectRead],
)
async def list_workspace_projects(
    workspace_id: int, db: DbSession, current: Caller
) -> Items[ProjectRead]:
    """Projects visible in one workspace (membership-scoped for non-admins)."""
    return await project_service.list_workspace_projects(db, current.user, workspace_id)


@router.get("/projects", response_model=Items[ProjectRead])
async def list_my_projects(db: DbSession, current: Caller) -> Items[ProjectRead]:
    """Every project the caller can see, across workspaces (Task 9's feed)."""
    return await project_service.list_my_projects(db, current.user)


@router.get("/projects/{project_id}", response_model=ProjectRead)
async def get_project(project_id: int, db: DbSession, current: Caller) -> ProjectRead:
    """Read a project (any effective role, including project viewer)."""
    return await project_service.get_project(db, current.user, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectRead)
async def update_project(
    project_id: int, payload: ProjectPatch, db: DbSession, current: Caller
) -> ProjectRead:
    """Rename/describe/archive a project (effective admin+)."""
    return await project_service.update_project(db, current.user, project_id, payload)


@router.post("/projects/{project_id}/archive", response_model=ProjectRead)
async def archive_project(project_id: int, db: DbSession, current: Caller) -> ProjectRead:
    """Archive a project (effective admin+); unarchive via PATCH ``is_archived``."""
    return await project_service.archive_project(db, current.user, project_id)


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(project_id: int, db: DbSession, current: Caller) -> Response:
    """Soft-delete a project (project owner or workspace admin+, not project admin)."""
    await project_service.delete_project(db, current.user, project_id)
    return Response(status_code=204)


@router.get("/projects/{project_id}/members", response_model=Items[ProjectMemberRead])
async def list_project_members(
    project_id: int,
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[ProjectMemberRead]:
    """List project members (any effective role, including viewer).

    Optional ``limit``/`offset``; omitting ``limit`` returns the whole list.
    """
    return await project_service.list_project_members(
        db, current.user, project_id, limit=limit, offset=offset
    )


@router.post(
    "/projects/{project_id}/members",
    response_model=ProjectMemberRead,
    status_code=201,
)
async def add_project_member(
    project_id: int,
    payload: ProjectMemberCreate,
    db: DbSession,
    current: Caller,
) -> ProjectMemberRead:
    """Add a workspace member to the project (project admin+; below own rank)."""
    return await project_service.add_project_member(db, current.user, project_id, payload)


@router.patch(
    "/projects/{project_id}/members/{user_id}",
    response_model=ProjectMemberRead,
)
async def update_project_member(
    project_id: int,
    user_id: int,
    payload: ProjectMemberPatch,
    db: DbSession,
    current: Caller,
) -> ProjectMemberRead:
    """Change a project role (project admin+; rank and last-owner rules apply)."""
    return await project_service.update_project_member(
        db, current.user, project_id, user_id, payload
    )


@router.delete("/projects/{project_id}/members/{user_id}", status_code=204)
async def remove_project_member(
    project_id: int, user_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove a project member (project admin+; the last owner is protected)."""
    await project_service.remove_project_member(db, current.user, project_id, user_id)
    return Response(status_code=204)
