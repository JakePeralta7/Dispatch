"""Project CRUD, creation seeding, and project membership.

Creation is atomic: the project, its default board, the three default statuses
(``Todo``/``In Progress``/``Done`` with fractional positions), the task-number
sequence row, and the creator's owner membership commit together.

Project visibility follows :mod:`app.services.authz`: workspace admin/owner (and
instance admin) see every project, everyone else only projects they are a
member of; invisible ids are 404 on every project-scoped route.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import Caller, DbSession
from app.api.errors import conflict, forbidden, not_found, validation_error
from app.api.schemas.common import Items
from app.api.schemas.projects import (
    ProjectCreate,
    ProjectMemberCreate,
    ProjectMemberPatch,
    ProjectMemberRead,
    ProjectPatch,
    ProjectRead,
    project_member_read,
    project_read,
)
from app.api.slugs import (
    project_slug_taken,
    slugify,
    unique_project_slug,
)
from app.models import (
    Board,
    Project,
    ProjectMember,
    ProjectTaskSequence,
    TaskStatus,
    User,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.models.workspace import KEY_PREFIX_PATTERN
from app.ordering import initial_key, key_between
from app.services.authz import (
    can_manage_role,
    may_delete_project,
    project_role_from,
    require_project_role,
    require_workspace_role,
    visible_project_ids,
    workspace_role_for,
)

router = APIRouter(tags=["projects"])

#: Seeded in this order; the first one is the project's default status.
_DEFAULT_STATUSES: tuple[tuple[str, str], ...] = (
    ("Todo", "todo"),
    ("In Progress", "in_progress"),
    ("Done", "done"),
)


def _visible_project_role(user: User, workspace_role: str, project_member_role: str | None) -> str:
    """Effective role for a project already proven visible to the caller."""
    role = project_role_from(
        workspace_role, project_member_role, is_instance_admin=user.is_instance_admin
    )
    assert role is not None
    return role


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
    workspace, workspace_role = await require_workspace_role(
        db, current.user, workspace_id, "member"
    )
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
        db.add(ProjectMember(project_id=project.id, user_id=current.user.id, role="owner"))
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

    role = _visible_project_role(current.user, workspace_role, "owner")
    return project_read(project, role)


@router.get(
    "/workspaces/{workspace_id}/projects",
    response_model=Items[ProjectRead],
)
async def list_workspace_projects(
    workspace_id: int, db: DbSession, current: Caller
) -> Items[ProjectRead]:
    """Projects visible in one workspace (membership-scoped for non-admins)."""
    workspace, workspace_role = await require_workspace_role(
        db, current.user, workspace_id, "viewer"
    )
    visible = await visible_project_ids(db, current.user, workspace.id)
    assert visible is not None  # require_workspace_role proved membership
    projects = (
        await db.scalars(select(Project).where(Project.id.in_(visible)).order_by(Project.name))
    ).all()

    base_role = project_role_from(
        workspace_role, None, is_instance_admin=current.user.is_instance_admin
    )
    member_roles: dict[int, str] = {}
    if base_role is None and projects:
        rows = await db.execute(
            select(ProjectMember.project_id, ProjectMember.role).where(
                ProjectMember.user_id == current.user.id,
                ProjectMember.project_id.in_([project.id for project in projects]),
            )
        )
        member_roles = {project_id: role for project_id, role in rows.all()}

    return Items(
        items=[
            project_read(
                project,
                base_role
                or _visible_project_role(
                    current.user, workspace_role, member_roles.get(project.id)
                ),
            )
            for project in projects
        ]
    )


@router.get("/projects", response_model=Items[ProjectRead])
async def list_my_projects(db: DbSession, current: Caller) -> Items[ProjectRead]:
    """Every project the caller can see, across workspaces (Task 9's feed)."""
    stmt = (
        select(Project)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Project.deleted_at.is_(None), Workspace.deleted_at.is_(None))
    )
    if not current.user.is_instance_admin:
        project_memberships = select(ProjectMember.project_id).where(
            ProjectMember.user_id == current.user.id
        )
        admin_workspaces = select(WorkspaceMember.workspace_id).where(
            WorkspaceMember.user_id == current.user.id,
            WorkspaceMember.role.in_(("owner", "admin")),
        )
        stmt = stmt.where(
            Project.id.in_(project_memberships) | Project.workspace_id.in_(admin_workspaces)
        )
    projects = (await db.scalars(stmt.order_by(Project.name))).all()

    workspace_roles: dict[int, str] = {}
    member_roles: dict[int, str] = {}
    if projects:
        rows = await db.execute(
            select(WorkspaceMember.workspace_id, WorkspaceMember.role).where(
                WorkspaceMember.user_id == current.user.id
            )
        )
        workspace_roles = {workspace_id: role for workspace_id, role in rows.all()}
        rows = await db.execute(
            select(ProjectMember.project_id, ProjectMember.role).where(
                ProjectMember.user_id == current.user.id,
                ProjectMember.project_id.in_([project.id for project in projects]),
            )
        )
        member_roles = {project_id: role for project_id, role in rows.all()}

    return Items(
        items=[
            project_read(
                project,
                _visible_project_role(
                    current.user,
                    workspace_roles.get(project.workspace_id, ""),
                    member_roles.get(project.id),
                ),
            )
            for project in projects
        ]
    )


@router.get("/projects/{project_id}", response_model=ProjectRead)
async def get_project(project_id: int, db: DbSession, current: Caller) -> ProjectRead:
    """Read a project (any effective role, including project viewer)."""
    project, role = await require_project_role(db, current.user, project_id, "viewer")
    return project_read(project, role)


@router.patch("/projects/{project_id}", response_model=ProjectRead)
async def update_project(
    project_id: int, payload: ProjectPatch, db: DbSession, current: Caller
) -> ProjectRead:
    """Rename/describe/archive a project (effective admin+)."""
    project, role = await require_project_role(db, current.user, project_id, "admin")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data:
        if data["name"] is None:
            raise validation_error(
                "validation_error", "Request validation failed.", "name", "Input should be a string"
            )
        project.name = data["name"]
    if "description" in data:
        project.description = data["description"]
    if "is_archived" in data:
        project.is_archived = bool(data["is_archived"])
    await db.commit()
    return project_read(project, role)


@router.post("/projects/{project_id}/archive", response_model=ProjectRead)
async def archive_project(project_id: int, db: DbSession, current: Caller) -> ProjectRead:
    """Archive a project (effective admin+); unarchive via PATCH ``is_archived``."""
    project, role = await require_project_role(db, current.user, project_id, "admin")
    project.is_archived = True
    await db.commit()
    return project_read(project, role)


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(project_id: int, db: DbSession, current: Caller) -> Response:
    """Soft-delete a project (project owner or workspace admin+, not project admin)."""
    project, _ = await require_project_role(db, current.user, project_id, "viewer")
    if not await may_delete_project(db, current.user, project):
        raise forbidden()
    project.deleted_at = utcnow()
    await db.commit()
    return Response(status_code=204)


@router.get("/projects/{project_id}/members", response_model=Items[ProjectMemberRead])
async def list_project_members(
    project_id: int, db: DbSession, current: Caller
) -> Items[ProjectMemberRead]:
    """List project members (any effective role, including viewer)."""
    project, _ = await require_project_role(db, current.user, project_id, "viewer")
    rows = await db.execute(
        select(ProjectMember, User)
        .join(User, User.id == ProjectMember.user_id)
        .where(ProjectMember.project_id == project.id)
        .order_by(User.display_name, User.username)
    )
    return Items(items=[project_member_read(member, user) for member, user in rows.all()])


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
    project, actor_role = await require_project_role(db, current.user, project_id, "admin")
    if not can_manage_role(actor_role, None, payload.role):
        raise forbidden()
    user = await db.get(User, payload.user_id)
    if user is None:
        raise not_found("User")
    workspace_member = await db.get(WorkspaceMember, (project.workspace_id, user.id))
    if workspace_member is None:
        raise validation_error(
            "not_workspace_member",
            "The user is not a member of this project's workspace.",
            "user_id",
            "Add the user to the workspace first.",
        )
    existing = await db.get(ProjectMember, (project.id, user.id))
    if existing is not None:
        raise conflict("member_exists", "That user is already a project member.")
    member = ProjectMember(project_id=project.id, user_id=user.id, role=payload.role)
    db.add(member)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("member_exists", "That user is already a project member.") from None
    return project_member_read(member, user)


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
    project, _ = await require_project_role(db, current.user, project_id, "admin")
    if user_id == current.user.id:
        raise conflict("cannot_change_own_role", "You cannot change your own membership role.")
    members = (
        await db.scalars(
            select(ProjectMember).where(ProjectMember.project_id == project.id).with_for_update()
        )
    ).all()
    member = next((row for row in members if row.user_id == user_id), None)
    if member is None:
        raise not_found("Project member")
    actor_row = next((row for row in members if row.user_id == current.user.id), None)
    workspace_role = await workspace_role_for(db, current.user, project.workspace_id)
    actor_role = project_role_from(
        workspace_role,
        actor_row.role if actor_row else None,
        is_instance_admin=current.user.is_instance_admin,
    )
    if not can_manage_role(actor_role, member.role, payload.role):
        raise forbidden()
    if member.role == "owner" and payload.role != "owner":
        if sum(1 for row in members if row.role == "owner") == 1:
            raise conflict("last_owner", "A project must keep at least one owner.")
    member.role = payload.role
    await db.commit()
    user = await db.get(User, user_id)
    assert user is not None  # membership FK guarantees the user exists
    return project_member_read(member, user)


@router.delete("/projects/{project_id}/members/{user_id}", status_code=204)
async def remove_project_member(
    project_id: int, user_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove a project member (project admin+; the last owner is protected)."""
    project, _ = await require_project_role(db, current.user, project_id, "admin")
    members = (
        await db.scalars(
            select(ProjectMember).where(ProjectMember.project_id == project.id).with_for_update()
        )
    ).all()
    member = next((row for row in members if row.user_id == user_id), None)
    if member is None:
        raise not_found("Project member")
    actor_row = next((row for row in members if row.user_id == current.user.id), None)
    workspace_role = await workspace_role_for(db, current.user, project.workspace_id)
    actor_role = project_role_from(
        workspace_role,
        actor_row.role if actor_row else None,
        is_instance_admin=current.user.is_instance_admin,
    )
    if not can_manage_role(actor_role, member.role, None):
        raise forbidden()
    if member.role == "owner" and sum(1 for row in members if row.role == "owner") == 1:
        raise conflict("last_owner", "A project must keep at least one owner.")
    await db.delete(member)
    await db.commit()
    return Response(status_code=204)
