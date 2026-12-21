"""Workspace domain service: CRUD and workspace membership.

The API router is a thin adapter over this module (parse -> call ->
serialize). Workspace-scoped visibility is strict: a non-member sees 404
everywhere, a viewer reads, a member reads, and only admin/owner may write
or manage members. The last owner can never be removed or demoted.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import conflict, not_found, validation_error
from app.models import (
    Project,
    ProjectMember,
    User,
    WebhookSubscription,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.schemas.common import Items
from app.schemas.workspaces import (
    WorkspaceCreate,
    WorkspaceMemberCreate,
    WorkspaceMemberPatch,
    WorkspaceMemberRead,
    WorkspacePatch,
    WorkspaceRead,
    workspace_member_read,
    workspace_read,
)
from app.services.authz import (
    GUEST_ROLE,
    authorize_membership_change,
    cap_guest_project_role,
    effective_workspace_role,
    require_workspace_role,
)
from app.services.pagination import paginate
from app.services.slugs import slugify, unique_workspace_slug, workspace_slug_taken


def _validate_workspace_role(role: str) -> None:
    """Reject the project-only role in workspace membership.

    Workspace roles are owner/admin/member/viewer plus the E19 guest;
    "commenter" exists only on project grants.
    """
    if role == "commenter":
        raise validation_error(
            "invalid_role",
            "commenter is a project role, not a workspace role.",
            "role",
            "Use owner, admin, member, viewer or guest.",
        )


async def create_workspace(db: AsyncSession, user: User, payload: WorkspaceCreate) -> WorkspaceRead:
    """Create a workspace; the creator becomes its owner."""
    if payload.slug is not None and await workspace_slug_taken(db, payload.slug):
        raise conflict("slug_taken", "That workspace slug is already in use.")
    slug = payload.slug or await unique_workspace_slug(db, slugify(payload.name))
    workspace = Workspace(name=payload.name, slug=slug, description=payload.description)
    db.add(workspace)
    try:
        await db.flush()
        db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("slug_taken", "That workspace slug is already in use.") from None
    return workspace_read(workspace, "owner")


async def list_workspaces(
    db: AsyncSession, user: User, *, limit: int | None = None, offset: int = 0
) -> Items[WorkspaceRead]:
    """Workspaces the caller belongs to; instance admins see all of them."""
    if user.is_instance_admin:
        stmt = paginate(
            select(Workspace)
            .where(Workspace.deleted_at.is_(None))
            .order_by(Workspace.name, Workspace.id),
            limit=limit,
            offset=offset,
        )
        workspaces = (await db.scalars(stmt)).all()
        return Items(items=[workspace_read(workspace, "owner") for workspace in workspaces])

    stmt = paginate(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(
            WorkspaceMember.user_id == user.id,
            Workspace.deleted_at.is_(None),
        )
        .order_by(Workspace.name, Workspace.id),
        limit=limit,
        offset=offset,
    )
    rows = await db.execute(stmt)
    return Items(items=[workspace_read(workspace, role) for workspace, role in rows.all()])


async def get_workspace(db: AsyncSession, user: User, workspace_id: int) -> WorkspaceRead:
    """Read a workspace (any member, including viewers and guests).

    Guests may read the workspace's identity (name/slug) so their scoped
    project view can render context; every workspace-wide collection and
    management route still requires viewer+ and refuses them.
    """
    workspace, role = await require_workspace_role(db, user, workspace_id, "guest")
    return workspace_read(workspace, role)


async def update_workspace(
    db: AsyncSession, user: User, workspace_id: int, payload: WorkspacePatch
) -> WorkspaceRead:
    """Rename/describe a workspace (admin+)."""
    workspace, role = await require_workspace_role(db, user, workspace_id, "admin")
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


async def delete_workspace(db: AsyncSession, user: User, workspace_id: int) -> None:
    """Soft-delete a workspace (owner only); projects become invisible with it."""
    workspace, _ = await require_workspace_role(db, user, workspace_id, "owner")
    # Project rows survive a workspace soft delete but nobody can see them
    # any more, so their outbound webhook configuration would be orphaned
    # (still active, still holding secrets). Remove it with the workspace;
    # deliveries cascade.
    await db.execute(
        delete(WebhookSubscription).where(
            WebhookSubscription.project_id.in_(
                select(Project.id).where(Project.workspace_id == workspace.id)
            )
        )
    )
    workspace.deleted_at = utcnow()
    await db.commit()


async def list_workspace_members(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> Items[WorkspaceMemberRead]:
    """List workspace members (any member, including viewers)."""
    workspace, _ = await require_workspace_role(db, user, workspace_id, "viewer")
    rows = await db.execute(
        paginate(
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace.id)
            .order_by(User.display_name, User.username),
            limit=limit,
            offset=offset,
        )
    )
    return Items(
        items=[workspace_member_read(member, member_user) for member, member_user in rows.all()]
    )


async def add_workspace_member(
    db: AsyncSession, user: User, workspace_id: int, payload: WorkspaceMemberCreate
) -> WorkspaceMemberRead:
    """Add an existing user to the workspace (admin+; roles below own rank)."""
    workspace, actor_role = await require_workspace_role(db, user, workspace_id, "admin")
    _validate_workspace_role(payload.role)
    authorize_membership_change(actor_role, None, payload.role, owner_count=0, scope="workspace")
    member_user = await db.get(User, payload.user_id)
    if member_user is None:
        raise not_found("User")
    existing = await db.get(WorkspaceMember, (workspace.id, member_user.id))
    if existing is not None:
        raise conflict("member_exists", "That user is already a workspace member.")
    member = WorkspaceMember(workspace_id=workspace.id, user_id=member_user.id, role=payload.role)
    db.add(member)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("member_exists", "That user is already a workspace member.") from None
    return workspace_member_read(member, member_user)


async def update_workspace_member(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    user_id: int,
    payload: WorkspaceMemberPatch,
) -> WorkspaceMemberRead:
    """Change a member's role (admin+; rank and last-owner rules apply)."""
    workspace, _ = await require_workspace_role(db, user, workspace_id, "admin")
    _validate_workspace_role(payload.role)
    if user_id == user.id:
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
    actor_row = next((row for row in members if row.user_id == user.id), None)
    actor_role = effective_workspace_role(user, actor_row.role if actor_row else None)
    authorize_membership_change(
        actor_role,
        member.role,
        payload.role,
        owner_count=sum(1 for row in members if row.role == "owner"),
        scope="workspace",
    )
    member.role = payload.role
    if payload.role == GUEST_ROLE:
        # Demotion to guest is a hard cap: any existing project row above
        # commenter becomes commenter, so write/admin grants cannot survive.
        rows = (
            await db.scalars(
                select(ProjectMember)
                .where(
                    ProjectMember.user_id == user_id,
                    ProjectMember.project_id.in_(
                        select(Project.id).where(Project.workspace_id == workspace.id)
                    ),
                )
                .with_for_update()
            )
        ).all()
        for row in rows:
            capped = cap_guest_project_role(GUEST_ROLE, row.role)
            row.role = capped if capped in ("viewer", "commenter") else "viewer"
    await db.commit()
    member_user = await db.get(User, user_id)
    assert member_user is not None  # membership FK guarantees the user exists
    return workspace_member_read(member, member_user)


async def remove_workspace_member(
    db: AsyncSession, user: User, workspace_id: int, user_id: int
) -> None:
    """Remove a workspace member (admin+; the last owner is protected)."""
    workspace, _ = await require_workspace_role(db, user, workspace_id, "admin")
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
    actor_row = next((row for row in members if row.user_id == user.id), None)
    actor_role = effective_workspace_role(user, actor_row.role if actor_row else None)
    authorize_membership_change(
        actor_role,
        member.role,
        None,
        owner_count=sum(1 for row in members if row.role == "owner"),
        scope="workspace",
    )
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
