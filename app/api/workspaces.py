"""Workspace CRUD and workspace membership.

Workspace-scoped visibility is strict: a non-member sees 404 everywhere, a
viewer reads, a member reads, and only admin/owner may write or manage
members. The last owner can never be removed or demoted (409 ``last_owner``).
"""

from __future__ import annotations

from fastapi import APIRouter, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import Caller, DbSession
from app.api.errors import conflict, forbidden, not_found, validation_error
from app.api.schemas.common import Items
from app.api.schemas.workspaces import (
    WorkspaceCreate,
    WorkspaceMemberCreate,
    WorkspaceMemberPatch,
    WorkspaceMemberRead,
    WorkspacePatch,
    WorkspaceRead,
    workspace_member_read,
    workspace_read,
)
from app.api.slugs import slugify, unique_workspace_slug, workspace_slug_taken
from app.models import Project, ProjectMember, User, Workspace, WorkspaceMember, utcnow
from app.services.authz import (
    can_manage_role,
    effective_workspace_role,
    require_workspace_role,
)

router = APIRouter(tags=["workspaces"])


@router.post("/workspaces", response_model=WorkspaceRead, status_code=201)
async def create_workspace(
    payload: WorkspaceCreate, db: DbSession, current: Caller
) -> WorkspaceRead:
    """Create a workspace; the creator becomes its owner."""
    if payload.slug is not None and await workspace_slug_taken(db, payload.slug):
        raise conflict("slug_taken", "That workspace slug is already in use.")
    slug = payload.slug or await unique_workspace_slug(db, slugify(payload.name))
    workspace = Workspace(name=payload.name, slug=slug, description=payload.description)
    db.add(workspace)
    try:
        await db.flush()
        db.add(WorkspaceMember(workspace_id=workspace.id, user_id=current.user.id, role="owner"))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("slug_taken", "That workspace slug is already in use.") from None
    return workspace_read(workspace, "owner")


@router.get("/workspaces", response_model=Items[WorkspaceRead])
async def list_workspaces(db: DbSession, current: Caller) -> Items[WorkspaceRead]:
    """Workspaces the caller belongs to; instance admins see all of them."""
    if current.user.is_instance_admin:
        workspaces = (
            await db.scalars(
                select(Workspace).where(Workspace.deleted_at.is_(None)).order_by(Workspace.name)
            )
        ).all()
        return Items(items=[workspace_read(workspace, "owner") for workspace in workspaces])

    rows = await db.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(
            WorkspaceMember.user_id == current.user.id,
            Workspace.deleted_at.is_(None),
        )
        .order_by(Workspace.name)
    )
    return Items(items=[workspace_read(workspace, role) for workspace, role in rows.all()])


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def get_workspace(workspace_id: int, db: DbSession, current: Caller) -> WorkspaceRead:
    """Read a workspace (any member, including viewers)."""
    workspace, role = await require_workspace_role(db, current.user, workspace_id, "viewer")
    return workspace_read(workspace, role)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def update_workspace(
    workspace_id: int, payload: WorkspacePatch, db: DbSession, current: Caller
) -> WorkspaceRead:
    """Rename/describe a workspace (admin+)."""
    workspace, role = await require_workspace_role(db, current.user, workspace_id, "admin")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data:
        if data["name"] is None:
            raise validation_error(
                "validation_error", "Request validation failed.", "name", "Input should be a string"
            )
        workspace.name = data["name"]
    if "description" in data:
        workspace.description = data["description"]
    await db.commit()
    return workspace_read(workspace, role)


@router.delete("/workspaces/{workspace_id}", status_code=204)
async def delete_workspace(workspace_id: int, db: DbSession, current: Caller) -> Response:
    """Soft-delete a workspace (owner only); projects become invisible with it."""
    workspace, _ = await require_workspace_role(db, current.user, workspace_id, "owner")
    workspace.deleted_at = utcnow()
    await db.commit()
    return Response(status_code=204)


@router.get("/workspaces/{workspace_id}/members", response_model=Items[WorkspaceMemberRead])
async def list_workspace_members(
    workspace_id: int, db: DbSession, current: Caller
) -> Items[WorkspaceMemberRead]:
    """List workspace members (any member, including viewers)."""
    workspace, _ = await require_workspace_role(db, current.user, workspace_id, "viewer")
    rows = await db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace.id)
        .order_by(User.display_name, User.username)
    )
    return Items(items=[workspace_member_read(member, user) for member, user in rows.all()])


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
    workspace, actor_role = await require_workspace_role(db, current.user, workspace_id, "admin")
    if not can_manage_role(actor_role, None, payload.role):
        raise forbidden()
    user = await db.get(User, payload.user_id)
    if user is None:
        raise not_found("User")
    existing = await db.get(WorkspaceMember, (workspace.id, user.id))
    if existing is not None:
        raise conflict("member_exists", "That user is already a workspace member.")
    member = WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=payload.role)
    db.add(member)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("member_exists", "That user is already a workspace member.") from None
    return workspace_member_read(member, user)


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
    workspace, _ = await require_workspace_role(db, current.user, workspace_id, "admin")
    if user_id == current.user.id:
        raise conflict("cannot_change_own_role", "You cannot change your own membership role.")
    members = (
        await db.scalars(
            select(WorkspaceMember)
            .where(WorkspaceMember.workspace_id == workspace.id)
            .with_for_update()
        )
    ).all()
    member = next((row for row in members if row.user_id == user_id), None)
    if member is None:
        raise not_found("Workspace member")
    actor_row = next((row for row in members if row.user_id == current.user.id), None)
    actor_role = effective_workspace_role(current.user, actor_row.role if actor_row else None)
    if not can_manage_role(actor_role, member.role, payload.role):
        raise forbidden()
    if member.role == "owner" and payload.role != "owner":
        owners = sum(1 for row in members if row.role == "owner")
        if owners == 1:
            raise conflict("last_owner", "A workspace must keep at least one owner.")
    member.role = payload.role
    await db.commit()
    user = await db.get(User, user_id)
    assert user is not None  # membership FK guarantees the user exists
    return workspace_member_read(member, user)


@router.delete("/workspaces/{workspace_id}/members/{user_id}", status_code=204)
async def remove_workspace_member(
    workspace_id: int, user_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove a workspace member (admin+; the last owner is protected)."""
    workspace, _ = await require_workspace_role(db, current.user, workspace_id, "admin")
    members = (
        await db.scalars(
            select(WorkspaceMember)
            .where(WorkspaceMember.workspace_id == workspace.id)
            .with_for_update()
        )
    ).all()
    member = next((row for row in members if row.user_id == user_id), None)
    if member is None:
        raise not_found("Workspace member")
    actor_row = next((row for row in members if row.user_id == current.user.id), None)
    actor_role = effective_workspace_role(current.user, actor_row.role if actor_row else None)
    if not can_manage_role(actor_role, member.role, None):
        raise forbidden()
    if member.role == "owner" and sum(1 for row in members if row.role == "owner") == 1:
        raise conflict("last_owner", "A workspace must keep at least one owner.")
    # Lock ordering: the workspace member rows above are held first, then
    # this user's project memberships in project-id order (the order the
    # project-member paths lock their single collection), so removal and
    # project membership changes cannot deadlock each other.
    project_ids = (
        await db.scalars(select(Project.id).where(Project.workspace_id == workspace.id))
    ).all()
    if project_ids:
        project_members = (
            await db.scalars(
                select(ProjectMember)
                .where(
                    ProjectMember.user_id == user_id,
                    ProjectMember.project_id.in_(project_ids),
                )
                .order_by(ProjectMember.project_id)
                .with_for_update()
            )
        ).all()
        for project_member in project_members:
            await db.delete(project_member)
    await db.delete(member)
    await db.commit()
    return Response(status_code=204)
