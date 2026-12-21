"""Project domain service: CRUD, creation seeding and project membership.

The API router is a thin adapter over this module (parse -> call ->
serialize). Creation is atomic: the project, its default board, the three
default statuses (Todo/In Progress/Done with fractional positions), the
task-number sequence row, and the creator's owner membership commit
together.

Visibility is the authz module's single source: workspace admin/owner (and
instance admin) see every project, everyone else only projects they are a
member of; invisible ids are 404 on every project-scoped path.
"""

from __future__ import annotations

import re

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.errors import conflict, forbidden, not_found, validation_error
from app.models import (
    Board,
    Project,
    ProjectMember,
    ProjectTaskSequence,
    TaskStatus,
    User,
    WebhookSubscription,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.models.workspace import KEY_PREFIX_PATTERN
from app.ordering import initial_key, key_between
from app.schemas.common import Items
from app.schemas.projects import (
    ProjectCreate,
    ProjectMemberCreate,
    ProjectMemberPatch,
    ProjectMemberRead,
    ProjectPatch,
    ProjectRead,
    project_member_read,
    project_read,
)
from app.services.authz import (
    GUEST_ROLE,
    authorize_membership_change,
    may_delete_project,
    project_role_from,
    require_project_role,
    require_workspace_role,
    visible_project_id_select,
    visible_project_ids,
    workspace_role_for,
)
from app.services.pagination import paginate
from app.services.slugs import project_slug_taken, slugify, unique_project_slug
from app.services.tasks import publish_activity_row

#: Seeded in this order; the first one is the project's default status.
_DEFAULT_STATUSES: tuple[tuple[str, str], ...] = (
    ("Todo", "todo"),
    ("In Progress", "in_progress"),
    ("Done", "done"),
)


def _validate_project_member_role(workspace_role: str | None, requested: str) -> None:
    """Reject roles that would escalate a guest or smuggle a workspace role.

    Guests are external collaborators: viewer (read) and commenter (comment)
    only, never member/admin/owner. "guest" is a workspace role, not a project
    one, so it is rejected here as well.
    """
    if requested == "guest":
        raise validation_error(
            "invalid_role",
            "guest is a workspace role, not a project role.",
            "role",
            "Use owner, admin, member, commenter or viewer.",
        )
    if workspace_role == GUEST_ROLE and requested not in ("viewer", "commenter"):
        raise validation_error(
            "guest_role_limited",
            "Guests can hold only viewer or commenter access.",
            "role",
            "Use viewer (read-only) or commenter (read and comment).",
        )


def _visible_project_role(user: User, workspace_role: str, project_member_role: str | None) -> str:
    """Effective role for a project already proven visible to the caller."""
    role = project_role_from(
        workspace_role, project_member_role, is_instance_admin=user.is_instance_admin
    )
    assert role is not None
    return role


async def create_project(
    db: AsyncSession, user: User, workspace_id: int, payload: ProjectCreate
) -> ProjectRead:
    """Create a project with its board/status seeds; the creator is owner."""
    workspace, workspace_role = await require_workspace_role(db, user, workspace_id, "member")
    key_prefix = payload.key_prefix.strip().upper()
    if not re.fullmatch(KEY_PREFIX_PATTERN, key_prefix):
        raise validation_error(
            "invalid_key_prefix",
            "Key prefix is invalid.",
            "key_prefix",
            "Use 2-5 uppercase letters or digits (for example DSP or WEB2).",
        )
    existing_prefix = await db.scalar(
        select(Project.id).where(
            Project.workspace_id == workspace.id,
            Project.key_prefix == key_prefix,
        )
    )
    if existing_prefix is not None:
        raise conflict("key_prefix_taken", "That key prefix is already used in this workspace.")
    if payload.slug is not None and await project_slug_taken(db, workspace.id, payload.slug):
        raise conflict("slug_taken", "That project slug is already in use in this workspace.")
    slug = payload.slug or await unique_project_slug(db, workspace.id, slugify(payload.name))

    project = Project(
        workspace_id=workspace.id,
        name=payload.name,
        slug=slug,
        key_prefix=key_prefix,
        description=payload.description,
    )
    db.add(project)
    try:
        await db.flush()
        db.add(ProjectMember(project_id=project.id, user_id=user.id, role="owner"))
        db.add(ProjectTaskSequence(project_id=project.id, next_number=1))
        db.add(Board(project_id=project.id, name="Board", is_default=True))
        previous_key: str | None = None
        for index, (name, category) in enumerate(_DEFAULT_STATUSES):
            position_key = (
                initial_key() if previous_key is None else key_between(previous_key, None)
            )
            db.add(
                TaskStatus(
                    project_id=project.id,
                    name=name,
                    category=category,
                    position_key=position_key,
                    is_default=index == 0,
                )
            )
            previous_key = position_key
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "project_conflict", "A project with that slug or key prefix already exists."
        ) from None

    role = _visible_project_role(user, workspace_role, "owner")
    return project_read(project, role)


async def list_workspace_projects(
    db: AsyncSession, user: User, workspace_id: int
) -> Items[ProjectRead]:
    """Projects visible in one workspace (membership-scoped for non-admins).

    Guests are allowed through the workspace gate at their own rank and then
    see only their explicitly granted projects via ``visible_project_ids``.
    """
    workspace, workspace_role = await require_workspace_role(db, user, workspace_id, "guest")
    visible = await visible_project_ids(db, user, workspace.id)
    assert visible is not None  # require_workspace_role proved membership
    projects = (
        await db.scalars(select(Project).where(Project.id.in_(visible)).order_by(Project.name))
    ).all()

    base_role = project_role_from(workspace_role, None, is_instance_admin=user.is_instance_admin)
    member_roles: dict[int, str] = {}
    if base_role is None and projects:
        rows = await db.execute(
            select(ProjectMember.project_id, ProjectMember.role).where(
                ProjectMember.user_id == user.id,
                ProjectMember.project_id.in_([project.id for project in projects]),
            )
        )
        member_roles = {project_id: role for project_id, role in rows.all()}

    return Items(
        items=[
            project_read(
                project,
                base_role
                or _visible_project_role(user, workspace_role, member_roles.get(project.id)),
            )
            for project in projects
        ]
    )


async def list_my_projects(db: AsyncSession, user: User) -> Items[ProjectRead]:
    """Every project the caller can see, across workspaces."""
    stmt = (
        select(Project)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Project.deleted_at.is_(None), Workspace.deleted_at.is_(None))
    )
    stmt = stmt.where(Project.id.in_(visible_project_id_select(user)))
    projects = (await db.scalars(stmt.order_by(Project.name))).all()

    workspace_roles: dict[int, str] = {}
    member_roles: dict[int, str] = {}
    if projects:
        rows = await db.execute(
            select(WorkspaceMember.workspace_id, WorkspaceMember.role).where(
                WorkspaceMember.user_id == user.id
            )
        )
        workspace_roles = {workspace_id: role for workspace_id, role in rows.all()}
        rows = await db.execute(
            select(ProjectMember.project_id, ProjectMember.role).where(
                ProjectMember.user_id == user.id,
                ProjectMember.project_id.in_([project.id for project in projects]),
            )
        )
        member_roles = {project_id: role for project_id, role in rows.all()}

    return Items(
        items=[
            project_read(
                project,
                _visible_project_role(
                    user,
                    workspace_roles.get(project.workspace_id, ""),
                    member_roles.get(project.id),
                ),
            )
            for project in projects
        ]
    )


async def get_project(db: AsyncSession, user: User, project_id: int) -> ProjectRead:
    """Read a project (any effective role, including project viewer)."""
    project, role = await require_project_role(db, user, project_id, "viewer")
    return project_read(project, role)


async def update_project(
    db: AsyncSession, user: User, project_id: int, payload: ProjectPatch
) -> ProjectRead:
    """Rename/describe/archive a project (effective admin+)."""
    project, role = await require_project_role(db, user, project_id, "admin")
    data = payload.model_dump(exclude_unset=True)
    changed: dict[str, object] = {}
    if "name" in data:
        if data["name"] is None:
            raise validation_error(
                "validation_error", "Request validation failed.", "name", "Input should be a string"
            )
        if data["name"] != project.name:
            project.name = data["name"]
            changed["name"] = data["name"]
    if "description" in data and data["description"] != project.description:
        project.description = data["description"]
        changed["description"] = data["description"]
    if "is_archived" in data and bool(data["is_archived"]) != project.is_archived:
        project.is_archived = bool(data["is_archived"])
        changed["is_archived"] = project.is_archived
    if "dependency_enforcement" in data:
        if data["dependency_enforcement"] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "dependency_enforcement",
                "Input should be one of off, warn, block",
            )
        if str(data["dependency_enforcement"]) != project.dependency_enforcement:
            project.dependency_enforcement = str(data["dependency_enforcement"])
            changed["dependency_enforcement"] = project.dependency_enforcement
    row = None
    if changed:
        # A PATCH that archives emits the same event as the archive route;
        # unarchiving stays a generic project update.
        verb = "project.archived" if changed.get("is_archived") is True else "project.updated"
        row = await record_activity(
            db,
            workspace_id=project.workspace_id,
            project_id=project.id,
            task_id=None,
            actor_id=user.id,
            verb=verb,
            changes=changed,
        )
    await db.commit()
    if row is not None:
        await publish_activity_row(db, row)
    return project_read(project, role)


async def archive_project(db: AsyncSession, user: User, project_id: int) -> ProjectRead:
    """Archive a project (effective admin+); unarchive via PATCH is_archived."""
    project, role = await require_project_role(db, user, project_id, "admin")
    if project.is_archived:
        return project_read(project, role)
    project.is_archived = True
    row = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="project.archived",
    )
    await db.commit()
    await publish_activity_row(db, row)
    return project_read(project, role)


async def delete_project(db: AsyncSession, user: User, project_id: int) -> None:
    """Soft-delete a project (project owner or workspace admin+, not project admin)."""
    project, _ = await require_project_role(db, user, project_id, "viewer")
    if not await may_delete_project(db, user, project):
        raise forbidden()
    row = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="project.deleted",
    )
    # Soft delete leaves the project row (and its history) in place, but
    # webhook subscriptions are active outbound configuration: they would
    # keep receiving project events the deleted project can no longer show
    # anyone. Delete them (deliveries cascade) with the project.
    await db.execute(
        delete(WebhookSubscription).where(WebhookSubscription.project_id == project.id)
    )
    project.deleted_at = utcnow()
    await db.commit()
    await publish_activity_row(db, row)


async def list_project_members(
    db: AsyncSession,
    user: User,
    project_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> Items[ProjectMemberRead]:
    """List project members (any effective role, including viewer)."""
    project, _ = await require_project_role(db, user, project_id, "viewer")
    rows = await db.execute(
        paginate(
            select(ProjectMember, User)
            .join(User, User.id == ProjectMember.user_id)
            .where(ProjectMember.project_id == project.id)
            .order_by(User.display_name, User.username),
            limit=limit,
            offset=offset,
        )
    )
    return Items(
        items=[project_member_read(member, member_user) for member, member_user in rows.all()]
    )


async def add_project_member(
    db: AsyncSession, user: User, project_id: int, payload: ProjectMemberCreate
) -> ProjectMemberRead:
    """Add a workspace member to the project (project admin+; below own rank)."""
    project, actor_role = await require_project_role(db, user, project_id, "admin")
    authorize_membership_change(actor_role, None, payload.role, owner_count=0, scope="project")
    member_user = await db.get(User, payload.user_id)
    if member_user is None:
        raise not_found("User")
    workspace_member = await db.get(WorkspaceMember, (project.workspace_id, member_user.id))
    if workspace_member is None:
        raise validation_error(
            "not_workspace_member",
            "The user is not a member of this project's workspace.",
            "user_id",
            "Add the user to the workspace first.",
        )
    _validate_project_member_role(workspace_member.role, payload.role)
    existing = await db.get(ProjectMember, (project.id, member_user.id))
    if existing is not None:
        raise conflict("member_exists", "That user is already a project member.")
    member = ProjectMember(project_id=project.id, user_id=member_user.id, role=payload.role)
    db.add(member)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("member_exists", "That user is already a project member.") from None
    return project_member_read(member, member_user)


async def update_project_member(
    db: AsyncSession,
    user: User,
    project_id: int,
    user_id: int,
    payload: ProjectMemberPatch,
) -> ProjectMemberRead:
    """Change a project role (project admin+; rank and last-owner rules apply)."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    if user_id == user.id:
        raise conflict("cannot_change_own_role", "You cannot change your own membership role.")
    members = (
        await db.scalars(
            select(ProjectMember).where(ProjectMember.project_id == project.id).with_for_update()
        )
    ).all()
    member = next((row for row in members if row.user_id == user_id), None)
    if member is None:
        raise not_found("Project member")
    target_workspace_member = await db.get(WorkspaceMember, (project.workspace_id, user_id))
    _validate_project_member_role(
        target_workspace_member.role if target_workspace_member else None, payload.role
    )
    actor_row = next((row for row in members if row.user_id == user.id), None)
    workspace_role = await workspace_role_for(db, user, project.workspace_id)
    actor_role = project_role_from(
        workspace_role,
        actor_row.role if actor_row else None,
        is_instance_admin=user.is_instance_admin,
    )
    authorize_membership_change(
        actor_role,
        member.role,
        payload.role,
        owner_count=sum(1 for row in members if row.role == "owner"),
        scope="project",
    )
    member.role = payload.role
    await db.commit()
    member_user = await db.get(User, user_id)
    assert member_user is not None  # membership FK guarantees the user exists
    return project_member_read(member, member_user)


async def remove_project_member(
    db: AsyncSession, user: User, project_id: int, user_id: int
) -> None:
    """Remove a project member (project admin+; the last owner is protected)."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    members = (
        await db.scalars(
            select(ProjectMember).where(ProjectMember.project_id == project.id).with_for_update()
        )
    ).all()
    member = next((row for row in members if row.user_id == user_id), None)
    if member is None:
        raise not_found("Project member")
    actor_row = next((row for row in members if row.user_id == user.id), None)
    workspace_role = await workspace_role_for(db, user, project.workspace_id)
    actor_role = project_role_from(
        workspace_role,
        actor_row.role if actor_row else None,
        is_instance_admin=user.is_instance_admin,
    )
    authorize_membership_change(
        actor_role,
        member.role,
        None,
        owner_count=sum(1 for row in members if row.role == "owner"),
        scope="project",
    )
    await db.delete(member)
    await db.commit()
